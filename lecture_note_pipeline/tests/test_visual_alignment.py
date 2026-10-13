from pathlib import Path
import tempfile
import unittest

import pymupdf

from lecture_note_pipeline.alignment import (VisualFallbackResponse, apply_visual_fallback,
    review_markdown, visual_candidates)
from lecture_note_pipeline.config import VisualAlignmentConfig
from lecture_note_pipeline.models import (AlignmentDocument, AlignmentRecord, Slide, SlidesDocument,
    TranscriptDocument, TranscriptSegment)


class FakeVisualAdapter:
    def __init__(self, decisions):
        self.decisions = list(decisions)
        self.calls = []

    def request_visual(self, **kwargs):
        self.calls.append(kwargs)
        decision = self.decisions.pop(0)
        payload = kwargs["payload"]
        result = VisualFallbackResponse(slide_number=payload["candidate_slide"]["slide_number"],
            segment_ids=[item["segment_id"] for item in payload["unresolved_transcript"]],
            decision=decision, reason=f"fixture {decision}",
            visual_evidence=["rendered graph"] if decision == "belongs" else [])
        return result, {"input_tokens": 11, "output_tokens": 3, "total_tokens": 14}


class VisualAlignmentTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.pdf = self.root / "slides.pdf"
        document = pymupdf.open()
        for number in range(1, 4):
            page = document.new_page()
            page.draw_rect((50, 50, 500, 700), color=(0, 0, 0), fill=(.8, .8, .8))
            page.insert_text((72, 90), f"Visual content {number}")
        document.save(self.pdf)
        document.close()
        self.slides = SlidesDocument(fingerprint="slides", source_pdf=self.pdf.name,
            source_sha256="hash", sparse_text_threshold=24, slides=[
                Slide(slide_number=1, text="", normalized_text="", char_count=0,
                      extraction_status="sparse_text"),
                Slide(slide_number=2, text="phase graph", normalized_text="phase graph",
                      char_count=11, extraction_status="ok"),
                Slide(slide_number=3, text="ending", normalized_text="ending",
                      char_count=6, extraction_status="ok")])
        self.transcript = self.make_transcript(5)
        self.config = VisualAlignmentConfig()

    def make_transcript(self, count):
        return TranscriptDocument(fingerprint=f"transcript-{count}", language="hu",
            transcription_model="gpt-transcribe", window_seconds=10, overlap_seconds=0,
            audio_files=["fixture.mp3"], audio_duration_s=count * 10,
            segments=[TranscriptSegment(segment_id=f"seg_{index:04d}", source_audio="fixture.mp3",
                window_index=index - 1, local_start_s=(index - 1) * 10, local_end_s=index * 10,
                start_s=(index - 1) * 10, end_s=index * 10, text=f"speech {index}")
                for index in range(1, count + 1)])

    def same_slide_gap(self):
        return AlignmentDocument(fingerprint="primary", alignment_model="gpt-5.6-sol", records=[
            AlignmentRecord(slide_number=2, start_s=0, end_s=10, segment_ids=["seg_0001"],
                            status="aligned", rationale="before"),
            AlignmentRecord(slide_number=None, start_s=10, end_s=30,
                segment_ids=["seg_0002", "seg_0003"], status="unassigned", rationale="gap"),
            AlignmentRecord(slide_number=2, start_s=30, end_s=40, segment_ids=["seg_0004"],
                            status="probable", rationale="after"),
            AlignmentRecord(slide_number=3, start_s=40, end_s=50, segment_ids=["seg_0005"],
                            status="aligned", rationale="end")],
            unassigned_segment_ids=["seg_0002", "seg_0003"])

    def run_fallback(self, decision, document=None, adapter=None, force=False):
        adapter = adapter or FakeVisualAdapter([decision])
        result, usage = apply_visual_fallback(self.slides, self.transcript,
            document or self.same_slide_gap(), self.pdf, self.root / "alignment.json",
            self.config, adapter, force=force)
        return result, usage, adapter

    def test_same_slide_gap_trigger(self):
        candidates = visual_candidates(self.same_slide_gap(), self.slides, self.transcript, self.config)
        self.assertEqual([(item.slide_number, item.segment_ids, item.trigger) for item in candidates],
                         [(2, ("seg_0002", "seg_0003"), "same_slide_gap")])

    def test_successful_visual_recovery_preserves_provenance(self):
        result, usage, adapter = self.run_fallback("belongs")
        recovered = next(item for item in result.records if item.alignment_source == "visual_fallback")
        self.assertEqual(recovered.slide_number, 2)
        self.assertEqual(recovered.segment_ids, ["seg_0002", "seg_0003"])
        self.assertEqual(recovered.first_pass_status, "unassigned")
        self.assertEqual(recovered.fallback_trigger, "same_slide_gap")
        self.assertEqual(result.unassigned_segment_ids, [])
        self.assertEqual((len(adapter.calls), usage["request_count"]), (1, 1))

    def test_visual_rejection_keeps_first_pass(self):
        result, _usage, _adapter = self.run_fallback("does_not_belong")
        self.assertEqual(result.unassigned_segment_ids, ["seg_0002", "seg_0003"])
        self.assertFalse(any(item.alignment_source == "visual_fallback" for item in result.records))

    def test_visual_ambiguity_keeps_first_pass(self):
        result, _usage, _adapter = self.run_fallback("ambiguous")
        self.assertEqual(result.unassigned_segment_ids, ["seg_0002", "seg_0003"])

    def test_clean_alignment_makes_zero_visual_calls(self):
        clean = AlignmentDocument(fingerprint="clean", alignment_model="m", records=[
            AlignmentRecord(slide_number=2, start_s=0, end_s=50,
                segment_ids=[f"seg_{index:04d}" for index in range(1, 6)],
                status="aligned", rationale="clean")], unassigned_segment_ids=[])
        adapter = FakeVisualAdapter([])
        result, usage = apply_visual_fallback(self.slides, self.transcript, clean, self.pdf,
            self.root / "alignment.json", self.config, adapter)
        self.assertEqual(result, clean)
        self.assertEqual((adapter.calls, usage["request_count"], usage["rendered_slides_inspected"]), ([], 0, 0))

    def test_sparse_text_with_nearby_unresolved_segment_triggers(self):
        document = AlignmentDocument(fingerprint="sparse", alignment_model="m", records=[
            AlignmentRecord(slide_number=1, start_s=0, end_s=10, segment_ids=["seg_0001"],
                            status="aligned", rationale="before"),
            AlignmentRecord(slide_number=None, start_s=10, end_s=20, segment_ids=["seg_0002"],
                            status="unassigned", rationale="gap"),
            AlignmentRecord(slide_number=2, start_s=20, end_s=50,
                segment_ids=["seg_0003", "seg_0004", "seg_0005"], status="aligned", rationale="after")],
            unassigned_segment_ids=["seg_0002"])
        candidates = visual_candidates(document, self.slides, self.transcript, self.config)
        self.assertEqual((candidates[0].slide_number, candidates[0].trigger), (1, "sparse_image_heavy"))

    def test_broad_unrelated_gap_does_not_auto_attach(self):
        transcript = self.make_transcript(8)
        document = AlignmentDocument(fingerprint="broad", alignment_model="m", records=[
            AlignmentRecord(slide_number=1, start_s=0, end_s=10, segment_ids=["seg_0001"],
                            status="aligned", rationale="before"),
            AlignmentRecord(slide_number=None, start_s=10, end_s=70,
                segment_ids=[f"seg_{index:04d}" for index in range(2, 8)],
                status="unassigned", rationale="broad"),
            AlignmentRecord(slide_number=1, start_s=70, end_s=80, segment_ids=["seg_0008"],
                            status="aligned", rationale="after")],
            unassigned_segment_ids=[f"seg_{index:04d}" for index in range(2, 8)])
        self.assertEqual(visual_candidates(document, self.slides, transcript, self.config), [])

    def test_cache_reuse_and_force_invalidation(self):
        first = FakeVisualAdapter(["belongs"])
        _result, first_usage, _ = self.run_fallback("belongs", adapter=first)
        second = FakeVisualAdapter([])
        _result, second_usage, _ = self.run_fallback("belongs", adapter=second)
        forced = FakeVisualAdapter(["belongs"])
        _result, forced_usage, _ = self.run_fallback("belongs", adapter=forced, force=True)
        self.assertEqual((len(first.calls), len(second.calls), len(forced.calls)), (1, 0, 1))
        self.assertFalse(first_usage["cache_hit"])
        self.assertTrue(second_usage["cache_hit"])
        self.assertFalse(forced_usage["cache_hit"])

    def test_review_marks_visual_fallback(self):
        result, _usage, _adapter = self.run_fallback("belongs")
        review = review_markdown(result, self.transcript)
        self.assertIn("[visual fallback]", review)
        self.assertIn("Trigger: same slide gap", review)
        self.assertIn("rendered graph", review)

    def test_usage_records_visual_call_and_render(self):
        _result, usage, _adapter = self.run_fallback("belongs")
        self.assertEqual(usage["request_count"], 1)
        self.assertEqual(usage["total_tokens"], 14)
        self.assertEqual(usage["rendered_slides_inspected"], 1)


if __name__ == "__main__":
    unittest.main()
