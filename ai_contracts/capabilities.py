"""Atomic provider capabilities and application feature composition."""
from enum import Enum


class ProviderCapability(str, Enum):
    STRUCTURED_TEXT_REASONING = "structured_text_reasoning"
    STRUCTURED_VISUAL_REASONING = "structured_visual_reasoning"
    AUDIO_TRANSCRIPTION = "audio_transcription"


class FeatureCapability(str, Enum):
    PLAN_ASSISTANT = "plan_assistant"
    LECTURE_NOTES = "lecture_notes"


class FeatureStage(str, Enum):
    PLAN_REASONING = "plan_reasoning"
    LECTURE_TRANSCRIPTION = "lecture_transcription"
    LECTURE_TEXT_REASONING = "lecture_text_reasoning"
    LECTURE_VISUAL_REASONING = "lecture_visual_reasoning"


STAGE_CAPABILITIES = {
    FeatureStage.PLAN_REASONING: ProviderCapability.STRUCTURED_TEXT_REASONING,
    FeatureStage.LECTURE_TRANSCRIPTION: ProviderCapability.AUDIO_TRANSCRIPTION,
    FeatureStage.LECTURE_TEXT_REASONING: ProviderCapability.STRUCTURED_TEXT_REASONING,
    FeatureStage.LECTURE_VISUAL_REASONING: ProviderCapability.STRUCTURED_VISUAL_REASONING,
}

FEATURE_STAGES = {
    FeatureCapability.PLAN_ASSISTANT: (FeatureStage.PLAN_REASONING,),
    FeatureCapability.LECTURE_NOTES: (
        FeatureStage.LECTURE_TRANSCRIPTION,
        FeatureStage.LECTURE_TEXT_REASONING,
        FeatureStage.LECTURE_VISUAL_REASONING,
    ),
}
