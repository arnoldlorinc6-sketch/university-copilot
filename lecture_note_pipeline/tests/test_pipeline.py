import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
import pymupdf
from openai import RateLimitError

from lecture_note_pipeline.alignment import (AlignmentResponse, VisualFallbackResponse, align,
    review_markdown as alignment_review)
from lecture_note_pipeline.api import OpenAIStructuredAdapter, OpenAITranscriber
from lecture_note_pipeline.config import PipelineConfig, SlidesConfig, TranscriptionConfig
from lecture_note_pipeline.errors import APIRateLimitError, AlignmentError, PDFError, StructuredOutputError, TranscriptionError
from lecture_note_pipeline.models import (AlignmentRecord, NoteBullet, NoteEvidence, SlideNotes,
    StageUsage, TranscriptDocument, UsageDocument)
from lecture_note_pipeline.notes import (INSTRUCTIONS as NOTE_INSTRUCTIONS, POLICY_VERSION as NOTES_POLICY_VERSION,
    EVIDENCE_INSTRUCTIONS, REPAIR_INSTRUCTIONS, NotesResponse, allowed_evidence_by_slide,
    deduplicate_adjacent_notes, extract_notes, review_markdown as notes_review)
from lecture_note_pipeline.pipeline import LectureNotePipeline
from lecture_note_pipeline.slides import extract_slides
from lecture_note_pipeline.transcription import AudioInfo, AudioTools, make_windows, transcribe_audio


class FakeAudioTools(AudioTools):
    def __init__(self, durations):
        self.durations = durations
        self.extractions = []

    def probe(self, path):
        return self.durations[path.name]

    def extract(self, source, start_s, duration_s, destination):
        self.extractions.append((source.name, start_s, duration_s))
        destination.write_bytes(b"synthetic audio")


class FakeTranscriber:
    def __init__(self, failure=None):
        self.calls = []
        self.failure = failure

    def transcribe(self, path, model, language, prompt):
        self.calls.append((Path(path).name, model, language, prompt))
        if self.failure:
            raise self.failure
        return f"Magyar előadás {len(self.calls)} fontos vizsgán.", {"total_tokens": 7}


class FakeStructured:
    def __init__(self, responses=None, fail_alignment=False):
        self.responses = list(responses or [])
        self.calls = []
        self.fail_alignment = fail_alignment

    def request(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs["schema_name"] == "lecture_alignment":
            if self.fail_alignment:
                raise AlignmentError("synthetic failure")
            if self.responses:
                value = self.responses.pop(0)
            else:
                ids = [item["segment_id"] for item in kwargs["payload"]["transcript"]]
                first = kwargs["payload"]["transcript"][0] if ids else None
                value = AlignmentResponse(records=[] if not ids else [AlignmentRecord(slide_number=1,
                    start_s=first["start_s"], end_s=kwargs["payload"]["transcript"][-1]["end_s"],
                    segment_ids=ids, status="aligned", rationale="Direct topical continuity")],
                    unassigned_segment_ids=[])
        else:
            if self.responses:
                value = self.responses.pop(0)
            else:
                value = NotesResponse(slides=[SlideNotes(slide_number=item["slide_number"],
                    status="no_additional_content", bullets=[]) for item in kwargs["payload"]["slides"]])
        return value, {"input_tokens": 5, "output_tokens": 3, "total_tokens": 8}


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.pdf = self.root / "lecture.pdf"
        document = pymupdf.open()
        page = document.new_page()
        page.insert_text((72, 72), "Sav-bazis pufferek es fontos orvosi kemia")
        page = document.new_page()
        page.insert_text((72, 72), "Cim")
        document.save(self.pdf)
        document.close()
        self.audio1 = self.root / "audio_001.mp3"
        self.audio2 = self.root / "audio_002.mp3"
        self.audio1.write_bytes(b"first audio fixture")
        self.audio2.write_bytes(b"second audio fixture")
        self.tools = FakeAudioTools({self.audio1.name: 100.0, self.audio2.name: 20.0})
        self.config = PipelineConfig()

    def slides(self):
        return extract_slides(self.pdf, self.root / "slides.json", SlidesConfig())[0]

    def transcript(self):
        return transcribe_audio([self.audio1, self.audio2], self.slides(), self.root / "transcript.json",
            TranscriptionConfig(), FakeTranscriber(), tools=self.tools)[0]

    def test_pdf_extraction_numbering_and_sparse_page(self):
        result, cached = extract_slides(self.pdf, self.root / "slides.json", SlidesConfig())
        self.assertFalse(cached)
        self.assertEqual([slide.slide_number for slide in result.slides], [1, 2])
        self.assertEqual(result.slides[0].extraction_status, "ok")
        self.assertEqual(result.slides[1].extraction_status, "sparse_text")
        self.assertEqual(json.loads((self.root / "slides.json").read_text(encoding="utf-8"))["slides"][0]["slide_number"], 1)

    def test_missing_pdf_reader_is_not_reported_as_bad_pdf(self):
        with patch.dict('sys.modules', {'pymupdf': None}):
            with self.assertRaisesRegex(PDFError, 'PDF reader is missing'):
                self.slides()
        self.assertFalse((self.root / 'slides.json').exists())

    def test_password_protected_pdf_has_actionable_error(self):
        locked = self.root / 'locked.pdf'
        with pymupdf.open(self.pdf) as document:
            document.save(locked, encryption=pymupdf.PDF_ENCRYPT_AES_256,
                          owner_pw='synthetic-owner', user_pw='synthetic-reader')
        with self.assertRaisesRegex(PDFError, 'password-protected'):
            extract_slides(locked, self.root / 'slides.json', SlidesConfig())

    def test_invalid_pdf_still_has_sanitized_read_error(self):
        self.pdf.write_bytes(b'not a PDF; synthetic private content')
        with self.assertRaisesRegex(PDFError, 'Slides PDF could not be read'):
            self.slides()

    def test_slide_fingerprint_cache_and_change(self):
        first, _ = extract_slides(self.pdf, self.root / "slides.json", SlidesConfig())
        second, cached = extract_slides(self.pdf, self.root / "slides.json", SlidesConfig())
        self.assertTrue(cached)
        self.assertEqual(first.fingerprint, second.fingerprint)
        changed, cached = extract_slides(self.pdf, self.root / "slides.json", SlidesConfig(sparse_text_threshold=2))
        self.assertFalse(cached)
        self.assertNotEqual(first.fingerprint, changed.fingerprint)

    def test_audio_order_global_offsets_windows_and_overlap(self):
        infos = [AudioInfo(self.audio1, 100, "a"), AudioInfo(self.audio2, 20, "b")]
        windows = make_windows(infos, 90, 2)
        self.assertEqual([(w.source.path.name, w.local_start_s, w.local_end_s, w.global_start_s, w.global_end_s)
                          for w in windows], [("audio_001.mp3", 0, 90, 0, 90),
                          ("audio_001.mp3", 88, 100, 88, 100), ("audio_002.mp3", 0, 20, 100, 120)])

    def test_global_offsets_across_fifteen_minute_chunks(self):
        infos = [AudioInfo(self.audio1, 900, "a"), AudioInfo(self.audio2, 900, "b")]
        windows = make_windows(infos, 90, 2)
        first_of_second = next(window for window in windows if window.source.path == self.audio2)
        self.assertEqual((first_of_second.local_start_s, first_of_second.global_start_s), (0, 900))

    def test_transcript_schema_order_and_discrete_overlap(self):
        adapter = FakeTranscriber()
        result, cached, usage = transcribe_audio([self.audio1, self.audio2], self.slides(),
            self.root / "transcript.json", TranscriptionConfig(), adapter, tools=self.tools)
        self.assertFalse(cached)
        self.assertEqual(result.audio_files, ["audio_001.mp3", "audio_002.mp3"])
        self.assertEqual([(s.segment_id, s.start_s, s.end_s) for s in result.segments],
                         [("seg_0001", 0, 90), ("seg_0002", 88, 100), ("seg_0003", 100, 120)])
        self.assertEqual(usage["request_count"], 3)
        self.assertEqual(len(adapter.calls), 3)
        TranscriptDocument.model_validate_json((self.root / "transcript.json").read_text(encoding="utf-8"))

    def test_transcript_cache_avoids_paid_calls(self):
        adapter = FakeTranscriber()
        first, _, _ = transcribe_audio([self.audio1], self.slides(), self.root / "transcript.json",
            TranscriptionConfig(), adapter, tools=self.tools)
        second, cached, _ = transcribe_audio([self.audio1], self.slides(), self.root / "transcript.json",
            TranscriptionConfig(), adapter, tools=self.tools)
        self.assertTrue(cached)
        self.assertEqual(first, second)
        self.assertEqual(len(adapter.calls), 2)

    def test_force_transcription_bypasses_cache(self):
        adapter = FakeTranscriber()
        transcribe_audio([self.audio1], self.slides(), self.root / "transcript.json",
            TranscriptionConfig(), adapter, tools=self.tools)
        calls = len(adapter.calls)
        transcribe_audio([self.audio1], self.slides(), self.root / "transcript.json",
            TranscriptionConfig(), adapter, tools=self.tools, force=True)
        self.assertEqual(len(adapter.calls), calls * 2)

    def test_alignment_unassigned_and_ambiguous_transition(self):
        transcript = self.transcript()
        response = AlignmentResponse(records=[
            AlignmentRecord(slide_number=1, start_s=0, end_s=90, segment_ids=["seg_0001"],
                            status="aligned", rationale="Terms match"),
            AlignmentRecord(slide_number=2, start_s=88, end_s=100, segment_ids=["seg_0002"],
                            status="ambiguous", rationale="Possible transition"),
            AlignmentRecord(slide_number=None, start_s=100, end_s=120, segment_ids=["seg_0003"],
                            status="unassigned", rationale="No slide evidence")],
            unassigned_segment_ids=["seg_0003"])
        result, _, _ = align(self.slides(), transcript, self.root / "alignment.json",
                             self.config.alignment, FakeStructured([response]))
        self.assertEqual(result.records[1].status, "ambiguous")
        self.assertEqual(result.unassigned_segment_ids, ["seg_0003"])
        self.assertIn("Possible transition", alignment_review(result, transcript))

    def test_alignment_requires_all_segments(self):
        transcript = self.transcript()
        response = AlignmentResponse(records=[AlignmentRecord(slide_number=1, start_s=0, end_s=90,
            segment_ids=["seg_0001"], status="aligned", rationale="match")], unassigned_segment_ids=[])
        with self.assertRaises(StructuredOutputError):
            align(self.slides(), transcript, self.root / "alignment.json", self.config.alignment,
                  FakeStructured([response]))

    def test_alignment_rejects_invented_exact_transition_time(self):
        transcript = self.transcript()
        response = AlignmentResponse(records=[AlignmentRecord(slide_number=1, start_s=12, end_s=90,
            segment_ids=["seg_0001"], status="aligned", rationale="unsupported precision"),
            AlignmentRecord(slide_number=None, start_s=88, end_s=120,
                segment_ids=["seg_0002", "seg_0003"], status="unassigned", rationale="rest")],
            unassigned_segment_ids=["seg_0002", "seg_0003"])
        with self.assertRaises(StructuredOutputError):
            align(self.slides(), transcript, self.root / "alignment.json", self.config.alignment,
                  FakeStructured([response]))

    def test_notes_no_content_and_exam_critical_evidence(self):
        transcript = self.transcript()
        alignment = align(self.slides(), transcript, self.root / "alignment.json",
                          self.config.alignment, FakeStructured())[0]
        response = NotesResponse(slides=[
            SlideNotes(slide_number=1, status="notes_added", bullets=[NoteBullet(
                text="Ezt vizsgán biztosan tudni kell.", exam_critical=True,
                evidence=[NoteEvidence(segment_id="seg_0001", start_s=0, end_s=90)])]),
            SlideNotes(slide_number=2, status="no_additional_content", bullets=[])])
        notes, _, _ = extract_notes(self.slides(), transcript, alignment, self.root / "notes.json",
                                    self.config.notes, FakeStructured([response]))
        self.assertTrue(notes.slides[0].bullets[0].exam_critical)
        rendered = notes_review(notes)
        self.assertNotIn("VIZSGA/FONTOS", rendered)
        self.assertIn("No note added", rendered)

    def test_note_prompt_uses_proposition_level_redundancy(self):
        self.assertEqual(NOTES_POLICY_VERSION, "notes-v5-adjacent-dedup")
        self.assertIn("spoken factual proposition", NOTE_INSTRUCTIONS)
        self.assertIn("merely appearing on the slide does NOT", NOTE_INSTRUCTIONS)
        self.assertIn("only when the slide already explicitly communicates essentially the same factual proposition",
                      NOTE_INSTRUCTIONS)
        self.assertIn("Do not repeat the same factual proposition on multiple slides", NOTE_INSTRUCTIONS)

    def test_adjacent_duplicate_with_shared_evidence_keeps_native_slide(self):
        evidence = [NoteEvidence(segment_id="seg_0001", start_s=0, end_s=90)]
        slides = [
            SlideNotes(slide_number=1, status="notes_added", bullets=[NoteBullet(
                text="Egy szögperc egy fok hatvanadrésze.", evidence=evidence, exam_critical=False)]),
            SlideNotes(slide_number=2, status="notes_added", bullets=[NoteBullet(
                text="A szögperc a fok 1/60 része.", evidence=evidence, exam_critical=True)])]
        alignment = SimpleNamespace(records=[AlignmentRecord(slide_number=2, start_s=0, end_s=90,
            segment_ids=["seg_0001"], status="aligned", rationale="native")])
        result = deduplicate_adjacent_notes(slides, alignment)
        self.assertEqual(result[0].status, "no_additional_content")
        self.assertEqual(result[0].bullets, [])
        self.assertEqual(len(result[1].bullets), 1)
        self.assertTrue(result[1].bullets[0].exam_critical)

    def test_adjacent_distinct_propositions_are_preserved(self):
        evidence = [NoteEvidence(segment_id="seg_0001", start_s=0, end_s=90)]
        slides = [
            SlideNotes(slide_number=1, status="notes_added", bullets=[NoteBullet(
                text="A cornea adja a szem legnagyobb törőerejét.", evidence=evidence,
                exam_critical=False)]),
            SlideNotes(slide_number=2, status="notes_added", bullets=[NoteBullet(
                text="A közelre nézés akkomodációt igényel.", evidence=evidence,
                exam_critical=False)])]
        alignment = SimpleNamespace(records=[AlignmentRecord(slide_number=1, start_s=0, end_s=90,
            segment_ids=["seg_0001"], status="aligned", rationale="native")])
        result = deduplicate_adjacent_notes(slides, alignment)
        self.assertEqual([len(item.bullets) for item in result], [1, 1])

    def test_note_prompt_includes_term_formula_and_heading_explanations(self):
        for expected in ("definitions", "interpretations of formulas", "conditions", "exceptions",
                         "misconceptions", "factual elaboration", "A formula alone",
                         "A heading alone"):
            with self.subTest(expected=expected):
                self.assertIn(expected, NOTE_INSTRUCTIONS)

    def test_note_prompt_excludes_restatement_anecdote_and_unclear_claims(self):
        for expected in ("personal anecdotes", "administrative", "verbal restatement of the same fact",
                         "outside knowledge", "If audio evidence or alignment is unclear",
                         "never invent"):
            with self.subTest(expected=expected):
                self.assertIn(expected, NOTE_INSTRUCTIONS)

    def test_note_prompt_preserves_distinct_factual_additions(self):
        self.assertIn("distinct factual additions as separate concise bullets", NOTE_INSTRUCTIONS)
        self.assertIn("definition, condition, and exception", NOTE_INSTRUCTIONS)

    def test_note_evidence_times_are_normalized_to_local_windows(self):
        transcript = self.transcript()
        alignment = align(self.slides(), transcript, self.root / "alignment.json",
                          self.config.alignment, FakeStructured())[0]
        response = NotesResponse(slides=[SlideNotes(slide_number=1, status="notes_added", bullets=[
            NoteBullet(text="Állítás", exam_critical=False,
                       evidence=[NoteEvidence(segment_id="seg_0001", start_s=1, end_s=90)])]),
            SlideNotes(slide_number=2, status="no_additional_content", bullets=[])])
        notes = extract_notes(self.slides(), transcript, alignment, self.root / "notes.json",
            self.config.notes, FakeStructured([response]))[0]
        evidence = notes.slides[0].bullets[0].evidence[0]
        self.assertEqual((evidence.start_s, evidence.end_s), (0, 90))

    def test_note_evidence_must_reference_an_aligned_segment(self):
        transcript = self.transcript()
        response_alignment = AlignmentResponse(records=[
            AlignmentRecord(slide_number=1, start_s=0, end_s=90, segment_ids=["seg_0001"],
                            status="aligned", rationale="match"),
            AlignmentRecord(slide_number=None, start_s=88, end_s=120,
                segment_ids=["seg_0002", "seg_0003"], status="unassigned", rationale="none")],
            unassigned_segment_ids=["seg_0002", "seg_0003"])
        alignment = align(self.slides(), transcript, self.root / "alignment.json",
            self.config.alignment, FakeStructured([response_alignment]))[0]
        response = NotesResponse(slides=[SlideNotes(slide_number=1, status="notes_added", bullets=[
            NoteBullet(text="Állítás", exam_critical=False,
                       evidence=[NoteEvidence(segment_id="seg_0002", start_s=88, end_s=100)])]),
            SlideNotes(slide_number=2, status="no_additional_content", bullets=[])])
        with self.assertRaises(StructuredOutputError):
            extract_notes(self.slides(), transcript, alignment, self.root / "notes.json",
                          self.config.notes, FakeStructured([response, response]))

    def _boundary_note_inputs(self):
        transcript = self.transcript()
        response_alignment = AlignmentResponse(records=[
            AlignmentRecord(slide_number=1, start_s=0, end_s=90, segment_ids=["seg_0001"],
                            status="aligned", rationale="one"),
            AlignmentRecord(slide_number=2, start_s=88, end_s=100, segment_ids=["seg_0002"],
                            status="probable", rationale="boundary"),
            AlignmentRecord(slide_number=None, start_s=100, end_s=120,
                segment_ids=["seg_0003"], status="unassigned", rationale="none")],
            unassigned_segment_ids=["seg_0003"])
        alignment = align(self.slides(), transcript, self.root / "alignment.json",
            self.config.alignment, FakeStructured([response_alignment]))[0]
        return transcript, alignment

    @staticmethod
    def _note_response(slide_number, segment_id, text="BizonyĂ­tott ĂˇllĂ­tĂˇs"):
        return NotesResponse(slides=[SlideNotes(slide_number=number,
            status="notes_added" if number == slide_number else "no_additional_content",
            bullets=[NoteBullet(text=text, exam_critical=False,
                evidence=[NoteEvidence(segment_id=segment_id, start_s=1, end_s=2)])]
                if number == slide_number else []) for number in (1, 2)])

    def test_allowed_evidence_accepts_previous_slide_boundary(self):
        transcript, alignment = self._boundary_note_inputs()
        pools = allowed_evidence_by_slide(self.slides(), transcript, alignment)
        self.assertEqual(pools[2], ["seg_0001", "seg_0002"])
        notes = extract_notes(self.slides(), transcript, alignment, self.root / "notes.json",
            self.config.notes, FakeStructured([self._note_response(2, "seg_0001")]))[0]
        self.assertEqual(notes.slides[1].bullets[0].evidence[0].segment_id, "seg_0001")

    def test_allowed_evidence_accepts_next_slide_boundary(self):
        transcript, alignment = self._boundary_note_inputs()
        pools = allowed_evidence_by_slide(self.slides(), transcript, alignment)
        self.assertEqual(pools[1], ["seg_0001", "seg_0002"])
        notes = extract_notes(self.slides(), transcript, alignment, self.root / "notes.json",
            self.config.notes, FakeStructured([self._note_response(1, "seg_0002")]))[0]
        self.assertEqual(notes.slides[0].bullets[0].evidence[0].segment_id, "seg_0002")

    def test_existing_nonlocal_evidence_is_rejected_after_one_repair(self):
        transcript, alignment = self._boundary_note_inputs()
        invalid = self._note_response(1, "seg_0003")
        adapter = FakeStructured([invalid, invalid])
        with self.assertRaisesRegex(StructuredOutputError, "after one repair"):
            extract_notes(self.slides(), transcript, alignment, self.root / "notes.json",
                          self.config.notes, adapter)
        self.assertEqual(len(adapter.calls), 2)
        self.assertFalse((self.root / "notes.json").exists())

    def test_nonexistent_evidence_is_rejected_after_one_repair(self):
        transcript, alignment = self._boundary_note_inputs()
        invalid = self._note_response(1, "seg_missing")
        with self.assertRaisesRegex(StructuredOutputError, "after one repair"):
            extract_notes(self.slides(), transcript, alignment, self.root / "notes.json",
                self.config.notes, FakeStructured([invalid, invalid]))

    def test_invalid_evidence_gets_one_successful_repair_and_is_saved(self):
        transcript, alignment = self._boundary_note_inputs()
        invalid = self._note_response(2, "seg_missing")
        repaired = self._note_response(2, "seg_0001")
        adapter = FakeStructured([invalid, repaired])
        notes = extract_notes(self.slides(), transcript, alignment, self.root / "notes.json",
            self.config.notes, adapter)[0]
        self.assertEqual(len(adapter.calls), 2)
        self.assertEqual(adapter.calls[1]["instructions"], REPAIR_INSTRUCTIONS)
        self.assertEqual(notes.slides[1].bullets[0].evidence[0].segment_id, "seg_0001")
        self.assertTrue((self.root / "notes.json").is_file())
        diagnostics = list((self.root / "notes_rejected" / "test_adapter").glob("*.json"))
        self.assertEqual(len(diagnostics), 1)
        body = json.loads(diagnostics[0].read_text(encoding="utf-8"))
        self.assertEqual(body["final_validation_result"], "repaired_and_accepted")

    def test_rejected_note_diagnostics_are_sanitized(self):
        transcript, alignment = self._boundary_note_inputs()
        secret = "sk-test-do-not-leak"
        invalid = self._note_response(1, "seg_missing", secret)
        with self.assertRaises(StructuredOutputError):
            extract_notes(self.slides(), transcript, alignment, self.root / "notes.json",
                self.config.notes, FakeStructured([invalid, invalid]))
        diagnostic = next((self.root / "notes_rejected" / "test_adapter").glob("*.json"))
        content = diagnostic.read_text(encoding="utf-8")
        self.assertNotIn(secret, content)
        self.assertIn("[redacted]", content)
        self.assertIn("rejected", content)

    def test_note_payload_scopes_transcript_to_each_slide(self):
        transcript = self.transcript()
        response_alignment = AlignmentResponse(records=[
            AlignmentRecord(slide_number=1, start_s=0, end_s=90, segment_ids=["seg_0001"],
                            status="aligned", rationale="one"),
            AlignmentRecord(slide_number=2, start_s=88, end_s=100, segment_ids=["seg_0002"],
                            status="aligned", rationale="two"),
            AlignmentRecord(slide_number=None, start_s=100, end_s=120, segment_ids=["seg_0003"],
                            status="unassigned", rationale="none")], unassigned_segment_ids=["seg_0003"])
        alignment = align(self.slides(), transcript, self.root / "alignment.json",
            self.config.alignment, FakeStructured([response_alignment]))[0]
        adapter = FakeStructured()
        extract_notes(self.slides(), transcript, alignment, self.root / "notes.json",
                      self.config.notes, adapter)
        rows = adapter.calls[0]["payload"]["slides"]
        self.assertEqual(rows[0]["allowed_evidence_ids"], ["seg_0001", "seg_0002"])
        self.assertEqual(rows[1]["allowed_evidence_ids"], ["seg_0001", "seg_0002"])
        self.assertEqual([x["segment_id"] for x in rows[0]["aligned_transcript"]],
                         rows[0]["allowed_evidence_ids"])
        self.assertIn("allowed_evidence_ids", EVIDENCE_INSTRUCTIONS)

    def test_validated_note_batches_resume_without_api_calls(self):
        transcript = self.transcript()
        alignment = align(self.slides(), transcript, self.root / "alignment.json",
                          self.config.alignment, FakeStructured())[0]
        first = FakeStructured()
        extract_notes(self.slides(), transcript, alignment, self.root / "notes.json",
                      self.config.notes, first)
        (self.root / "notes.json").unlink()
        second = FakeStructured()
        extract_notes(self.slides(), transcript, alignment, self.root / "notes.json",
                      self.config.notes, second)
        self.assertEqual(second.calls, [])

    def test_malformed_structured_output(self):
        response = SimpleNamespace(output_text="{not-json", usage=None)
        client = SimpleNamespace(responses=SimpleNamespace(create=lambda **kwargs: response))
        adapter = OpenAIStructuredAdapter(client)
        with self.assertRaises(StructuredOutputError):
            adapter.request(model="gpt-5.6-sol", effort="medium", instructions="x", payload={},
                schema_name="x", schema=AlignmentResponse.model_json_schema(), result_model=AlignmentResponse,
                error_type=AlignmentError)

    def test_rate_limit_is_distinct_and_sanitized(self):
        request = httpx.Request("POST", "https://api.openai.com/v1/audio/transcriptions")
        response = httpx.Response(429, request=request)
        error = RateLimitError("secret raw body", response=response, body={"secret": "raw"})
        client = SimpleNamespace(audio=SimpleNamespace(transcriptions=SimpleNamespace(
            create=lambda **kwargs: (_ for _ in ()).throw(error))))
        chunk = self.root / "chunk.mp3"
        chunk.write_bytes(b"audio")
        with self.assertRaises(APIRateLimitError) as caught:
            OpenAITranscriber(client).transcribe(chunk, "gpt-transcribe", "hu", "prompt")
        self.assertNotIn("secret", str(caught.exception))

    def test_api_schemas_are_strict_and_require_every_property(self):
        def check(value):
            if isinstance(value, dict):
                if value.get("type") == "object":
                    self.assertFalse(value.get("additionalProperties", True))
                    self.assertEqual(set(value.get("required", [])), set(value.get("properties", {})))
                for child in value.values():
                    check(child)
            elif isinstance(value, list):
                for child in value:
                    check(child)
        check(AlignmentResponse.model_json_schema())
        check(VisualFallbackResponse.model_json_schema())
        check(NotesResponse.model_json_schema())

    def test_partial_stage_resume_does_not_retranscribe(self):
        transcriber = FakeTranscriber()
        output = self.root / "out"
        pipeline = LectureNotePipeline(self.config, transcriber=transcriber,
            structured_adapter=FakeStructured(fail_alignment=True), audio_tools=self.tools)
        with self.assertRaises(AlignmentError):
            pipeline.run(self.pdf, [self.audio1], output)
        calls = len(transcriber.calls)
        self.assertTrue((output / "slides.json").is_file())
        self.assertTrue((output / "transcript.json").is_file())
        self.assertFalse((output / "alignment.json").exists())
        LectureNotePipeline(self.config, transcriber=transcriber, structured_adapter=FakeStructured(),
                            audio_tools=self.tools).run(self.pdf, [self.audio1], output)
        self.assertEqual(len(transcriber.calls), calls)
        self.assertTrue((output / "notes.json").is_file())

    def test_full_pipeline_cache_and_usage(self):
        transcriber, structured = FakeTranscriber(), FakeStructured()
        pipeline = LectureNotePipeline(self.config, transcriber=transcriber,
            structured_adapter=structured, audio_tools=self.tools)
        output = self.root / "out"
        paths = pipeline.run(self.pdf, [self.audio1, self.audio2], output)
        self.assertTrue(all(path.is_file() for path in paths.values()))
        first_calls = (len(transcriber.calls), len(structured.calls))
        pipeline.run(self.pdf, [self.audio1, self.audio2], output)
        self.assertEqual((len(transcriber.calls), len(structured.calls)), first_calls)
        usage = UsageDocument.model_validate_json((output / "usage.json").read_text(encoding="utf-8"))
        self.assertTrue(usage.transcription.cache_hit)
        self.assertTrue(usage.alignment.cache_hit)
        self.assertTrue(usage.notes.cache_hit)
        self.assertEqual(usage.transcription.request_count, 3)
        self.assertEqual(usage.alignment.total_tokens, 8)
        self.assertEqual(usage.notes.total_tokens, 8)

    def test_secret_in_api_failure_is_not_exposed_or_saved(self):
        secret = "sk-test-do-not-leak"
        adapter = FakeTranscriber(RuntimeError(secret))
        with self.assertRaises(TranscriptionError) as caught:
            transcribe_audio([self.audio1], self.slides(), self.root / "transcript.json",
                TranscriptionConfig(), adapter, tools=self.tools)
        self.assertNotIn(secret, str(caught.exception))
        self.assertFalse((self.root / "transcript.json").exists())
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(secret, path.read_bytes().decode("utf-8", errors="ignore"))


if __name__ == "__main__":
    unittest.main()
