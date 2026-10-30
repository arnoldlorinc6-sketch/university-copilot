"""Immutable public contracts. Acquisition URLs stay with the Moodle owner."""
from dataclasses import dataclass
from datetime import date, datetime
import hashlib
import json


POLICY = 'consecutive-mp3-900-v1'


def identity(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True, default=str).encode()).hexdigest()


@dataclass(frozen=True)
class MaterialTarget:
    subject_id: str
    subject_name: str
    term_id: str
    term_label: str
    binding_revision: str
    moodle_course_id: int
    start: date | None = None
    end: date | None = None
    occurrence_id: str = ''
    occurrence_date: date | None = None
    same_day_count: int = 0
    undated: bool = False
    occurrence_start_local: datetime | None = None
    occurrence_end_local: datetime | None = None
    neptun_course_id: str = ''
    course_code: str = ''
    course_type: str = ''
    # Locally generated and persisted by Academic's BindingStore.  Live Neptun
    # subject identifiers are deliberately excluded from durable artifact IDs.
    local_subject_id: str = ''
    # Rebuilt from the current live Calendar; never a durable Neptun identity.
    number_dates: tuple[tuple[int, date], ...] = ()


@dataclass(frozen=True)
class MaterialSourceEdge:
    enrolled_course_id: int
    source_link_module_id: int
    destination_course_id: int
    destination_module_id: int
    provenance: str = 'visible_lecture_link'


@dataclass(frozen=True)
class MaterialCandidate:
    candidate_id: str
    moodle_course_id: int
    section_id: int
    module_id: int
    title: str
    kind: str
    owning_container: str
    stable_source_identity: str
    date_evidence: tuple = ()  # (ISO date, evidence type), never raw source text
    match_status: str = 'manual'
    match_reason: str = 'Choose explicitly; no verified teaching date.'
    supported: bool = True
    diagnostics: tuple = ()
    section_id_scheme: str = 'moodle_database'
    visible: bool = True
    container_identity: str = ''
    source_course_id: int = 0
    child_module_id: int | None = None
    container_title: str = ''
    terminal_filename: str = ''
    evidence_details: tuple = ()
    association: str = 'direct'
    inherited_date: str = ''
    source_edge: MaterialSourceEdge | None = None


@dataclass(frozen=True)
class ComponentResult:
    status: str = 'unresolved'
    candidates: tuple[MaterialCandidate, ...] = ()


@dataclass(frozen=True)
class SearchResult:
    slides: ComponentResult = ComponentResult()
    recording: ComponentResult = ComponentResult()
    status: str = 'complete'
    diagnostics: tuple = ()


@dataclass(frozen=True)
class LocalArtifact:
    root_relative_path: str
    media_type: str
    byte_size: int
    sha256: str
    source_identity: str
    created_at: str
    chunk_index: int | None = None
    chunk_start: float | None = None
    chunk_end: float | None = None
    duration: float | None = None
    ready_state: str = 'ready'


@dataclass(frozen=True)
class LectureBundle:
    target: MaterialTarget
    slide_candidate_id: str = ''
    recording_candidate_id: str = ''
    slide_artifact: LocalArtifact | None = None
    audio_artifacts: tuple[LocalArtifact, ...] = ()
    slide_status: str = 'not_selected'
    recording_status: str = 'not_selected'
    status: str = 'complete'
    diagnostics: tuple = ()
    pipeline_policy_version: str = POLICY


class MaterialError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


MESSAGES = {
    'authentication_required': 'Sign in to Moodle and search again.',
    'binding_unavailable': 'The saved Moodle course is unavailable. Check the binding in Academic; it has not been changed.',
    'read_failed': 'Moodle materials could not be inspected. Retry Search.',
    'incomplete_scope': 'Some containers could not be inspected; missing material is unresolved.',
    'unsupported_wrapper': 'This resource needs an unsupported wrapper or a separate course binding.',
    'cancelled': 'Cancelled; incomplete files were removed.',
    'dependencies_ffmpeg': 'Recording requires FFmpeg and ffprobe. Install them or set MATERIALS_FFMPEG and MATERIALS_FFPROBE to their executable paths.',
    'dependencies_playwright': 'Kaltura requires Playwright in the app Python environment. Install the optional requirements-kaltura.txt dependencies.',
    'dependencies_edge': 'Kaltura requires Microsoft Edge. Install Edge before retrieving this recording.',
    'kaltura_failed': 'Kaltura playback could not be resolved. It may require independent interactive access.',
    'audio_failed': 'Audio processing failed. Retry the recording; successful slides are preserved.',
    'download_failed': 'The selected file could not be downloaded.',
    'filesystem_failed': 'Local files could not be saved or verified. Check disk space and permissions.',
    'stale_selection': 'The selection or session changed. Search again.',
    'read_limit': 'The bounded search limit was reached. Some materials remain unresolved.',
}
