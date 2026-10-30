"""Service-credit arithmetic; reasoning tokens are already part of output tokens."""
from pydantic import BaseModel, ConfigDict, Field, model_validator


class ReasoningUsage(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    input_tokens: int = Field(ge=0)
    cached_input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    reasoning_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    image_tokens: int | None = Field(default=None, ge=0)

    @model_validator(mode='after')
    def consistent(self):
        if (self.cached_input_tokens > self.input_tokens or self.reasoning_tokens > self.output_tokens
                or self.total_tokens != self.input_tokens + self.output_tokens):
            raise ValueError('Inconsistent provider usage')
        return self


def charge_for_usage(usage, price):
    numerator = ((usage.input_tokens - usage.cached_input_tokens) * price.input_credits_per_million
                 + usage.cached_input_tokens * price.cached_input_credits_per_million
                 + usage.output_tokens * price.output_credits_per_million)
    return (numerator + 999999) // 1000000


def reservation_amount(config, price):
    # Reserve regular (not discounted cached) input plus the enforced output cap.
    return max(1, (config.max_input_tokens * price.input_credits_per_million
                   + config.max_output_tokens * price.output_credits_per_million + 999999) // 1000000)
