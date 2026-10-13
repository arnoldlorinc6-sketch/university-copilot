"""Materials-side orchestration for the standalone lecture-note pipeline."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re

from PySide6.QtCore import QObject, QThread, Signal

from .artifacts import ArtifactStore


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

    def __init__(self, root=None, parent=None, pipeline_factory=None, auth_factory=None):
        super().__init__(parent)
        self.root = ArtifactStore(root).root
        self.inputs = LectureNoteInputState()
        self.status = "Choose a PDF and one or more recordings."
        self.output_path = None
        self.auth_required = False
        self._folder_name = ""
        self._worker = None
        self._preflight_auth = pipeline_factory is None
        self._pipeline_factory = pipeline_factory or self._default_pipeline
        self._auth_factory = auth_factory or self._default_auth

    @staticmethod
    def _default_pipeline():
        from lecture_note_pipeline.config import load_config
        from lecture_note_pipeline.pipeline import LectureNotePipeline
        return LectureNotePipeline(load_config())

    @staticmethod
    def _default_auth():
        from lecture_note_pipeline.chatgpt_auth import ChatGPTPlanAuth
        return ChatGPTPlanAuth()

    @property
    def busy(self):
        return self._worker is not None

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
        self.status = label + (" - using cached result" if cached is True else "")
        self.changed.emit()

    def _success(self, output):
        if output is None:
            self.auth_required = False
            self.status = "ChatGPT connected. Press Transcribe to continue."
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
