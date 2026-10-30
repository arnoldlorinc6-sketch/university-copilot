from __future__ import annotations

from dataclasses import dataclass, field
import os
from .reasoning_config import ReasoningSettings


@dataclass(frozen=True)
class BackendSettings:
    database_url: str = "sqlite:///./backend/university_copilot_dev.db"
    service_version: str = "phase5b"
    device_token_days: int | None = 365
    openai_api_key: str | None = field(default=None, repr=False)
    transcription_model: str = "gpt-transcribe"
    transcription_timeout_seconds: float = 120.0
    transcription_max_upload_bytes: int = 12 * 1024 * 1024
    transcription_credits_per_minute: int = 0
    transcription_minimum_credits: int = 1
    transcription_reservation_buffer_bps: int = 12000
    transcription_provider_microdollars_per_minute: int = 0
    transcription_pricing_version: str = "unconfigured"
    transcription_reservation_hours: int = 2
    reasoning: ReasoningSettings = field(default_factory=ReasoningSettings)

    @property
    def transcription_available(self) -> bool:
        return bool(self.openai_api_key and self.transcription_credits_per_minute > 0)

    @classmethod
    def from_env(cls) -> "BackendSettings":
        raw_days = os.getenv("UNIVERSITY_COPILOT_DEVICE_TOKEN_DAYS", "365").strip()
        return cls(
            reasoning=ReasoningSettings.from_env(),
            database_url=os.getenv(
                "UNIVERSITY_COPILOT_DATABASE_URL",
                "sqlite:///./backend/university_copilot_dev.db",
            ),
            service_version=os.getenv("UNIVERSITY_COPILOT_BACKEND_VERSION", "phase5b"),
            device_token_days=None if raw_days.lower() in {"", "none"} else int(raw_days),
            openai_api_key=os.getenv("OPENAI_API_KEY") or None,
            transcription_model=os.getenv("UNIVERSITY_COPILOT_TRANSCRIPTION_MODEL", "gpt-transcribe"),
            transcription_timeout_seconds=float(os.getenv("UNIVERSITY_COPILOT_TRANSCRIPTION_TIMEOUT", "120")),
            transcription_max_upload_bytes=int(os.getenv("UNIVERSITY_COPILOT_TRANSCRIPTION_MAX_UPLOAD_BYTES", str(12 * 1024 * 1024))),
            transcription_credits_per_minute=int(os.getenv("UNIVERSITY_COPILOT_TRANSCRIPTION_CREDITS_PER_MINUTE", "0")),
            transcription_minimum_credits=int(os.getenv("UNIVERSITY_COPILOT_TRANSCRIPTION_MINIMUM_CREDITS", "1")),
            transcription_reservation_buffer_bps=int(os.getenv("UNIVERSITY_COPILOT_TRANSCRIPTION_RESERVATION_BUFFER_BPS", "12000")),
            transcription_provider_microdollars_per_minute=int(os.getenv("UNIVERSITY_COPILOT_TRANSCRIPTION_PROVIDER_MICRODOLLARS_PER_MINUTE", "0")),
            transcription_pricing_version=os.getenv("UNIVERSITY_COPILOT_TRANSCRIPTION_PRICING_VERSION", "unconfigured"),
            transcription_reservation_hours=int(os.getenv("UNIVERSITY_COPILOT_TRANSCRIPTION_RESERVATION_HOURS", "2")),
        )
