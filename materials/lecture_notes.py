"""Materials-side orchestration for the standalone lecture-note pipeline."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re

from PySide6.QtCore import QObject, QThread, Signal

from .artifacts import ArtifactStore
from companion.ai import FeatureCapability


PDF_SUFFIXES = {".pdf"}
AUDIO_SUFFIXES = {".mp3", ".m4a", ".wav", ".flac", ".ogg", ".aac", ".mp4"}


def natural_path_key(path: str | Path):
    return tuple(int(piece) if piece.isdigit() else piece.casefold()
                 for piece in re.split(r"(\d+)", Path(path).name))


def ordered_audio(paths):
    values = tuple(Path(item) for item in paths)
    # Numbered multipart recordings are ordered numerically. For ordinary names,
    # retain the order returned by the native file picker.
    numbered = [re.match(r"^(.*?)(?:[_-])(\d+)$", item.stem) for item in values]
    if values and all(numbered) and len({match.group(1).casefold() for match in numbered}) == 1:
        return tuple(sorted(values, key=natural_path_key))
    return values


@dataclass(frozen=True)
class LectureNoteInputs:
    pdf: Path | None = None
    audio: tuple[Path, ...] = ()


class LectureNoteInputState:
    """Keeps downloaded defaults separate from explicit user overrides."""
    def __init__(self):
        self.context = None
        self.defaults = LectureNoteInputs()
        self.selected = LectureNoteInputs()
        self._manual_pdf = self._manual_audio = False

    def sync(self, context, pdf=None, audio=()):
        defaults = LectureNoteInputs(Path(pdf) if pdf else None, ordered_audio(audio))
        changed = context != self.context
        if changed:
            self.context = context
            self._manual_pdf = self._manual_audio = False
            self.defaults = defaults
            self.selected = defaults
            return True
        if defaults == self.defaults:
            return False
        self.defaults = defaults
        self.selected = LectureNoteInputs(
            self.selected.pdf if self._manual_pdf else defaults.pdf,
            self.selected.audio if self._manual_audio else defaults.audio)
        return True

    def choose_pdf(self, path):
        self._manual_pdf = True
        self.selected = LectureNoteInputs(Path(path), self.selected.audio)

    def choose_audio(self, paths):
        self._manual_audio = True
        ordered = ordered_audio(paths)
        self.selected = LectureNoteInputs(self.selected.pdf, ordered)

    def reset(self):
        self._manual_pdf = self._manual_audio = False
        self.selected = self.defaults

    def validate(self):
        if self.selected.pdf is None:
            return "Choose a slide PDF."
        if not self.selected.audio:
            return "Choose at least one recording file."
        if self.selected.pdf.suffix.casefold() not in PDF_SUFFIXES:
            return "The slide file must be a PDF."
        if any(path.suffix.casefold() not in AUDIO_SUFFIXES for path in self.selected.audio):
            return "Choose supported audio files."
        paths = (self.selected.pdf,) + self.selected.audio
        if len({str(path.resolve()).casefold() for path in paths}) != len(paths):
            return "The same input file was selected more than once."
        if any(not path.is_file() for path in paths):
            return "One or more selected files are missing."
        return ""


STAGE_LABELS = {
    "preparing_slides": "Preparing slides",
    "transcribing_recording": "Transcribing recording",
    "aligning_lecture": "Aligning lecture",
    "checking_visual_ambiguities": "Checking visual ambiguities",
    "extracting_notes": "Extracting notes",
    "creating_annotated_pdf": "Creating annotated PDF",
    "done": "Done",
}


class _LectureNoteWorker(QThread):
    stage_changed = Signal(str, object)
    succeeded = Signal(object)
    failed = Signal(str, str, bool)

    def __init__(self, parent, inputs, output, pipeline_factory, auth_only=False, auth_factory=None,
                 preflight_auth=False):
        super().__init__(parent)
        self.inputs, self.output = inputs, Path(output)
        self.pipeline_factory, self.auth_only, self.auth_factory = pipeline_factory, auth_only, auth_factory
        self.preflight_auth = preflight_auth
        self.current_stage = "preparing_slides"

    def _stage(self, stage, cached=None):
        from lecture_note_pipeline.errors import PipelineError
        if self.isInterruptionRequested():
            raise PipelineError("Lecture-note processing was cancelled.")
        self.current_stage = stage
        self.stage_changed.emit(stage, cached)

    def run(self):
        try:
            if self.auth_only:
                self.auth_factory().authenticate()
                self.succeeded.emit(None)
                return
            if self.preflight_auth:
                self.auth_factory().access_token(interactive=False)
            pipeline = self.pipeline_factory()
            adapter = getattr(pipeline, 'structured_adapter', None)
            session = getattr(adapter, 'session', None)
            if session is not None and hasattr(session, 'on_route'):
                session.on_route = lambda value: self.stage_changed.emit(self.current_stage, value)
            paths = pipeline.run(self.inputs.pdf, list(self.inputs.audio), self.output,
                                 progress=self._stage)
            self._stage("creating_annotated_pdf")
            annotated = pipeline.annotate(self.inputs.pdf, paths["notes"], self.output)["pdf"]
            self._stage("done")
            self.succeeded.emit(Path(annotated))
        except Exception as error:
            from lecture_note_pipeline.errors import PipelineError, PlanAuthenticationError
            auth_required = isinstance(error, PlanAuthenticationError)
            message = str(error) if isinstance(error, PipelineError) else "Lecture-note processing failed. Retry this stage."
            self.failed.emit(self.current_stage, message, auth_required)


class LectureNoteController(QObject):
    changed = Signal()

    def __init__(self, root=None, parent=None, pipeline_factory=None, auth_factory=None,
                 ai_availability=None):
        super().__init__(parent)
        if ai_availability is None:
            from companion.ai_availability import AIAvailability
            # An injected pipeline is an explicit offline/test execution path.
            ai_availability = (AIAvailability.for_testing(chatgpt=True, api=True)
                               if pipeline_factory is not None else AIAvailability.detect())
        self.ai_availability = ai_availability
        self.root = ArtifactStore(root).root
        self.inputs = LectureNoteInputState()
        self.status = "Choose a PDF and one or more recordings."
        self.output_path = None
        self.auth_required = False
        self._folder_name = ""
        self._worker = None
        self._preflight_auth = False  # Auth is stage-local; API-only/cached jobs need no ChatGPT.
        self._pipeline_factory = pipeline_factory or self._default_pipeline
        self._auth_factory = auth_factory or self._default_auth

    @staticmethod
    def _default_pipeline():
        from lecture_note_pipeline.config import load_config
        from companion.ai.execution import ExecutionSession, RoutedReasoning, RoutedTranscriber
        from lecture_note_pipeline.pipeline import LectureNotePipeline
        session = ExecutionSession()
        return LectureNotePipeline(load_config(), transcriber=RoutedTranscriber(session),
                                   structured_adapter=RoutedReasoning(session))

    @staticmethod
    def _default_auth():
        from lecture_note_pipeline.chatgpt_auth import ChatGPTPlanAuth
        return ChatGPTPlanAuth()

    @property
    def busy(self):
        return self._worker is not None

    def ai_available(self):
        cached_transcript = False
        cached_stages = set()
        try:
            if not self.inputs.validate():
                cached_transcript = (self._output_dir() / "transcript.json").is_file()
                from companion.ai import FeatureStage
                for name, stage in [('alignment.json', FeatureStage.LECTURE_TEXT_REASONING),
                                    ('notes.json', FeatureStage.LECTURE_VISUAL_REASONING)]:
                    if cached_transcript and (self._output_dir() / name).is_file() and (self._output_dir() / 'notes.json').is_file():
                        cached_stages.add(stage)
        except (OSError, ValueError, TypeError):
            pass
        return self.ai_availability.feature_available(
            FeatureCapability.LECTURE_NOTES,
            cached_transcript=cached_transcript, cached_stages=frozenset(cached_stages),
            visual_reasoning_required=False)

    def ai_unavailable_message(self):
        from companion.ai import FeatureStage
        if not any(provider.available for provider in self.ai_availability.registry.providers()):
            return ("AI connection required for lecture notes. You can still find and download "
                    "materials. Connect AI to transcribe recordings and generate lecture notes.")
        route = self.ai_availability.route(FeatureCapability.LECTURE_NOTES)
        transcription = route.for_stage(FeatureStage.LECTURE_TRANSCRIPTION)
        if transcription is not None and not transcription.available:
            return ("Audio transcription is unavailable. Connect or refresh Copilot API in AI settings. "
                    "Your ChatGPT connection is separate and does not transcribe audio.")
        return ("Lecture-note reasoning is unavailable. Connect ChatGPT or Copilot API in AI settings. "
                "You can still find and download materials.")

    def sync_bundle(self, context, bundle, target=None):
        from .artifacts import lecture_notes_folder_name
        self._folder_name = lecture_notes_folder_name(target) if target is not None else ""
        pdf, audio = None, ()
        if bundle is not None:
            store = ArtifactStore(self.root)
            if bundle.slide_artifact and store.valid(bundle.slide_artifact):
                pdf = store.owned(bundle.slide_artifact.root_relative_path)
            audio = tuple(store.owned(item.root_relative_path) for item in bundle.audio_artifacts
                          if store.valid(item))
        if self.inputs.sync(context, pdf, audio):
            existing = self._output_dir() / "annotated_slides.pdf" if isinstance(context, str) and context.startswith("lecture:") else None
            self.output_path = existing if existing and existing.is_file() else None
            self.status = ("Annotated notes available." if self.output_path else
                           "Downloaded files selected." if pdf or audio else
                           "Choose a PDF and one or more recordings.")
            self.changed.emit()

    def choose_pdf(self, path):
        if not self.busy and path:
            self.inputs.choose_pdf(path)
            self.output_path = None
            self.changed.emit()

    def choose_audio(self, paths):
        if not self.busy and paths:
            self.inputs.choose_audio(paths)
            self.output_path = None
            self.changed.emit()

    def reset(self):
        if not self.busy:
            self.inputs.reset()
            self.output_path = None
            self.status = "Downloaded files restored."
            self.changed.emit()

    def _output_dir(self):
        context = self.inputs.context
        if isinstance(context, str) and context.startswith("lecture:"):
            key = context.split(":", 1)[1]
            if re.fullmatch(r"[0-9a-f]{64}", key):
                legacy = self.root / "lecture_notes" / key
                if self._folder_name:
                    readable = self.root / "lecture_notes" / self._folder_name
                    if legacy.is_dir():
                        if readable.exists():
                            return legacy
                        try:
                            readable.parent.mkdir(parents=True, exist_ok=True)
                            legacy.replace(readable)
                        except OSError:
                            return legacy
                    return readable
                return legacy
        selected = self.inputs.selected
        data = [(str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns)
                for path in (selected.pdf,) + selected.audio]
        key = hashlib.sha256(json.dumps(data, ensure_ascii=True).encode()).hexdigest()
        return self.root / "lecture_notes" / key

    def start(self):
        if self.busy:
            return False
        self.ai_availability.refresh()
        if not self.ai_available():
            self.status = self.ai_unavailable_message()
            self.changed.emit()
            return False
        error = self.inputs.validate()
        if error:
            self.status = error
            self.changed.emit()
            return False
        self.output_path = None
        self.auth_required = False
        self._worker = _LectureNoteWorker(self, self.inputs.selected, self._output_dir(), self._pipeline_factory,
                                          auth_factory=self._auth_factory,
                                          preflight_auth=self._preflight_auth)
        self._connect_worker()
        self._worker.start()
        self.changed.emit()
        return True

    def connect_chatgpt(self):
        if self.busy:
            return False
        self.status = "Connecting ChatGPT in your browser..."
        self._worker = _LectureNoteWorker(self, LectureNoteInputs(), self.root, None,
                                          auth_only=True, auth_factory=self._auth_factory)
        self._connect_worker()
        self._worker.start()
        self.changed.emit()
        return True

    def _connect_worker(self):
        self._worker.stage_changed.connect(self._stage)
        self._worker.succeeded.connect(self._success)
        self._worker.failed.connect(self._failure)
        self._worker.finished.connect(self._finished)

    def _stage(self, stage, cached):
        label = STAGE_LABELS.get(stage, "Processing lecture")
        if isinstance(cached, dict):
            if cached.get('cached'):
                self.status = label + ' - using cached result'
            elif cached.get('billing_domain') == 'copilot_api':
                self.status = label + ' - Copilot API (uses Copilot Credits)' + (
                    ' - authorized fallback' if cached.get('fallback') else '')
            elif cached.get('provider') == 'chatgpt_plan':
                self.status = label + ' - ChatGPT'
            else:
                self.status = label
            self.changed.emit()
            return
        self.status = label + (" - using cached result" if cached is True else "")
        self.changed.emit()

    def _success(self, output):
        if output is None:
            self.ai_availability.refresh()
            self.auth_required = False
            self.status = ("ChatGPT connected. Press Transcribe to continue."
                           if self.ai_available() else
                           "AI setup is incomplete. Lecture-note processing is still unavailable.")
        else:
            self.output_path = Path(output)
            self.status = "Annotated notes available."
        self.changed.emit()

    def _failure(self, stage, message, auth_required):
        self.auth_required = auth_required
        label = STAGE_LABELS.get(stage, "Lecture-note processing")
        self.status = ("Connect ChatGPT to continue." if auth_required else f"{label} failed: {message}")
        self.changed.emit()

    def _finished(self):
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.deleteLater()
        self.changed.emit()

    def close(self):
        if self._worker is not None:
            self._worker.requestInterruption()
            self._worker.wait(30000)
