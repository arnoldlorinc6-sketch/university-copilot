"""Backend-only stage mapping and explicitly configured integer service prices."""
from dataclasses import dataclass, field
import json
import os

from pydantic import BaseModel, ConfigDict, Field, model_validator

TASKS = ('lecture_alignment', 'lecture_notes', 'lecture_notes_evidence_repair',
         'visual_alignment_fallback')


class ModelPrice(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    input_credits_per_million: int = Field(gt=0)
    cached_input_credits_per_million: int = Field(ge=0)
    output_credits_per_million: int = Field(gt=0)

    @model_validator(mode='after')
    def conservative_cached_rate(self):
        if self.cached_input_credits_per_million > self.input_credits_per_million:
            raise ValueError('Cached price must not exceed regular input price')
        return self


@dataclass(frozen=True)
class ReasoningSettings:
    text_model: str = 'gpt-5.6-sol'
    visual_model: str = 'gpt-5.6-sol'
    stage_models: dict = field(default_factory=dict)
    prices: dict = field(default_factory=dict)
    pricing_version: str = 'unconfigured'
    timeout_seconds: float = 120.0
    max_request_bytes: int = 3 * 1024 * 1024
    max_input_bytes: int = 128 * 1024
    max_input_tokens: int = 65536
    max_output_tokens: int = 4096
    max_image_count: int = 2
    max_image_bytes: int = 1024 * 1024
    max_image_pixels: int = 16 * 1024 * 1024
    image_token_budget: int = 8192
    reservation_hours: int = 2
    result_retention_seconds: int = 86400

    def model_for(self, task):
        return self.stage_models.get(task, self.visual_model if task == 'visual_alignment_fallback' else self.text_model)

    def price_for(self, task):
        if task not in TASKS or not self.pricing_version or self.pricing_version == 'unconfigured':
            return None
        try:
            if set(self.stage_models) - set(TASKS) or any(not str(self.model_for(t)).strip() for t in TASKS):
                return None
            if min(self.timeout_seconds, self.max_request_bytes, self.max_input_bytes,
                   self.max_input_tokens, self.max_output_tokens, self.max_image_count,
                   self.max_image_bytes, self.max_image_pixels, self.image_token_budget,
                   self.reservation_hours, self.result_retention_seconds) <= 0:
                return None
            if self.max_output_tokens < 16:
                return None
            return ModelPrice.model_validate(self.prices[self.model_for(task)])
        except (KeyError, TypeError, ValueError):
            return None

    @classmethod
    def from_env(cls):
        prefix = 'UNIVERSITY_COPILOT_REASONING_'
        values = {}
        for name in ('text_model', 'visual_model', 'pricing_version'):
            values[name] = os.getenv(prefix + name.upper(), getattr(cls(), name))
        for name in ('max_request_bytes', 'max_input_bytes', 'max_input_tokens', 'max_output_tokens',
                     'max_image_count', 'max_image_bytes', 'max_image_pixels', 'image_token_budget',
                     'reservation_hours', 'result_retention_seconds'):
            values[name] = int(os.getenv(prefix + name.upper(), str(getattr(cls(), name))))
        values['timeout_seconds'] = float(os.getenv(prefix + 'TIMEOUT_SECONDS', '120'))
        for name, variable in [('prices', 'PRICING_JSON'), ('stage_models', 'STAGE_MODELS_JSON')]:
            try:
                value = json.loads(os.getenv(prefix + variable, '{}'))
                values[name] = value if isinstance(value, dict) else {}
            except ValueError:
                values[name] = {}
        return cls(**values)
