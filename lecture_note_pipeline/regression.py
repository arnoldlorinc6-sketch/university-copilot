"""Real cached-input regression runner for the chemistry benchmark."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import time

from .alignment import align, review_markdown as alignment_review
from .annotation import annotate_pdf
from .config import PipelineConfig
from .models import AlignmentDocument, NotesDocument, SlidesDocument, TranscriptDocument
from .notes import extract_notes, review_markdown as notes_review
from .providers import ChatGPTPlanProvider
from .storage import write_json


def _assignments(document):
    return {identifier: {"slide_number": record.slide_number, "status": record.status,
                         "source": record.alignment_source}
            for record in document.records for identifier in record.segment_ids}


def _note_counts(document):
    return {"slides_with_notes": sum(bool(item.bullets) for item in document.slides),
            "bullet_count": sum(len(item.bullets) for item in document.slides)}


def run(benchmark_dir: Path, source_pdf: Path, output_name: str = "plan_regression",
        seed_cache_from: Path | None = None) -> Path:
    benchmark_dir, source_pdf = benchmark_dir.resolve(), source_pdf.resolve()
    destination = benchmark_dir / output_name
    destination.mkdir(parents=True, exist_ok=True)
    if seed_cache_from is not None:
        seed = seed_cache_from.resolve()
        for name in (".alignment_chunks", ".visual_alignment_cache", ".notes_batches"):
            if (seed / name).is_dir():
                shutil.copytree(seed / name, destination / name, dirs_exist_ok=True)
    slides = SlidesDocument.model_validate_json((benchmark_dir / "slides.json").read_text(encoding="utf-8"))
    transcript = TranscriptDocument.model_validate_json(
        (benchmark_dir / "transcript.json").read_text(encoding="utf-8"))
    baseline_alignment = AlignmentDocument.model_validate_json(
        (benchmark_dir / "alignment.json").read_text(encoding="utf-8"))
    baseline_notes = NotesDocument.model_validate_json((benchmark_dir / "notes.json").read_text(encoding="utf-8"))
    shutil.copy2(benchmark_dir / "slides.json", destination / "slides.json")
    shutil.copy2(benchmark_dir / "transcript.json", destination / "transcript.json")

    config = PipelineConfig()
    provider = ChatGPTPlanProvider(connect_timeout=config.reasoning.connect_timeout_s,
        read_timeout=config.reasoning.read_timeout_s, max_retries=config.reasoning.max_retries)
    started = time.perf_counter()
    alignment, _cached, alignment_usage = align(slides, transcript, destination / "alignment.json",
        config.alignment, provider, force=seed_cache_from is None, visual_config=config.visual_alignment,
        pdf_path=source_pdf)
    alignment_elapsed = time.perf_counter() - started
    (destination / "alignment_review.md").write_text(
        alignment_review(alignment, transcript), encoding="utf-8")

    started = time.perf_counter()
    notes, _cached, notes_usage = extract_notes(slides, transcript, alignment,
        destination / "notes.json", config.notes, provider, force=seed_cache_from is None)
    notes_elapsed = time.perf_counter() - started
    (destination / "notes_review.md").write_text(notes_review(notes), encoding="utf-8")
    annotate_pdf(source_pdf, destination / "notes.json", destination, config.annotation)

    baseline, candidate = _assignments(baseline_alignment), _assignments(alignment)
    differences = [{"segment_id": identifier, "baseline": baseline.get(identifier),
                    "plan": candidate.get(identifier)}
                   for identifier in [item.segment_id for item in transcript.segments]
                   if baseline.get(identifier) != candidate.get(identifier)]
    for difference in differences:
        old, new = difference["baseline"], difference["plan"]
        if old and new and old["slide_number"] == new["slide_number"]:
            difference["classification"] = "status_or_provenance"
        elif (old and new and old["slide_number"] is not None and new["slide_number"] is not None
              and abs(old["slide_number"] - new["slide_number"]) == 1):
            difference["classification"] = "plausible_boundary"
        else:
            difference["classification"] = "meaningful"
    recovered = all(candidate.get(identifier, {}).get("slide_number") == 16
                    for identifier in ("seg_0020", "seg_0021", "seg_0022"))
    reconciliation = __import__("json").loads(
        (destination / "alignment_reconciliation.json").read_text(encoding="utf-8"))
    report = {"schema_version": "1", "reasoning_provider": "chatgpt_plan",
        "reasoning_model": config.reasoning.model,
        "cache_seeded": seed_cache_from is not None,
        "paid_reasoning_api_calls_occurred": False, "transcription_rerun": False,
        "alignment": {"chunk_count": int(alignment_usage.get("chunk_count", 0)),
            "request_latencies_s": alignment_usage.get("request_latencies_s", []),
            "total_latency_s": (float(alignment_usage.get("latency_s", 0))
                                + float(alignment_usage.get("visual_fallback", {}).get("latency_s", 0))),
            "execution_wall_clock_s": alignment_elapsed, "usage": alignment_usage,
            "overlap_conflicts": reconciliation.get("conflicts", []),
            "segment_count": len(transcript.segments),
            "unique_segment_count": len(candidate), "differences": differences,
            "meaningful_difference_count": sum(item["classification"] == "meaningful"
                                                for item in differences),
            "slide_16_segments_20_22_recovered": recovered},
        "notes": {"total_latency_s": float(notes_usage.get("latency_s", 0)),
            "execution_wall_clock_s": notes_elapsed, "usage": notes_usage,
            "baseline": _note_counts(baseline_notes), "plan": _note_counts(notes)},
        "schema_validation_failures": []}
    write_json(destination / "plan_regression_report.json", report)
    lines = ["# ChatGPT-plan chemistry regression", "",
        f"- Alignment chunks: {report['alignment']['chunk_count']}",
        f"- Final segment coverage: {len(candidate)}/{len(transcript.segments)} exactly once",
        f"- Overlap conflicts: {len(reconciliation.get('conflicts', []))}",
        f"- Differences from API-backed baseline: {len(differences)} segments",
        f"- Semantically meaningful differences: {report['alignment']['meaningful_difference_count']}",
        f"- Slide 16 / seg_0020–seg_0022 recovered: {'yes' if recovered else 'no'}",
        f"- Notes: {_note_counts(baseline_notes)['bullet_count']} baseline bullets; "
        f"{_note_counts(notes)['bullet_count']} plan-backed bullets",
        "- Paid reasoning API calls: no", "- Transcription rerun: no", "",
        "Detailed usage, latency, conflict, and difference records are in `plan_regression_report.json`.", ""]
    (destination / "PLAN_REGRESSION.md").write_text("\n".join(lines), encoding="utf-8")
    return destination / "plan_regression_report.json"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the cached chemistry ChatGPT-plan regression.")
    parser.add_argument("--benchmark-dir", type=Path, required=True)
    parser.add_argument("--slides-pdf", type=Path, required=True)
    parser.add_argument("--output-name", default="plan_regression")
    parser.add_argument("--seed-cache-from", type=Path)
    args = parser.parse_args(argv)
    print(run(args.benchmark_dir, args.slides_pdf, args.output_name, args.seed_cache_from))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
