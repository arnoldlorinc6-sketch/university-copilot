from dataclasses import asdict, dataclass, field
from hashlib import sha256
import math
from pathlib import Path
import re
import tempfile
from typing import Any, Literal
import unicodedata

from pydantic import BaseModel, Field, field_validator

from .config import AlignmentConfig, VisualAlignmentConfig
from .errors import AlignmentError, PDFError, StructuredOutputError
from .models import AlignmentDocument, AlignmentRecord, SlidesDocument, StrictModel, TranscriptDocument
from .storage import fingerprint, read_cached, write_json
from .providers import OpenAIAPIProvider, provider_name


POLICY_VERSION = "alignment-v3-candidate-recall-2"
VISUAL_POLICY_VERSION = "visual-alignment-v2"
MAX_CANDIDATE_SLIDES = 10
CANDIDATE_CONTEXT = 1
ANCHOR_CLUSTER_GAP = 3


class PrimaryAlignmentRecord(StrictModel):
    slide_number: int | None = Field(ge=1)
    start_s: float | None = Field(ge=0)
    end_s: float | None = Field(ge=0)
    segment_ids: list[str]
    status: Literal["aligned", "probable", "ambiguous", "unassigned"]
    rationale: str


class AlignmentResponse(StrictModel):
    records: list[PrimaryAlignmentRecord]
    unassigned_segment_ids: list[str]

    @field_validator("records", mode="before")
    @classmethod
    def accept_saved_records_in_tests_and_migrations(cls, value):
        return [item.model_dump(include=set(PrimaryAlignmentRecord.model_fields))
                if isinstance(item, BaseModel) else item for item in value]


class ChunkAssignment(StrictModel):
    segment_id: str
    slide_number: int | None = Field(ge=1)
    status: Literal["aligned", "probable", "ambiguous", "unassigned"]
    rationale: str


class ChunkAlignmentResponse(StrictModel):
    assignments: list[ChunkAssignment]


class ChunkCache(StrictModel):
    fingerprint: str
    chunk: dict[str, Any]
    assignments: list[ChunkAssignment]
    usage: dict[str, Any]


class VisualFallbackResponse(StrictModel):
    slide_number: int = Field(ge=1)
    segment_ids: list[str]
    decision: Literal["belongs", "does_not_belong", "ambiguous"]
    reason: str
    visual_evidence: list[str]


class VisualFallbackCache(StrictModel):
    fingerprint: str
    result: VisualFallbackResponse
    usage: dict[str, Any]


@dataclass(frozen=True)
class AlignmentChunk:
    index: int
    slide_numbers: tuple[int, ...]
    segment_ids: tuple[str, ...]
    candidate_trace: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class VisualCandidate:
    slide_number: int
    segment_ids: tuple[str, ...]
    trigger: str
    first_pass_status: str
    previous_context: dict | None
    next_context: dict | None


INSTRUCTIONS = """Align every supplied transcript segment to the single best matching slide in this bounded lecture chunk.
Use only the supplied slide text and transcript.
Slide order is a strong prior, but recordings may start late, stay on a slide, skip slides, move rapidly, or briefly refer backward.
Do not force speech onto a slide. Use aligned, probable, ambiguous, or unassigned. Use null slide_number for unassigned records.
Use every supplied segment ID exactly once. Keep rationale short and evidence-based. Do not add outside knowledge."""


VISUAL_INSTRUCTIONS = """Decide only whether the supplied transcript segments belong to the supplied slide.
Use only the slide image, extracted slide text, transcript, and immediate neighboring alignment context.
Neighboring alignment is context, not proof. Do not use outside subject knowledge and do not force a match.
Return belongs, does_not_belong, or ambiguous. Keep the reason and visual evidence concise and auditable."""


def alignment_fingerprint(slides: SlidesDocument, transcript: TranscriptDocument,
                          config: AlignmentConfig, provider: str = "openai_api") -> str:
    return fingerprint({"policy": POLICY_VERSION, "slides": slides.fingerprint,
                        "transcript": transcript.fingerprint, "config": asdict(config),
                        "provider": provider})


def _payload(slides, transcript):
    return {"slides": [{"slide_number": slide.slide_number, "text": slide.normalized_text,
                         "status": slide.extraction_status} for slide in slides.slides],
            "transcript": [{"segment_id": segment.segment_id, "start_s": segment.start_s,
                            "end_s": segment.end_s, "text": segment.text}
                           for segment in transcript.segments]}


_TOKEN = re.compile(r"[a-z0-9]{4,}")


def _tokens(text: str) -> set[str]:
    normalized = "".join(character for character in unicodedata.normalize("NFKD", text.casefold())
                         if not unicodedata.combining(character))
    return set(_TOKEN.findall(normalized))


def select_candidate_slides(anchor_rows, slide_numbers, *, max_candidates=MAX_CANDIDATE_SLIDES,
                            context=CANDIDATE_CONTEXT, min_candidates=0):
    """Keep repeated/local anchors and bounded context without spanning distant outliers."""
    slide_numbers = tuple(slide_numbers)
    available = set(slide_numbers)
    primary = [row for row in anchor_rows if row.get("primary_slide") in available]
    counts, best_scores, segments = {}, {}, {}
    for row in primary:
        entries = row.get("candidates") or [{"slide_number": row["primary_slide"],
                                              "score": row["primary_score"]}]
        represented = set()
        for entry in entries:
            number, score = entry.get("slide_number"), float(entry.get("score", 0.0))
            if number not in available or number in represented:
                continue
            represented.add(number)
            counts[number] = counts.get(number, 0) + 1
            best_scores[number] = max(best_scores.get(number, 0.0), score)
            segments.setdefault(number, []).append(row["segment_id"])
    repeated = {number for number, count in counts.items() if count >= 2}
    selected = set(repeated)
    discarded = []
    if repeated:
        strongest = max(best_scores.values(), default=0.0)
        for number in counts:
            distance = min(abs(number - value) for value in repeated)
            between_repeated = min(repeated) <= number <= max(repeated)
            if ((distance <= ANCHOR_CLUSTER_GAP
                    and (between_repeated or best_scores[number] >= strongest * .2))
                    or best_scores[number] >= strongest * .9):
                selected.add(number)
            else:
                discarded.append({"slide_number": number, "segment_ids": segments[number],
                    "reason": "isolated_weak_singleton"})
    else:
        ranked = sorted(counts, key=lambda number: (-best_scores[number], number))
        seeds = ranked[:2]
        selected.update(seeds)
        for number in ranked[2:]:
            if seeds and min(abs(number - value) for value in seeds) <= ANCHOR_CLUSTER_GAP:
                selected.add(number)
            else:
                discarded.append({"slide_number": number, "segment_ids": segments[number],
                    "reason": "isolated_singleton_outside_top_clusters"})

    anchor_slides = sorted(selected)
    clusters = []
    for number in anchor_slides:
        if not clusters or number - clusters[-1][-1] > ANCHOR_CLUSTER_GAP:
            clusters.append([number])
        else:
            clusters[-1].append(number)
    candidates, gap_slides, context_slides = set(), set(), set()
    for cluster in clusters:
        low, high = min(cluster), max(cluster)
        for number in slide_numbers:
            if low <= number <= high:
                candidates.add(number)
                if number not in selected:
                    gap_slides.add(number)
            elif low - context <= number < low or high < number <= high + context:
                candidates.add(number)
                context_slides.add(number)
    if not candidates and slide_numbers:
        candidates.add(slide_numbers[0])
    minimum = min(max_candidates, min_candidates, len(slide_numbers))
    if len(candidates) < minimum:
        center = selected or candidates
        additions = sorted((number for number in slide_numbers if number not in candidates),
            key=lambda number: (min((abs(number - value) for value in center), default=0), number))
        candidates.update(additions[:minimum - len(candidates)])

    truncated, removed_by_cap = False, []
    if len(candidates) > max_candidates:
        def priority(number):
            if number in selected:
                return (3, counts.get(number, 0), best_scores.get(number, 0.0), -number)
            nearest = min((abs(number - value) for value in selected), default=10 ** 6)
            if number in gap_slides:
                return (2, -nearest, 0, -number)
            return (1, -nearest, 0, -number)
        retained = set(sorted(candidates, key=priority, reverse=True)[:max_candidates])
        removed_by_cap = sorted(candidates - retained)
        candidates, truncated = retained, True

    final = tuple(number for number in slide_numbers if number in candidates)
    contiguous = not final or final == tuple(range(final[0], final[-1] + 1))
    trace = {"segment_anchors": anchor_rows,
        "repeated_anchor_counts": {str(number): counts[number] for number in sorted(counts)
                                    if counts[number] >= 2},
        "selected_anchor_slides": anchor_slides,
        "discarded_outliers": discarded,
        "final_candidate_slides": list(final),
        "candidate_layout": "contiguous" if contiguous else "clustered",
        "max_candidate_slides": max_candidates,
        "minimum_candidate_slides": minimum,
        "truncated": truncated,
        "discarded_by_max_cap": removed_by_cap}
    return final, trace


def build_alignment_chunks(slides: SlidesDocument, transcript: TranscriptDocument,
                           config: AlignmentConfig) -> list[AlignmentChunk]:
    """Build deterministic overlapping transcript regions and local slide windows."""
    if not transcript.segments:
        return []
    segment_step = config.chunk_segments - config.segment_overlap
    slide_tokens = [_tokens(slide.normalized_text) for slide in slides.slides]
    document_frequency = {}
    for words in slide_tokens:
        for word in words:
            document_frequency[word] = document_frequency.get(word, 0) + 1
    def score(query, candidate):
        return sum(1 + math.log((len(slide_tokens) + 1) / (document_frequency[word] + 1))
                   for word in query & candidate)
    chunks = []
    for index, segment_start in enumerate(range(0, len(transcript.segments), segment_step), 1):
        segment_rows = transcript.segments[segment_start:segment_start + config.chunk_segments]
        anchor_rows = []
        for row in segment_rows:
            words = _tokens(row.text)
            scores = [score(words, candidate) for candidate in slide_tokens]
            ranked = sorted(range(len(scores)), key=lambda item: (scores[item], -item), reverse=True)
            best = scores[ranked[0]] if ranked else 0.0
            plausible = [item for item in ranked[:2]
                         if scores[item] > 0 and scores[item] >= best * .8]
            anchor_rows.append({"segment_id": row.segment_id,
                "primary_slide": slides.slides[ranked[0]].slide_number if best > 0 else None,
                "primary_score": round(best, 6),
                "candidates": [{"slide_number": slides.slides[item].slide_number,
                    "score": round(scores[item], 6), "relative_to_best": round(scores[item] / best, 6)}
                    for item in plausible]})
        candidates, trace = select_candidate_slides(anchor_rows,
            [slide.slide_number for slide in slides.slides],
            min_candidates=min(config.chunk_slides, MAX_CANDIDATE_SLIDES))
        chunks.append(AlignmentChunk(index, candidates,
            tuple(row.segment_id for row in segment_rows), trace))
        if segment_start + config.chunk_segments >= len(transcript.segments):
            break
    return chunks


def _chunk_payload(chunk: AlignmentChunk, slides: SlidesDocument,
                   transcript: TranscriptDocument) -> dict[str, Any]:
    wanted_slides, wanted_segments = set(chunk.slide_numbers), set(chunk.segment_ids)
    return _payload(
        slides.model_copy(update={"slides": [row for row in slides.slides
                                             if row.slide_number in wanted_slides]}),
        transcript.model_copy(update={"segments": [row for row in transcript.segments
                                                   if row.segment_id in wanted_segments]}))


def _as_assignments(response, chunk: AlignmentChunk) -> list[ChunkAssignment]:
    if isinstance(response, ChunkAlignmentResponse):
        assignments = response.assignments
    elif isinstance(response, AlignmentResponse):
        assignments = []
        for record in response.records:
            assignments.extend(ChunkAssignment(segment_id=identifier,
                slide_number=record.slide_number, status=record.status, rationale=record.rationale)
                for identifier in record.segment_ids)
        represented = {item.segment_id for item in assignments}
        assignments.extend(ChunkAssignment(segment_id=identifier, slide_number=None,
            status="unassigned", rationale="Explicitly unassigned by the model.")
            for identifier in response.unassigned_segment_ids if identifier not in represented)
    else:
        raise StructuredOutputError("Alignment returned an unsupported structured result.")
    expected = list(chunk.segment_ids)
    actual = [item.segment_id for item in assignments]
    if sorted(actual) != sorted(expected) or len(actual) != len(set(actual)):
        raise StructuredOutputError("A bounded alignment chunk did not cover every segment exactly once.")
    candidates = set(chunk.slide_numbers)
    for item in assignments:
        if item.slide_number is not None and item.slide_number not in candidates:
            raise StructuredOutputError("A bounded alignment chunk selected a slide outside its candidate window.")
        if (item.status == "unassigned") != (item.slide_number is None):
            raise StructuredOutputError("A bounded alignment chunk returned an inconsistent assignment.")
    return assignments


def reconcile_chunks(chunks: list[AlignmentChunk], responses: list[list[ChunkAssignment]],
                     transcript: TranscriptDocument) -> tuple[list[AlignmentRecord], list[dict[str, Any]]]:
    proposals: dict[str, list[ChunkAssignment]] = {}
    for assignments in responses:
        for item in assignments:
            proposals.setdefault(item.segment_id, []).append(item)
    ranks = {"aligned": 3, "probable": 2, "ambiguous": 1, "unassigned": 0}
    records, conflicts, previous_slide = [], [], None
    for segment_index, segment in enumerate(transcript.segments):
        choices = proposals.get(segment.segment_id, [])
        if not choices:
            raise StructuredOutputError("Chunk reconciliation lost a transcript segment.")
        support = {}
        for item in choices:
            support[item.slide_number] = support.get(item.slide_number, 0) + 1
        next_slides = []
        if segment_index + 1 < len(transcript.segments):
            next_id = transcript.segments[segment_index + 1].segment_id
            next_slides = [item.slide_number for item in proposals.get(next_id, [])
                           if item.slide_number is not None]
        def continuity(item):
            if item.slide_number is None:
                return -10 ** 6
            penalty = abs(item.slide_number - previous_slide) if previous_slide is not None else 0
            if next_slides:
                penalty += min(abs(item.slide_number - value) for value in next_slides)
            return -penalty
        ordered = sorted(choices, key=lambda item: (
            support[item.slide_number], ranks[item.status] * 2 + continuity(item),
            item.slide_number if item.slide_number is not None else -1), reverse=True)
        selected = ordered[0]
        assigned_slides = {item.slide_number for item in choices if item.slide_number is not None}
        disagreement = len(assigned_slides) > 1 or any(
            item.slide_number != selected.slide_number or item.status != selected.status for item in choices)
        status, rationale = selected.status, selected.rationale
        if len(assigned_slides) > 1 and max(support.values()) == 1:
            status = "ambiguous"
            rationale = "Overlapping chunks disagreed at a local slide transition. " + rationale
        if disagreement:
            conflicts.append({"segment_id": segment.segment_id,
                "proposals": [item.model_dump(mode="json") for item in choices],
                "final": {"slide_number": selected.slide_number, "status": status,
                          "rationale": rationale}})
        if selected.slide_number is not None:
            previous_slide = selected.slide_number
        records.append(AlignmentRecord(slide_number=selected.slide_number,
            start_s=segment.start_s, end_s=segment.end_s, segment_ids=[segment.segment_id],
            status=status, rationale=rationale))
    return records, conflicts


def _validate(response: AlignmentResponse, slides: SlidesDocument, transcript: TranscriptDocument):
    slide_ids = {slide.slide_number for slide in slides.slides}
    segments = {segment.segment_id: segment for segment in transcript.segments}
    referenced = []
    for record in response.records:
        if record.status not in {"aligned", "probable", "ambiguous", "unassigned"}:
            raise StructuredOutputError("Alignment returned an unsupported status; this stage was not saved.")
        if record.slide_number is not None and record.slide_number not in slide_ids:
            raise StructuredOutputError("Alignment referenced an unknown slide; this stage was not saved.")
        if record.status == "unassigned" and record.slide_number is not None:
            raise StructuredOutputError("Unassigned alignment named a slide; this stage was not saved.")
        if record.status != "unassigned" and record.slide_number is None:
            raise StructuredOutputError("Assigned alignment omitted its slide; this stage was not saved.")
        if not record.segment_ids or any(identifier not in segments for identifier in record.segment_ids):
            raise StructuredOutputError("Alignment referenced an unknown transcript segment; this stage was not saved.")
        evidence = [segments[identifier] for identifier in record.segment_ids]
        if (record.start_s is None) != (record.end_s is None):
            raise StructuredOutputError("Alignment returned an incomplete time range; this stage was not saved.")
        if record.start_s is not None and (abs(record.start_s - min(item.start_s for item in evidence)) > .01
                or abs(record.end_s - max(item.end_s for item in evidence)) > .01):
            raise StructuredOutputError("Alignment used a time range not supported by its transcript windows.")
        referenced.extend(record.segment_ids)
    if any(identifier not in segments for identifier in response.unassigned_segment_ids):
        raise StructuredOutputError("Alignment returned an unknown unassigned segment; this stage was not saved.")
    covered = set(referenced) | set(response.unassigned_segment_ids)
    if covered != set(segments):
        raise StructuredOutputError("Alignment did not account for every transcript segment; this stage was not saved.")
    return response


def _context(record):
    if record is None:
        return None
    return {"slide_number": record.slide_number, "status": record.status,
            "start_s": record.start_s, "end_s": record.end_s,
            "segment_ids": list(record.segment_ids)}


def visual_candidates(document: AlignmentDocument, slides: SlidesDocument,
                      transcript: TranscriptDocument, config: VisualAlignmentConfig) -> list[VisualCandidate]:
    order = {segment.segment_id: index for index, segment in enumerate(transcript.segments)}
    by_segment = {identifier: record for record in document.records for identifier in record.segment_ids}
    unresolved = set(document.unassigned_segment_ids)
    unresolved.update(identifier for record in document.records if record.status == "unassigned"
                      for identifier in record.segment_ids)
    ids = [segment.segment_id for segment in transcript.segments]
    runs, start = [], 0
    while start < len(ids):
        if ids[start] not in unresolved:
            start += 1
            continue
        end = start + 1
        while end < len(ids) and ids[end] in unresolved:
            end += 1
        runs.append((start, end))
        start = end
    slide_map = {slide.slide_number: slide for slide in slides.slides}
    candidates = []
    for start, end in runs:
        run_ids = tuple(ids[start:end])
        previous = by_segment.get(ids[start - 1]) if start else None
        following = by_segment.get(ids[end]) if end < len(ids) else None
        stable = {"aligned", "probable"}
        if (len(run_ids) <= config.max_same_slide_gap_segments and previous and following
                and previous.status in stable and following.status in stable
                and previous.slide_number == following.slide_number):
            candidates.append(VisualCandidate(previous.slide_number, run_ids, "same_slide_gap",
                "unassigned", _context(previous), _context(following)))
            continue
        if len(run_ids) <= config.max_sparse_gap_segments:
            nearby = []
            for record in (previous, following):
                if record and record.status in stable and record.slide_number not in nearby:
                    nearby.append(record.slide_number)
            for slide_number in nearby[:2]:
                if slide_map[slide_number].extraction_status == "sparse_text":
                    candidates.append(VisualCandidate(slide_number, run_ids, "sparse_image_heavy",
                        "unassigned", _context(previous), _context(following)))
    for record in document.records:
        if record.status == "ambiguous" and record.slide_number is not None and len(record.segment_ids) <= 2:
            indices = [order[item] for item in record.segment_ids]
            previous = by_segment.get(ids[min(indices) - 1]) if min(indices) else None
            following = by_segment.get(ids[max(indices) + 1]) if max(indices) + 1 < len(ids) else None
            candidates.append(VisualCandidate(record.slide_number, tuple(record.segment_ids),
                "ambiguous_transition", "ambiguous", _context(previous), _context(following)))
    unique = {}
    for candidate in candidates:
        unique.setdefault((candidate.slide_number, candidate.segment_ids), candidate)
    return list(unique.values())[:config.max_candidates]


def _render_slide(pdf_path: Path, slide_number: int, destination: Path, dpi: int) -> tuple[str, float]:
    try:
        import pymupdf
        with pymupdf.open(pdf_path) as document:
            pixmap = document[slide_number - 1].get_pixmap(
                matrix=pymupdf.Matrix(dpi / 72, dpi / 72), alpha=False)
            pixmap.save(destination)
            samples = pixmap.samples
            stride = max(3, (len(samples) // 120000) // 3 * 3)
            checked = non_background = 0
            for index in range(0, len(samples) - 2, stride):
                checked += 1
                if min(samples[index], samples[index + 1], samples[index + 2]) < 245:
                    non_background += 1
            ratio = non_background / checked if checked else 0.0
    except Exception:
        raise PDFError("A visual-alignment candidate slide could not be rendered.") from None
    return sha256(destination.read_bytes()).hexdigest(), ratio


def _visual_payload(candidate, slide, transcript):
    segment_map = {segment.segment_id: segment for segment in transcript.segments}
    return {"candidate_slide": {"slide_number": slide.slide_number,
            "extracted_text": slide.normalized_text},
        "unresolved_transcript": [{"segment_id": identifier,
            "start_s": segment_map[identifier].start_s, "end_s": segment_map[identifier].end_s,
            "text": segment_map[identifier].text} for identifier in candidate.segment_ids],
        "previous_alignment": candidate.previous_context, "next_alignment": candidate.next_context,
        "question": "Does this transcript belong to this slide?"}


def _apply_recoveries(document, transcript, recoveries):
    if not recoveries:
        return document
    segments = {segment.segment_id: segment for segment in transcript.segments}
    by_id = {identifier: item for item in recoveries for identifier in item[0].segment_ids}
    records = []
    for record in document.records:
        if not any(identifier in by_id for identifier in record.segment_ids):
            records.append(record)
            continue
        chunks = []
        for identifier in record.segment_ids:
            marker = by_id.get(identifier)
            if not chunks or chunks[-1][0] is not marker:
                chunks.append([marker, []])
            chunks[-1][1].append(identifier)
        for marker, identifiers in chunks:
            evidence = [segments[item] for item in identifiers]
            bounds = {"segment_ids": identifiers, "start_s": min(item.start_s for item in evidence),
                      "end_s": max(item.end_s for item in evidence)}
            if marker is None:
                records.append(record.model_copy(update=bounds))
            else:
                candidate, result, model = marker
                records.append(AlignmentRecord(slide_number=candidate.slide_number, **bounds,
                    status="probable" if candidate.first_pass_status == "ambiguous" else "aligned",
                    rationale=result.reason, alignment_source="visual_fallback",
                    fallback_trigger=candidate.trigger, first_pass_status=candidate.first_pass_status,
                    visual_fallback_decision=result.decision, visual_evidence=result.visual_evidence,
                    fallback_model=model))
    return document.model_copy(update={"records": records,
        "unassigned_segment_ids": [item for item in document.unassigned_segment_ids if item not in by_id]})


def apply_visual_fallback(slides: SlidesDocument, transcript: TranscriptDocument,
                          first_pass: AlignmentDocument, pdf_path: str | Path, output_path: str | Path,
                          config: VisualAlignmentConfig, adapter=None, *, force=False):
    usage = {"request_count": 0, "input_tokens": 0, "output_tokens": 0,
             "reasoning_tokens": 0, "total_tokens": 0, "latency_s": 0.0,
             "request_latencies_s": [], "rendered_slides_inspected": 0,
             "cache_hit": False, "multimodal": True, "providers_used": [],
             "fallback_used": False}
    if not config.enabled or not Path(pdf_path).is_file():
        return first_pass, usage
    candidates = visual_candidates(first_pass, slides, transcript, config)
    if not candidates:
        return first_pass, usage
    adapter = adapter or OpenAIAPIProvider()
    active_provider = provider_name(adapter)
    output = Path(output_path)
    cache_dir = output.parent / ".visual_alignment_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    debug_dir = output.parent / "visual_alignment_debug"
    if config.retain_debug_renders:
        debug_dir.mkdir(parents=True, exist_ok=True)
    temporary = None if config.retain_debug_renders else tempfile.TemporaryDirectory(dir=output.parent)
    render_dir = debug_dir if config.retain_debug_renders else Path(temporary.name)
    slides_by_number = {slide.slide_number: slide for slide in slides.slides}
    rendered, recoveries, all_cached = {}, [], True
    try:
        for candidate in candidates:
            if candidate.slide_number not in rendered:
                image = render_dir / f"slide_{candidate.slide_number:04d}.png"
                image_hash, ratio = _render_slide(Path(pdf_path), candidate.slide_number, image, config.dpi)
                rendered[candidate.slide_number] = (image, image_hash, ratio)
            image, image_hash, ratio = rendered[candidate.slide_number]
            if candidate.trigger == "sparse_image_heavy" and ratio < config.non_background_ratio:
                continue
            slide = slides_by_number[candidate.slide_number]
            payload = _visual_payload(candidate, slide, transcript)
            item_fingerprint = fingerprint({"policy": VISUAL_POLICY_VERSION,
                "image_sha256": image_hash, "slide_text": slide.normalized_text,
                "payload": payload, "trigger": candidate.trigger, "model": config.model,
                "provider": active_provider})
            cache_path = cache_dir / f"{item_fingerprint}.json"
            cached = None if force else read_cached(cache_path, VisualFallbackCache, item_fingerprint)
            if cached is not None:
                result, item_usage = cached.result, cached.usage
            else:
                all_cached = False
                result, raw_usage = adapter.request_visual(model=config.model,
                    effort=config.reasoning_effort, instructions=VISUAL_INSTRUCTIONS, payload=payload,
                    image_path=image, schema_name="visual_alignment_fallback",
                    schema=VisualFallbackResponse.model_json_schema(), result_model=VisualFallbackResponse,
                    error_type=AlignmentError)
                if result.slide_number != candidate.slide_number or tuple(result.segment_ids) != candidate.segment_ids:
                    raise StructuredOutputError("Visual alignment changed the bounded candidate scope; it was not applied.")
                if result.decision not in {"belongs", "does_not_belong", "ambiguous"}:
                    raise StructuredOutputError("Visual alignment returned an unsupported decision; it was not applied.")
                item_usage = {key: int(raw_usage.get(key, 0) or 0) for key in
                              ("input_tokens", "output_tokens", "reasoning_tokens", "total_tokens")}
                item_usage["latency_s"] = float(raw_usage.get("latency_s", 0) or 0)
                item_usage["provider"] = str(raw_usage.get("provider") or active_provider)
                item_usage["fallback_used"] = bool(raw_usage.get("fallback_used", False))
                item_usage["request_count"] = 1
                write_json(cache_path, VisualFallbackCache(fingerprint=item_fingerprint,
                    result=result, usage=item_usage))
            for key in ("request_count", "input_tokens", "output_tokens", "reasoning_tokens", "total_tokens"):
                usage[key] += int(item_usage.get(key, 0))
            latency = float(item_usage.get("latency_s", 0) or 0)
            usage["latency_s"] += latency
            if latency:
                usage["request_latencies_s"].append(latency)
            item_provider = str(item_usage.get("provider") or active_provider)
            if item_provider not in usage["providers_used"]:
                usage["providers_used"].append(item_provider)
            usage["fallback_used"] = bool(usage["fallback_used"]
                                           or item_usage.get("fallback_used", False))
            if result.decision == "belongs":
                recoveries.append((candidate, result, config.model))
    finally:
        if temporary is not None:
            temporary.cleanup()
    usage["rendered_slides_inspected"] = len(rendered)
    usage["cache_hit"] = all_cached
    recovery_counts = {}
    for candidate, _result, _model in recoveries:
        for identifier in candidate.segment_ids:
            recovery_counts[identifier] = recovery_counts.get(identifier, 0) + 1
    recoveries = [item for item in recoveries
                  if all(recovery_counts[identifier] == 1 for identifier in item[0].segment_ids)]
    return _apply_recoveries(first_pass, transcript, recoveries), usage


def align(slides: SlidesDocument, transcript: TranscriptDocument, output_path: str | Path,
          config: AlignmentConfig, adapter=None, *, force=False,
          visual_config: VisualAlignmentConfig | None = None, pdf_path: str | Path | None = None,
          progress=None
          ) -> tuple[AlignmentDocument, bool, dict]:
    output = Path(output_path)
    adapter = adapter or OpenAIAPIProvider()
    active_provider = provider_name(adapter)
    stage_fingerprint = alignment_fingerprint(slides, transcript, config, active_provider)
    primary_path = output.parent / f".first_pass_alignment.{active_provider}.json"
    primary = None if force else read_cached(primary_path, AlignmentDocument, stage_fingerprint)
    if primary is None and not force:
        primary = read_cached(output, AlignmentDocument, stage_fingerprint)
        if primary is not None and all(record.alignment_source == "text_first" for record in primary.records):
            write_json(primary_path, primary)
    primary_cached = primary is not None
    primary_usage = {"request_count": 0, "input_tokens": 0, "output_tokens": 0,
                     "reasoning_tokens": 0, "total_tokens": 0, "latency_s": 0.0,
                     "request_latencies_s": [], "provider": active_provider,
                     "providers_used": [], "fallback_used": False,
                     "multimodal": False, "chunk_count": 0, "overlap_conflicts": 0}
    if primary is None:
        chunks = build_alignment_chunks(slides, transcript, config)
        if not chunks:
            raise AlignmentError("The transcript contains no segments to align.")
        chunk_dir = output.parent / ".alignment_chunks" / active_provider
        responses = []
        for chunk in chunks:
            payload = _chunk_payload(chunk, slides, transcript)
            chunk_fingerprint = fingerprint({"stage": stage_fingerprint, "chunk": asdict(chunk),
                                             "payload": payload})
            cache_path = chunk_dir / f"{chunk.index:04d}-{chunk_fingerprint}.json"
            cached = None if force else read_cached(cache_path, ChunkCache, chunk_fingerprint)
            if cached is not None:
                assignments, item_usage = cached.assignments, cached.usage
            else:
                response, item_usage = adapter.request(model=config.model,
                    effort=config.reasoning_effort, instructions=INSTRUCTIONS, payload=payload,
                    schema_name="lecture_alignment",
                    schema=ChunkAlignmentResponse.model_json_schema(),
                    result_model=ChunkAlignmentResponse, error_type=AlignmentError)
                if isinstance(response, AlignmentResponse):
                    wanted = set(chunk.segment_ids)
                    chunk_transcript = transcript.model_copy(update={"segments": [item
                        for item in transcript.segments if item.segment_id in wanted]})
                    _validate(response, slides, chunk_transcript)
                assignments = _as_assignments(response, chunk)
                write_json(cache_path, ChunkCache(fingerprint=chunk_fingerprint,
                    chunk=asdict(chunk), assignments=assignments, usage=dict(item_usage)))
            responses.append(assignments)
            primary_usage["request_count"] += 1
            for key in ("input_tokens", "output_tokens", "reasoning_tokens", "total_tokens"):
                primary_usage[key] += int(item_usage.get(key, 0) or 0)
            latency = float(item_usage.get("latency_s", 0) or 0)
            primary_usage["latency_s"] += latency
            primary_usage["request_latencies_s"].append(latency)
            item_provider = str(item_usage.get("provider") or active_provider)
            if item_provider not in primary_usage["providers_used"]:
                primary_usage["providers_used"].append(item_provider)
            primary_usage["fallback_used"] = bool(primary_usage["fallback_used"]
                                                   or item_usage.get("fallback_used", False))
        records, conflicts = reconcile_chunks(chunks, responses, transcript)
        unassigned = [identifier for record in records if record.status == "unassigned"
                      for identifier in record.segment_ids]
        primary_usage["chunk_count"] = len(chunks)
        primary_usage["overlap_conflicts"] = len(conflicts)
        primary = AlignmentDocument(fingerprint=stage_fingerprint, alignment_model=config.model,
            alignment_provider=active_provider, records=records,
            unassigned_segment_ids=unassigned)
        write_json(primary_path, primary)
        write_json(output.parent / "alignment_reconciliation.json", {
            "schema_version": "1", "provider": active_provider,
            "chunk_count": len(chunks), "chunks": [asdict(item) for item in chunks],
            "conflict_count": len(conflicts), "conflicts": conflicts,
            "segment_count": len(transcript.segments)})
    visual_usage = {"request_count": 0, "input_tokens": 0, "output_tokens": 0,
                    "reasoning_tokens": 0, "total_tokens": 0, "latency_s": 0.0,
                    "request_latencies_s": [], "rendered_slides_inspected": 0,
                    "cache_hit": False, "multimodal": True, "provider": active_provider,
                    "providers_used": [], "fallback_used": False}
    final = primary
    if visual_config is not None and pdf_path is not None:
        if progress is not None:
            progress("checking_visual_ambiguities", None)
        final, visual_usage = apply_visual_fallback(slides, transcript, primary, pdf_path, output,
            visual_config, adapter, force=force)
        if final.records != primary.records:
            second, second_usage = apply_visual_fallback(slides, transcript, final, pdf_path, output,
                visual_config, adapter, force=force)
            final = second
            for key in ("request_count", "input_tokens", "output_tokens", "reasoning_tokens",
                        "total_tokens", "latency_s", "rendered_slides_inspected"):
                visual_usage[key] = visual_usage.get(key, 0) + second_usage.get(key, 0)
            visual_usage["request_latencies_s"] = (visual_usage.get("request_latencies_s", [])
                                                    + second_usage.get("request_latencies_s", []))
            visual_usage["providers_used"] = list(dict.fromkeys(
                visual_usage.get("providers_used", []) + second_usage.get("providers_used", [])))
            visual_usage["fallback_used"] = bool(visual_usage.get("fallback_used", False)
                                                   or second_usage.get("fallback_used", False))
            visual_usage["cache_hit"] = bool(visual_usage.get("cache_hit")
                                               and second_usage.get("cache_hit"))
    final = final.model_copy(update={"fingerprint": fingerprint({"first_pass": stage_fingerprint,
        "visual_policy": VISUAL_POLICY_VERSION, "visual_config": asdict(visual_config) if visual_config else None,
        "records": [record.model_dump(mode="json") for record in final.records]})})
    write_json(output, final)
    primary_usage["visual_fallback"] = visual_usage
    return final, primary_cached, primary_usage


def review_markdown(document: AlignmentDocument, transcript: TranscriptDocument) -> str:
    lines = ["# Alignment review", "", f"Model: `{document.alignment_model}`", ""]
    for record in document.records:
        target = f"Slide {record.slide_number}" if record.slide_number is not None else "Unassigned"
        source = " [visual fallback]" if record.alignment_source == "visual_fallback" else ""
        times = "unknown transition range" if record.start_s is None or record.end_s is None else f"{record.start_s:.1f}–{record.end_s:.1f} s"
        lines.extend([f"## {target} — {record.status}{source}", "", f"- Time: {times}",
                      f"- Segments: {', '.join(record.segment_ids)}"])
        if record.alignment_source == "visual_fallback":
            lines.extend([f"- Trigger: {record.fallback_trigger.replace('_', ' ')}",
                          f"- First-pass status: {record.first_pass_status}",
                          f"- Decision: {record.visual_fallback_decision}",
                          f"- Visual evidence: {', '.join(record.visual_evidence) or 'None stated'}",
                          f"- Fallback model: `{record.fallback_model}`"])
        lines.extend([f"- Rationale: {record.rationale}", ""])
    lines.extend(["## Explicitly unassigned segments", "",
                  ", ".join(document.unassigned_segment_ids) if document.unassigned_segment_ids else "None", ""])
    return "\n".join(lines)
