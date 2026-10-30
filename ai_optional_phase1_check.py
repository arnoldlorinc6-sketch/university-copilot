"""Offline Phase 1 checks for optional AI and feature-local gating."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import asyncio
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

from companion.ai_availability import AIAvailability
from companion.ai import FeatureCapability
from companion.browser_view import QWebEngineView
from companion.materials_view import MaterialsView
from companion.plan_view import PlanView
from companion.window import MainWindow
from materials.lecture_notes import LectureNoteController, LectureNoteInputs
from planner.controller import PlanningController


class _Owner(QObject):
    def __init__(self, authenticated=True):
        super().__init__()
        self.authenticated = authenticated
        self.session_access = object()


class _PlanningSession:
    def __init__(self):
        self.reader = type("Reader", (), {"_cancelled": None})()
        self.history = []
        self.evaluation = None
        self.approved = None
        self.context = None
        self.revoked = 0

    def revoke(self):
        self.revoked += 1

    def prepare_message(self, message):
        return ""


class _Pipeline:
    calls = 0

    def run(self, pdf, audio, output, progress=None):
        type(self).calls += 1
        output = Path(output)
        output.mkdir(parents=True, exist_ok=True)
        notes = output / "notes.json"
        notes.write_text("{}", encoding="utf-8")
        return {"notes": notes}

    def annotate(self, pdf, notes, output):
        target = Path(output) / "annotated_slides.pdf"
        target.write_bytes(b"fixture")
        return {"pdf": target}


class _MaterialsService:
    def __init__(self, controller):
        self.lecture_notes = controller


class OptionalAIPhase1Check(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def pump(self, predicate, timeout=3):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate())

    def test_detection_without_configuration_is_offline_and_unavailable(self):
        environment = {key: value for key, value in os.environ.items()
                       if key not in {"OPENAI_API_KEY", "OPENAI_MODEL"}}
        with patch.dict(os.environ, environment, clear=True), \
             patch("planner.runtime.configuration", side_effect=ValueError("absent")), \
             patch("dotenv.dotenv_values", return_value={}), \
             patch("lecture_note_pipeline.chatgpt_auth.WindowsCredentialStore.load",
                   return_value=None), \
             patch("openai.OpenAI", side_effect=AssertionError("No OpenAI client")), \
             patch("openai.AsyncOpenAI", side_effect=AssertionError("No OpenAI client")):
            state = AIAvailability.detect()
        self.assertFalse(state.feature_available(FeatureCapability.PLAN_ASSISTANT))
        self.assertFalse(state.feature_available(FeatureCapability.LECTURE_NOTES))

    def test_fixed_state_is_injectable_without_real_credentials(self):
        state = AIAvailability.for_testing(chatgpt=False, api=True)
        state.refresh()
        self.assertTrue(state.feature_available(FeatureCapability.PLAN_ASSISTANT))
        self.assertTrue(state.feature_available(FeatureCapability.LECTURE_NOTES))
        state = AIAvailability.for_testing(chatgpt=True, api=False)
        self.assertTrue(state.feature_available(FeatureCapability.PLAN_ASSISTANT))
        self.assertFalse(state.feature_available(FeatureCapability.LECTURE_NOTES))

    def test_application_surfaces_and_non_ai_tabs_initialize_without_ai(self):
        state = AIAvailability.for_testing()
        with patch.object(QWebEngineView, "load") as loads, \
             patch("openai.OpenAI", side_effect=AssertionError("No OpenAI client")), \
             patch("openai.AsyncOpenAI", side_effect=AssertionError("No OpenAI client")):
            window = MainWindow(ai_availability=state)
        self.addCleanup(window.close)
        self.assertEqual(loads.call_count, 2)
        self.assertIsNotNone(window.neptun.browser)
        self.assertIsNotNone(window.moodle.browser)
        self.assertIsNotNone(window.workspace)
        self.assertEqual([window.tabs.tabText(i) for i in range(window.tabs.count())],
                         ["Keepalive", "Plan", "Register", "Academic", "Materials"])
        self.assertIsNotNone(window.tabs.widget(0))
        self.assertIsNotNone(window.tabs.widget(2))
        self.assertIsNotNone(window.academic)
        self.assertIsNotNone(window.materials)

    def test_plan_renders_setup_state_without_ai(self):
        view = PlanView(AIAvailability.for_testing())
        self.addCleanup(view.close)
        view.show()
        self.app.processEvents()
        self.assertFalse(view.ai_required.isHidden())
        self.assertTrue(view.plan_content.isHidden())
        self.assertIn("AI connection required", view.ai_required.findChildren(
            type(view.context_label))[0].text())

    def test_plan_gate_does_not_create_session_or_invoke_model(self):
        owner = _Owner()
        controller = PlanningController(owner, AIAvailability.for_testing())
        self.addCleanup(controller.close)
        replies = []
        controller.replied.connect(replies.append)
        with patch("planner.runtime.run_chat", side_effect=AssertionError("No model call")):
            controller.request("chat", "Make a plan")
        self.assertFalse(controller.busy)
        self.assertIsNone(controller.session)
        self.assertIn("AI connection required", replies[-1])

    def test_plan_existing_worker_path_is_reachable_when_available(self):
        owner = _Owner()
        controller = PlanningController(
            owner, AIAvailability.for_testing(api=True))
        self.addCleanup(controller.close)
        controller.session = _PlanningSession()
        calls = []

        async def fake_run(session, message, cancelled):
            calls.append((session, message, cancelled))
            return "Existing path reached"

        with patch("planner.runtime.run_chat", new=fake_run):
            controller.request("chat", "Make a plan")
            self.pump(lambda: not controller.busy)
        self.assertEqual(calls[0][1], "Make a plan")

    def test_materials_keeps_non_ai_controls_and_gates_notes(self):
        state = AIAvailability.for_testing()
        controller = LectureNoteController(tempfile.mkdtemp(), pipeline_factory=_Pipeline,
                                           ai_availability=state)
        self.addCleanup(controller.close)
        view = MaterialsView(ai_availability=state)
        self.addCleanup(view.close)
        view.service = _MaterialsService(controller)
        view.search_button.setEnabled(True)
        view.retrieve.setEnabled(True)
        view._render_notes()
        self.assertTrue(view.search_button.isEnabled())
        self.assertTrue(view.retrieve.isEnabled())
        self.assertTrue(view.search_button.isVisibleTo(view))
        self.assertTrue(view.retrieve.isVisibleTo(view))
        self.assertFalse(view.note_run.isEnabled())
        self.assertFalse(view.note_ai_required.isHidden())

    def test_materials_controller_gate_prevents_pipeline_creation(self):
        created = []
        controller = LectureNoteController(
            tempfile.mkdtemp(), pipeline_factory=lambda: created.append(True),
            ai_availability=AIAvailability.for_testing())
        self.addCleanup(controller.close)
        self.assertFalse(controller.start())
        self.assertFalse(created)
        self.assertIn("AI connection required", controller.status)

    def test_materials_existing_pipeline_path_is_reachable_when_available(self):
        _Pipeline.calls = 0
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            pdf, audio = root / "slides.pdf", root / "audio.mp3"
            pdf.write_bytes(b"pdf")
            audio.write_bytes(b"audio")
            controller = LectureNoteController(
                root, pipeline_factory=_Pipeline,
                ai_availability=AIAvailability.for_testing(chatgpt=True, api=True))
            self.addCleanup(controller.close)
            controller.inputs.selected = LectureNoteInputs(pdf, (audio,))
            self.assertTrue(controller.start())
            self.pump(lambda: not controller.busy)
            self.assertEqual(_Pipeline.calls, 1)
            self.assertTrue(controller.output_path.is_file())


if __name__ == "__main__":
    import socket
    original_connect = socket.socket.connect

    def local_only(sock, address):
        if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1"):
            return original_connect(sock, address)
        raise AssertionError("No external network in optional-AI checks")

    with patch("socket.socket.connect", new=local_only):
        unittest.main()
