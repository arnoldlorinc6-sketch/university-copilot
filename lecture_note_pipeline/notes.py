from dataclasses import asdict
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import time
import unicodedata

from .config import NotesConfig
from .errors import NoteExtractionError, StructuredOutputError
from .models import (AlignmentDocument, NoteEvidence, NotesDocument, SlideNotes, SlidesDocument,
                     StrictModel, TranscriptDocument)
from .storage import fingerprint, read_cached, write_json
from .providers import OpenAIAPIProvider, provider_name


POLICY_VERSION = "notes-v5-adjacent-dedup"


class NotesResponse(StrictModel):
    slides: list[SlideNotes]


INSTRUCTIONS = """Create compact Hungarian lecture notes using only the supplied slide text and aligned transcript evidence.
The slide is the backbone. Aim for high precision and substantially higher recall of useful lecturer additions.

For every spoken factual proposition, ask: did the lecturer add academic or explanatory knowledge that a student would not obtain simply by reading the slide as written? Include it when the answer is yes. A concept, expression, formula, heading, term, or keyword merely appearing on the slide does NOT make the lecturer's related explanation redundant. Information is redundant only when the slide already explicitly communicates essentially the same factual proposition.

Include concise, evidence-supported additions such as definitions; explanations; mechanisms; reasoning and causal relationships; interpretations of formulas, signs, symbols, or terms; conditions; assumptions; limitations; exceptions; distinctions; comparisons; clarifications; implications; applications; misconceptions; lecturer emphasis; exam-important remarks; useful factual examples; consequences; and factual elaboration of terse slide bullets. A formula alone does not make its interpretation redundant. A heading alone does not make its definition, mechanism, practical value, or conditions redundant.

Exclude personal anecdotes and stories without academic value, jokes, filler, administrative or course-logistics remarks, generic motivation, repetition without added meaning, and a verbal restatement of the same fact already explicitly written on the slide. Do not add textbook/model knowledge, outside knowledge, speculative reconstruction, or silent corrections of the lecturer. This is note extraction, not a transcript.

Keep each bullet short. Capture distinct factual additions as separate concise bullets; merge only genuinely identical ideas, and do not compress a definition, condition, and exception into one vague summary. Preserve explicit exam-critical remarks such as 'ezt tudni kell', 'vizsgán', 'fontos', and 'meg kell tanulni'.

Do not repeat the same factual proposition on multiple slides, even when the same boundary segment is available to both; place it on the slide that best matches it.

Empty notes are valid. If audio evidence or alignment is unclear, omit the unsupported factual claim or use uncertain_alignment; never invent the missing knowledge. Every bullet must have at least one supplied segment as evidence and must use that segment's exact start/end times. Return exactly one result for every requested slide."""

EVIDENCE_INSTRUCTIONS = """
For each slide, allowed_evidence_ids is the complete legal citation list. Cite only IDs from that slide's list and never invent an ID. The list can include an immediately adjacent transcript window from the previous or next slide when it crosses a real slide boundary; use such evidence only when its factual content is relevant to the current slide."""

REPAIR_INSTRUCTIONS = """Repair evidence citations in the supplied Hungarian lecture notes.
Do not add or rewrite factual note content. Preserve every valid note and its exam-critical flag. For each affected slide, cite only IDs in allowed_evidence_ids. Replace an invalid citation only when an allowed transcript segment supports the existing statement; otherwise remove that note. Return exactly one result for every requested slide in the original order using the same schema."""


class _EvidenceValidationError(StructuredOutputError):
    def __init__(self, problems):
        self.problems = problems
        slides = sorted({item["slide_number"] for item in problems})
        super().__init__(
            f"Invalid note evidence on slide(s) {', '.join(map(str, slides))}; "
            "citations must use real segments from each slide's allowed evidence list."
        )


def notes_fingerprint(slides: SlidesDocument, transcript: TranscriptDocument,
                      alignment: AlignmentDocument, config: NotesConfig,
                      provider: str = "openai_api") -> str:
    return fingerprint({"policy": POLICY_VERSION, "slides": slides.fingerprint,
        "transcript": transcript.fingerprint, "alignment": alignment.fingerprint,
        "config": asdict(config), "provider": provider})


def allowed_evidence_by_slide(slides, transcript, alignment):
    """Return local evidence IDs: native alignment plus direct adjacent-slide windows."""
    segments = {segment.segment_id: segment for segment in transcript.segments}
    ordered_ids = [segment.segment_id for segment in transcript.segments]
    positions = {identifier: index for index, identifier in enumerate(ordered_ids)}
    slide_numbers = [slide.slide_number for slide in slides.slides]
    owners = {}
    native = {number: set() for number in slide_numbers}
    for record in alignment.records:
        if record.slide_number in native and record.status != "unassigned":
            for identifier in record.segment_ids:
                if identifier in segments:
                    native[record.slide_number].add(identifier)
                    owners.setdefault(identifier, set()).add(record.slide_number)

    pools = {}
    for slide_index, number in enumerate(slide_numbers):
        allowed = set(native[number])
        previous_number = slide_numbers[slide_index - 1] if slide_index else None
        next_number = slide_numbers[slide_index + 1] if slide_index + 1 < len(slide_numbers) else None
        for identifier in tuple(native[number]):
            position = positions[identifier]
            if position > 0:
                candidate = ordered_ids[position - 1]
                if previous_number in owners.get(candidate, set()):
                    allowed.add(candidate)
            if position + 1 < len(ordered_ids):
                candidate = ordered_ids[position + 1]
                if next_number in owners.get(candidate, set()):
                    allowed.add(candidate)
        pools[number] = [identifier for identifier in ordered_ids if identifier in allowed]
    return pools


def _batch_payload(batch, transcript, alignment, allowed=None):
    segments = {segment.segment_id: segment for segment in transcript.segments}
    allowed = allowed or allowed_evidence_by_slide(
        type("Slides", (), {"slides": batch})(), transcript, alignment)
    rows = []
    for slide in batch:
        records = [record for record in alignment.records if record.slide_number == slide.slide_number
                   and record.status != "unassigned"]
        identifiers = allowed.get(slide.slide_number, [])
        rows.append({"slide_number": slide.slide_number, "text": slide.normalized_text,
            "extraction_status": slide.extraction_status,
            "alignment_statuses": list(dict.fromkeys(record.status for record in records)),
            "allowed_evidence_ids": identifiers,
            "aligned_transcript": [{"segment_id": segments[identifier].segment_id,
                "start_s": segments[identifier].start_s, "end_s": segments[identifier].end_s,
                "text": segments[identifier].text} for identifier in identifiers]})
    return {"slides": rows}


def _cached_batch(path, expected_fingerprint):
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
        if set(body) != {"fingerprint", "response", "usage"} or body["fingerprint"] != expected_fingerprint:
            return None
        return NotesResponse.model_validate(body["response"]), body["usage"]
    except Exception:
        return None


def _validate_batch(response, batch, transcript, allowed):
    expected = [slide.slide_number for slide in batch]
    if [slide.slide_number for slide in response.slides] != expected:
        raise StructuredOutputError("Notes output did not contain each requested slide exactly once.")
    segments = {segment.segment_id: segment for segment in transcript.segments}
    normalized_slides = []
    problems = []
    for slide in response.slides:
        normalized_bullets = []
        for bullet in slide.bullets:
            normalized_evidence = []
            for evidence in bullet.evidence:
                segment = segments.get(evidence.segment_id)
                if segment is None:
                    problems.append({"slide_number": slide.slide_number,
                        "segment_id": evidence.segment_id, "reason": "nonexistent_segment"})
                    continue
                if evidence.segment_id not in allowed.get(slide.slide_number, []):
                    problems.append({"slide_number": slide.slide_number,
                        "segment_id": evidence.segment_id, "reason": "outside_allowed_pool"})
                    continue
                # Segment identity is authoritative. Model-supplied times are
                # replaced with deterministic local window boundaries.
                normalized_evidence.append(evidence.model_copy(update={
                    "start_s": segment.start_s, "end_s": segment.end_s}))
            normalized_bullets.append(bullet.model_copy(update={"evidence": normalized_evidence}))
        normalized_slides.append(slide.model_copy(update={"bullets": normalized_bullets}))
    if problems:
        raise _EvidenceValidationError(problems)
    return normalized_slides


def _comparison_text(value):
    normalized = "".join(character for character in unicodedata.normalize("NFKD", value.casefold())
                         if not unicodedata.combining(character))
    return " ".join(re.findall(r"[a-z0-9]+", normalized))


def _same_proposition(first, second):
    first_text, second_text = _comparison_text(first), _comparison_text(second)
    if not first_text or not second_text:
        return False
    if first_text == second_text or first_text in second_text or second_text in first_text:
        return True
    first_tokens, second_tokens = set(first_text.split()), set(second_text.split())
    containment = len(first_tokens & second_tokens) / min(len(first_tokens), len(second_tokens))
    similarity = SequenceMatcher(None, first_text, second_text).ratio()
    return similarity >= .62 and containment >= .45


def _native_owners(alignment):
    owners = {}
    for record in alignment.records:
        if record.status == "unassigned" or record.slide_number is None:
            continue
        for segment_id in record.segment_ids:
            owners.setdefault(segment_id, set()).add(record.slide_number)
    return owners


def deduplicate_adjacent_notes(slides, alignment):
    """Remove repeated adjacent-slide propositions backed by the same evidence window."""
    result = list(slides)
    owners = _native_owners(alignment)
    for left_index in range(len(result) - 1):
        left, right = result[left_index], result[left_index + 1]
        left_bullets, right_bullets = list(left.bullets), list(right.bullets)
        removed_left, removed_right = set(), set()
        replacements = {}
        for left_position, left_bullet in enumerate(left_bullets):
            if left_position in removed_left:
                continue
            left_ids = {item.segment_id for item in left_bullet.evidence}
            for right_position, right_bullet in enumerate(right_bullets):
                if right_position in removed_right:
                    continue
                shared = left_ids & {item.segment_id for item in right_bullet.evidence}
                if not shared or not _same_proposition(left_bullet.text, right_bullet.text):
                    continue
                left_votes = sum(left.slide_number in owners.get(item, ()) for item in shared)
                right_votes = sum(right.slide_number in owners.get(item, ()) for item in shared)
                keep_left = left_votes >= right_votes if left_votes != right_votes else (
                    len(_comparison_text(left_bullet.text)) >= len(_comparison_text(right_bullet.text)))
                kept_position = left_position if keep_left else right_position
                kept = left_bullet if keep_left else right_bullet
                other = right_bullet if keep_left else left_bullet
                text = max((kept.text, other.text), key=lambda item: len(_comparison_text(item)))
                evidence = {item.segment_id: item for item in kept.evidence + other.evidence}
                merged = kept.model_copy(update={"text": text,
                    "exam_critical": kept.exam_critical or other.exam_critical,
                    "evidence": sorted(evidence.values(), key=lambda item: (item.start_s, item.end_s, item.segment_id))})
                replacements[(keep_left, kept_position)] = merged
                (removed_right if keep_left else removed_left).add(
                    right_position if keep_left else left_position)
                break
        left_bullets = [replacements.get((True, index), bullet)
                        for index, bullet in enumerate(left_bullets) if index not in removed_left]
        right_bullets = [replacements.get((False, index), bullet)
                         for index, bullet in enumerate(right_bullets) if index not in removed_right]
        left_status = left.status if left_bullets or left.status == "uncertain_alignment" else "no_additional_content"
        right_status = right.status if right_bullets or right.status == "uncertain_alignment" else "no_additional_content"
        result[left_index] = left.model_copy(update={"bullets": left_bullets, "status": left_status})
        result[left_index + 1] = right.model_copy(update={"bullets": right_bullets, "status": right_status})
    return result


_SECRET_KEY = re.compile(r"(?:token|secret|password|api[_-]?key|auth|cookie|saml|relay|sesskey)", re.I)
_SECRET_VALUE = re.compile(r"(?i)(?:bearer\s+\S+|sk-[A-Za-z0-9_-]{8,})")


def _sanitize_diagnostic(value, key=""):
    if _SECRET_KEY.search(key):
        return "[redacted]"
    if isinstance(value, dict):
        return {str(item_key): _sanitize_diagnostic(item_value, str(item_key))
                for item_key, item_value in value.items()}
    if isinstance(value, list):
        return [_sanitize_diagnostic(item) for item in value]
    if isinstance(value, str):
        return _SECRET_VALUE.sub("[redacted]", value)
    return value


def _write_rejection(root, provider, offset, body):
    destination = root / provider
    destination.mkdir(parents=True, exist_ok=True)
    path = destination / f"batch_{offset + 1:04d}_{time.time_ns()}.json"
    write_json(path, _sanitize_diagnostic(body))
    return path


def _combined_usage(first, second):
    result = dict(first)
    for key in ("input_tokens", "output_tokens", "reasoning_tokens", "total_tokens"):
        result[key] = int(first.get(key, 0) or 0) + int(second.get(key, 0) or 0)
    result["latency_s"] = float(first.get("latency_s", 0) or 0) + float(second.get("latency_s", 0) or 0)
    result["request_count"] = int(first.get("request_count", 1) or 1) + int(
        second.get("request_count", 1) or 1)
    return result


def extract_notes(slides: SlidesDocument, transcript: TranscriptDocument, alignment: AlignmentDocument,
                  output_path: str | Path, config: NotesConfig, adapter=None, *, force=False):
    output = Path(output_path)
    adapter = adapter or OpenAIAPIProvider()
    active_provider = provider_name(adapter)
    stage_fingerprint = notes_fingerprint(slides, transcript, alignment, config, active_provider)
    if not force and (cached := read_cached(output, NotesDocument, stage_fingerprint)) is not None:
        return cached, True, {}
    previous_notes = None
    previous_alignment = None
    if not force:
        try:
            candidate_notes = NotesDocument.model_validate_json(output.read_text(encoding="utf-8"))
            candidate_alignment = AlignmentDocument.model_validate_json(
                (output.parent / f".first_pass_alignment.{active_provider}.json").read_text(encoding="utf-8"))
            if (candidate_notes.notes_model == config.model
                    and candidate_notes.fingerprint == notes_fingerprint(
                        slides, transcript, candidate_alignment, config, active_provider)):
                previous_notes, previous_alignment = candidate_notes, candidate_alignment
        except Exception:
            pass
    results, totals = [], {"request_count": 0, "input_tokens": 0, "output_tokens": 0,
        "reasoning_tokens": 0, "total_tokens": 0, "latency_s": 0.0,
        "request_latencies_s": [], "provider": active_provider, "providers_used": [],
        "fallback_used": False, "multimodal": False}
    batch_root = output.parent / ".notes_batches" / active_provider
    rejection_root = output.parent / "notes_rejected"
    allowed = allowed_evidence_by_slide(slides, transcript, alignment)
    for offset in range(0, len(slides.slides), config.batch_slides):
        batch = slides.slides[offset:offset + config.batch_slides]
        payload = _batch_payload(batch, transcript, alignment, allowed)
        batch_fingerprint = fingerprint({"policy": POLICY_VERSION, "model": config.model,
            "effort": config.reasoning_effort, "payload": payload, "provider": active_provider})
        batch_path = batch_root / f"batch_{offset + 1:04d}.json"
        cached_batch = None if force else _cached_batch(batch_path, batch_fingerprint)
        if (cached_batch is None and previous_notes is not None
                and _batch_payload(batch, transcript, previous_alignment,
                    allowed_evidence_by_slide(slides, transcript, previous_alignment)) == payload):
            response = NotesResponse(slides=previous_notes.slides[offset:offset + len(batch)])
            normalized = _validate_batch(response, batch, transcript, allowed)
            try:
                old_body = json.loads(batch_path.read_text(encoding="utf-8"))
                usage = old_body.get("usage", {}) if isinstance(old_body, dict) else {}
            except Exception:
                usage = {}
            usage = {key: int(usage.get(key, 0) or 0)
                     for key in ("input_tokens", "output_tokens", "reasoning_tokens", "total_tokens")}
            response = NotesResponse(slides=normalized)
            write_json(batch_path, {"fingerprint": batch_fingerprint,
                "response": response.model_dump(mode="json"), "usage": usage})
            cached_batch = response, usage
        if cached_batch is None:
            response, usage = adapter.request(model=config.model, effort=config.reasoning_effort,
                instructions=INSTRUCTIONS + EVIDENCE_INSTRUCTIONS, payload=payload,
                schema_name="lecture_notes", schema=NotesResponse.model_json_schema(),
                result_model=NotesResponse, error_type=NoteExtractionError)
            try:
                normalized = _validate_batch(response, batch, transcript, allowed)
            except _EvidenceValidationError as first_error:
                diagnostic = {"batch_slides": [slide.slide_number for slide in batch],
                    "allowed_evidence_ids": {str(slide.slide_number): allowed[slide.slide_number]
                        for slide in batch},
                    "initial_response": response.model_dump(mode="json"),
                    "initial_validation_error": str(first_error),
                    "initial_problems": first_error.problems}
                repair_payload = {"original_notes": response.model_dump(mode="json"),
                    "validation_error": str(first_error),
                    "affected_slides": sorted({item["slide_number"] for item in first_error.problems}),
                    "allowed_evidence_ids": diagnostic["allowed_evidence_ids"]}
                try:
                    repaired, repair_usage = adapter.request(model=config.model,
                        effort=config.reasoning_effort, instructions=REPAIR_INSTRUCTIONS,
                        payload=repair_payload, schema_name="lecture_notes_evidence_repair",
                        schema=NotesResponse.model_json_schema(), result_model=NotesResponse,
                        error_type=NoteExtractionError)
                    diagnostic["repair_response"] = repaired.model_dump(mode="json")
                    normalized = _validate_batch(repaired, batch, transcript, allowed)
                except _EvidenceValidationError as repair_error:
                    diagnostic.update({"repair_validation_error": str(repair_error),
                        "repair_problems": repair_error.problems,
                        "final_validation_result": "rejected"})
                    _write_rejection(rejection_root, active_provider, offset, diagnostic)
                    raise StructuredOutputError(
                        "Note evidence remained invalid after one repair attempt; diagnostics were saved."
                    ) from None
                except Exception as repair_error:
                    diagnostic.update({"repair_error": type(repair_error).__name__,
                        "final_validation_result": "repair_failed"})
                    _write_rejection(rejection_root, active_provider, offset, diagnostic)
                    raise
                diagnostic["final_validation_result"] = "repaired_and_accepted"
                _write_rejection(rejection_root, active_provider, offset, diagnostic)
                response = repaired
                usage = _combined_usage(usage, repair_usage)
            response = NotesResponse(slides=normalized)
            usage = dict(usage)
            for key in ("input_tokens", "output_tokens", "reasoning_tokens", "total_tokens"):
                usage[key] = int(usage.get(key, 0) or 0)
            write_json(batch_path, {"fingerprint": batch_fingerprint,
                "response": response.model_dump(mode="json"), "usage": usage})
        else:
            response, usage = cached_batch
            normalized = _validate_batch(response, batch, transcript, allowed)
        results.extend(normalized)
        totals["request_count"] += int(usage.get("request_count", 1) or 1)
        for key in ("input_tokens", "output_tokens", "reasoning_tokens", "total_tokens"):
            totals[key] += int(usage.get(key, 0) or 0)
        latency = float(usage.get("latency_s", 0) or 0)
        totals["latency_s"] += latency
        totals["request_latencies_s"].append(latency)
        item_provider = str(usage.get("provider") or active_provider)
        if item_provider not in totals["providers_used"]:
            totals["providers_used"].append(item_provider)
        totals["fallback_used"] = bool(totals["fallback_used"]
                                        or usage.get("fallback_used", False))
    results = deduplicate_adjacent_notes(results, alignment)
    document = NotesDocument(fingerprint=stage_fingerprint, notes_model=config.model,
                             notes_provider=active_provider, slides=results)
    write_json(output, document)
    return document, False, totals


def review_markdown(document: NotesDocument) -> str:
    lines = ["# Notes review", "", f"Model: `{document.notes_model}`", ""]
    for slide in document.slides:
        lines.extend([f"## Slide {slide.slide_number} — {slide.status}", ""])
        if not slide.bullets:
            lines.extend(["_No note added._", ""])
            continue
        for bullet in slide.bullets:
            evidence = ", ".join(f"{item.segment_id} ({item.start_s:.1f}–{item.end_s:.1f} s)"
                                 for item in bullet.evidence)
            lines.extend([f"- {bullet.text}", f"  - Evidence: {evidence}"])
        lines.append("")
    return "\n".join(lines)
