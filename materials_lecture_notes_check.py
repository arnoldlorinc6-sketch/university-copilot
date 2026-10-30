"""Focused offline checks for the Materials lecture-note integration."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date
import hashlib
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QThread, QUrl
from PySide6.QtWidgets import QApplication

from companion.materials_view import MaterialsView
from lecture_note_pipeline.errors import PlanAuthenticationError
from materials.lecture_notes import (LectureNoteController, LectureNoteInputState,
                                     natural_path_key)
from materials.models import LectureBundle, LocalArtifact, MaterialTarget


def make_file(root, name, body=b"data"):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    return path


def artifact(root, path, kind, index=None):
    return LocalArtifact(str(path.relative_to(root)).replace("\\", "/"), kind,
                         path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest(),
                         "source", "now", chunk_index=index)


class FakePipeline:
    calls = []
    thread_ids = []
    fail = None
    cached = True

    def run(self, pdf, audio, output, progress=None):
        type(self).calls.append((Path(pdf), tuple(map(Path, audio)), Path(output)))
        type(self).thread_ids.append(threading.get_ident())
        for stage in ("preparing_slides", "transcribing_recording", "aligning_lecture",
                      "checking_visual_ambiguities", "extracting_notes"):
            if progress:
                progress(stage, self.cached if stage == "transcribing_recording" else None)
            time.sleep(.005)
        if self.fail:
            raise self.fail
        output = Path(output)
        output.mkdir(parents=True, exist_ok=True)
        notes = make_file(output, "notes.json", b"{}")
        return {"notes": notes}

    def annotate(self, pdf, notes, output):
        return {"pdf": make_file(Path(output), "annotated_slides.pdf", b"annotated")}


class FakeService:
    def __init__(self, controller):
        self.lecture_notes = controller


class LectureNotesChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        FakePipeline.calls = []
        FakePipeline.thread_ids = []
        FakePipeline.fail = None
        FakePipeline.cached = True
        self.controller = LectureNoteController(self.root, pipeline_factory=FakePipeline)

    def tearDown(self):
        self.controller.close()
        self.temp.cleanup()

    def pump(self, predicate, timeout=3):
        end = time.monotonic() + timeout
        while not predicate() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate())

    def bundle(self, audio_names=("lecture_001.mp3", "lecture_002.mp3", "lecture_003.mp3")):
        pdf = make_file(self.root, "download/slides.pdf", b"pdf")
        audios = [make_file(self.root, "download/" + name, name.encode()) for name in audio_names]
        target = MaterialTarget("s", "Subject", "t", "Term", "b", 1,
                                date(2026, 9, 1), date(2026, 9, 7))
        return LectureBundle(target, slide_artifact=artifact(self.root, pdf, "application/pdf"),
            audio_artifacts=tuple(artifact(self.root, item, "audio/mpeg", index)
                                  for index, item in enumerate(audios, 1)))

    def test_download_populates_pdf_and_every_audio_part(self):
        self.controller.sync_bundle("lecture", self.bundle())
        self.assertEqual(self.controller.inputs.selected.pdf.name, "slides.pdf")
        self.assertEqual([x.name for x in self.controller.inputs.selected.audio],
                         ["lecture_001.mp3", "lecture_002.mp3", "lecture_003.mp3"])

    def test_natural_order_handles_unpadded_numbers(self):
        self.controller.sync_bundle("lecture", self.bundle(("part_10.mp3", "part_2.mp3")))
        self.assertEqual([x.name for x in self.controller.inputs.selected.audio],
                         ["part_2.mp3", "part_10.mp3"])
        self.assertLess(natural_path_key("x_2.mp3"), natural_path_key("x_10.mp3"))

    def test_ordinary_audio_names_preserve_picker_order(self):
        state = LectureNoteInputState()
        second = make_file(self.root, "zeta.mp3")
        first = make_file(self.root, "alpha.mp3")
        state.choose_audio([second, first])
        self.assertEqual(state.selected.audio, (second, first))

    def test_manual_pdf_and_audio_overrides_are_independent(self):
        self.controller.sync_bundle("lecture", self.bundle())
        pdf = make_file(self.root, "manual.pdf")
        audio = make_file(self.root, "manual.mp3")
        self.controller.choose_pdf(pdf)
        self.controller.choose_audio([audio])
        self.assertEqual(self.controller.inputs.selected.pdf, pdf)
        self.assertEqual(self.controller.inputs.selected.audio, (audio,))

    def test_refresh_preserves_manual_overrides_and_reset_restores_both(self):
        bundle = self.bundle()
        self.controller.sync_bundle("lecture", bundle)
        manual_pdf = make_file(self.root, "manual.pdf")
        manual_audio = make_file(self.root, "manual.wav")
        self.controller.choose_pdf(manual_pdf)
        self.controller.choose_audio([manual_audio])
        self.controller.sync_bundle("lecture", bundle)
        self.assertEqual(self.controller.inputs.selected, type(self.controller.inputs.selected)(manual_pdf, (manual_audio,)))
        self.controller.reset()
        self.assertEqual(self.controller.inputs.selected, self.controller.inputs.defaults)

    def test_reset_with_one_default_type(self):
        state = LectureNoteInputState()
        pdf = make_file(self.root, "only.pdf")
        state.sync("x", pdf, ())
        state.choose_audio([make_file(self.root, "manual.mp3")])
        state.reset()
        self.assertEqual(state.selected.pdf, pdf)
        self.assertEqual(state.selected.audio, ())

    def test_new_context_discards_old_manual_override(self):
        one, two = self.bundle(), self.bundle(("other_1.mp3",))
        self.controller.sync_bundle("one", one)
        self.controller.choose_pdf(make_file(self.root, "manual.pdf"))
        self.controller.sync_bundle("two", two)
        self.assertEqual(self.controller.inputs.selected, self.controller.inputs.defaults)

    def test_empty_missing_type_and_duplicate_validation(self):
        state = LectureNoteInputState()
        self.assertIn("PDF", state.validate())
        pdf = make_file(self.root, "x.pdf")
        state.choose_pdf(pdf)
        self.assertIn("recording", state.validate())
        missing = self.root / "missing.mp3"
        state.choose_audio([missing])
        self.assertIn("missing", state.validate())
        state.choose_audio([pdf])
        self.assertIn("supported", state.validate())

    def test_pipeline_gets_exact_paths_off_ui_thread_and_blocks_duplicate(self):
        self.controller.sync_bundle("lecture", self.bundle())
        main_thread = threading.get_ident()
        self.assertTrue(self.controller.start())
        self.assertFalse(self.controller.start())
        self.pump(lambda: not self.controller.busy)
        pdf, audio, _ = FakePipeline.calls[0]
        self.assertEqual(pdf, self.controller.inputs.selected.pdf)
        self.assertEqual(audio, self.controller.inputs.selected.audio)
        self.assertNotEqual(FakePipeline.thread_ids[0], main_thread)

    def test_progress_cache_success_and_output(self):
        statuses = []
        self.controller.changed.connect(lambda: statuses.append(self.controller.status))
        self.controller.sync_bundle("lecture", self.bundle())
        self.controller.start()
        self.pump(lambda: not self.controller.busy)
        self.assertTrue(any("Transcribing recording - using cached result" in x for x in statuses))
        self.assertTrue(any("Checking visual ambiguities" in x for x in statuses))
        self.assertEqual(self.controller.status, "Annotated notes available.")
        self.assertEqual(self.controller.output_path.name, "annotated_slides.pdf")

    def test_stable_lecture_context_restores_existing_notes_after_source_path_changes(self):
        first = self.bundle()
        context = "lecture:" + "a" * 64
        self.controller.sync_bundle(context, first)
        output = self.root / "lecture_notes" / ("a" * 64) / "annotated_slides.pdf"
        make_file(output.parent, output.name, b"preserved notes")
        second = self.bundle(("replacement_001.mp3",))
        self.controller.sync_bundle(context, second)
        self.assertEqual(self.controller.output_path, output)
        self.assertEqual(self.controller.status, "Annotated notes available.")

    def test_readable_note_directory_and_legacy_migration(self):
        bundle = self.bundle()
        context = "lecture:" + "a" * 64
        legacy = self.root / "lecture_notes" / ("a" * 64)
        make_file(legacy, "annotated_slides.pdf", b"preserved notes")
        self.controller.sync_bundle(context, bundle, bundle.target)
        readable = self.root / "lecture_notes" / "Subject 2026.09.01 lecture notes"
        self.assertFalse(legacy.exists())
        self.assertEqual(self.controller.output_path, readable / "annotated_slides.pdf")
        self.assertEqual(self.controller.output_path.read_bytes(), b"preserved notes")

    def test_stage_failure_is_sanitized_and_auth_action_appears(self):
        self.controller.sync_bundle("lecture", self.bundle())
        FakePipeline.fail = RuntimeError("SECRET_BODY")
        self.controller.start()
        self.pump(lambda: not self.controller.busy)
        self.assertNotIn("SECRET_BODY", self.controller.status)
        FakePipeline.fail = PlanAuthenticationError("token=SECRET")
        self.controller.start()
        self.pump(lambda: not self.controller.busy)
        self.assertTrue(self.controller.auth_required)
        self.assertNotIn("SECRET", self.controller.status)

    def test_connect_uses_existing_auth_object_off_ui_thread(self):
        called = []
        class Auth:
            def authenticate(_self):
                called.append(threading.get_ident())
        controller = LectureNoteController(self.root, pipeline_factory=FakePipeline,
                                           auth_factory=Auth)
        self.addCleanup(controller.close)
        self.assertTrue(controller.connect_chatgpt())
        self.pump(lambda: not controller.busy)
        self.assertNotEqual(called, [threading.get_ident()])
        self.assertIn("ChatGPT connected", controller.status)

    def test_start_refreshes_connections_before_gating(self):
        from companion.ai import AIAvailability
        state = AIAvailability.for_testing()
        connected = AIAvailability.for_testing(chatgpt=True, api=True).registry
        state._detector = lambda: connected
        controller = LectureNoteController(self.root, pipeline_factory=FakePipeline,
                                           ai_availability=state)
        self.addCleanup(controller.close)
        controller.sync_bundle("lecture", self.bundle())
        self.assertTrue(controller.start())
        self.pump(lambda: not controller.busy)
        self.assertEqual(controller.status, "Annotated notes available.")

    def test_missing_transcription_preserves_connected_reasoning_status(self):
        from companion.ai import AIAvailability
        state = AIAvailability.for_testing(chatgpt=True, api=False)
        controller = LectureNoteController(self.root, pipeline_factory=FakePipeline,
                                           ai_availability=state)
        self.addCleanup(controller.close)
        self.assertFalse(controller.start())
        self.assertIn("Audio transcription is unavailable", controller.status)
        self.assertNotIn("AI connection required", controller.status)
        view = MaterialsView()
        self.addCleanup(view.close)
        view.service = FakeService(controller)
        view._render_notes()
        self.assertIn("Audio transcription is unavailable", view.note_ai_detail.text())

    def test_view_lists_all_parts_and_open_targets_generated_pdf(self):
        self.controller.sync_bundle("lecture", self.bundle())
        view = MaterialsView()
        view.service = FakeService(self.controller)
        self.controller.changed.connect(view._render_notes)
        view._render_notes()
        self.assertEqual(view.note_audio.count(), 3)
        output = make_file(self.root, "annotated_slides.pdf")
        self.controller.output_path = output
        view._render_notes()
        with patch("companion.materials_view.QDesktopServices.openUrl") as opened:
            view._open_note()
        self.assertEqual(Path(opened.call_args.args[0].toLocalFile()).resolve(), output.resolve())
        view.close()

    def test_materials_content_uses_vertical_scroll_area(self):
        view = MaterialsView()
        view.resize(900, 420)
        view.show()
        self.app.processEvents()
        self.assertTrue(view.scroll.widgetResizable())
        self.assertIs(view.scroll.widget(), view.scroll_content)
        self.assertGreater(view.scroll.verticalScrollBar().maximum(), 0)
        view.close()

    def test_sources_are_not_overwritten(self):
        self.controller.sync_bundle("lecture", self.bundle())
        paths = (self.controller.inputs.selected.pdf,) + self.controller.inputs.selected.audio
        before = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
        self.controller.start()
        self.pump(lambda: not self.controller.busy)
        self.assertEqual(before, {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths})


if __name__ == "__main__":
    unittest.main()
