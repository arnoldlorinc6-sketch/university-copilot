from enum import Enum
from .auth import MoodleError


class ErrorCode(str, Enum):
    COURSE_NOT_FOUND = 'COURSE_NOT_FOUND'
    COURSE_AMBIGUOUS = 'COURSE_AMBIGUOUS'
    LECTURE_AREA_NOT_FOUND = 'LECTURE_AREA_NOT_FOUND'
    LECTURE_AREA_AMBIGUOUS = 'LECTURE_AREA_AMBIGUOUS'
    DATE_NOT_FOUND = 'DATE_NOT_FOUND'
    DATE_AMBIGUOUS = 'DATE_AMBIGUOUS'
    DATE_CONFLICT = 'DATE_CONFLICT'
    LECTURE_NOT_FOUND = 'LECTURE_NOT_FOUND'
    LECTURE_AMBIGUOUS = 'LECTURE_AMBIGUOUS'
    SLIDES_NOT_FOUND = 'SLIDES_NOT_FOUND'
    SLIDES_AMBIGUOUS = 'SLIDES_AMBIGUOUS'
    RECORDING_NOT_FOUND = 'RECORDING_NOT_FOUND'
    RECORDING_AMBIGUOUS = 'RECORDING_AMBIGUOUS'
    RESOURCE_RESOLUTION_FAILED = 'RESOURCE_RESOLUTION_FAILED'
    DOWNLOAD_FAILED = 'DOWNLOAD_FAILED'
    KALTURA_ACQUISITION_FAILED = 'KALTURA_ACQUISITION_FAILED'
    AUDIO_SEGMENTATION_FAILED = 'AUDIO_SEGMENTATION_FAILED'
    INVALID_REQUEST = 'INVALID_REQUEST'
    BUNDLE_FAILED = 'BUNDLE_FAILED'


class ResolutionError(MoodleError):
    def __init__(self, code, message, candidates=None):
        self.code = ErrorCode(code)
        self.candidates = candidates or []
        super().__init__(message)

    def as_dict(self):
        return {'code': self.code.value, 'message': str(self), 'candidates': self.candidates}
