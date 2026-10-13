class PipelineError(Exception):
    """Safe, user-facing pipeline failure."""


class InputError(PipelineError):
    pass


class PDFError(PipelineError):
    pass


class AudioToolError(PipelineError):
    pass


class TranscriptionError(PipelineError):
    pass


class AlignmentError(PipelineError):
    pass


class NoteExtractionError(PipelineError):
    pass


class AnnotationError(PipelineError):
    pass


class StructuredOutputError(PipelineError):
    pass


class APIRateLimitError(PipelineError):
    pass


class ReasoningProviderError(PipelineError):
    pass


class PlanAuthenticationError(ReasoningProviderError):
    pass
