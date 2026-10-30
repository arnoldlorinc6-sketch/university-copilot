from __future__ import annotations

from dataclasses import dataclass


def ceil_div(value: int, divisor: int) -> int:
    return (value + divisor - 1) // divisor


@dataclass(frozen=True)
class TranscriptionPrice:
    duration_ms: int
    actual_credits: int
    reserved_credits: int
    provider_cost_microdollars: int
    version: str

    def as_dict(self):
        return {
            "duration_ms": self.duration_ms,
            "actual_credits": self.actual_credits,
            "reserved_credits": self.reserved_credits,
            "provider_cost_microdollars": self.provider_cost_microdollars,
            "version": self.version,
        }


def price_transcription(*, duration_ms: int, credits_per_minute: int,
                        minimum_credits: int, reservation_buffer_bps: int,
                        provider_microdollars_per_minute: int, version: str) -> TranscriptionPrice:
    if duration_ms <= 0 or credits_per_minute <= 0:
        raise ValueError("Transcription pricing is not configured")
    actual = max(minimum_credits, ceil_div(duration_ms * credits_per_minute, 60_000))
    reserved = max(actual, ceil_div(actual * reservation_buffer_bps, 10_000))
    provider = ceil_div(duration_ms * max(0, provider_microdollars_per_minute), 60_000)
    return TranscriptionPrice(duration_ms, actual, reserved, provider, version)
