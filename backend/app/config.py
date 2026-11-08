from __future__ import annotations

from dataclasses import dataclass, field
import os
from .reasoning_config import ReasoningSettings


@dataclass(frozen=True)
class BackendSettings:
    database_url: str = field(default="sqlite:///./backend/university_copilot_dev.db", repr=False)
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
    environment: str = 'development'
    public_url: str | None = None
    temp_directory: str | None = None
    ai_execution_enabled: bool = True
    deployment_label: str = 'local'

    def validate(self):
        from .deployment import validate_settings, BackendConfigurationError
        try:
            validate_settings(self)
        except BackendConfigurationError:
            raise
        except Exception:
            raise BackendConfigurationError('Invalid backend configuration; check required environment settings.') from None

    @property
    def transcription_available(self) -> bool:
        return bool(self.ai_execution_enabled and self.openai_api_key and self.transcription_credits_per_minute > 0)

    @classmethod
    def from_env(cls) -> "BackendSettings":
        from .deployment import BackendConfigurationError
        environment = os.getenv('UNIVERSITY_COPILOT_BACKEND_ENV', 'development')
        try:
            settings = cls._from_env(environment)
            settings.validate()
            return settings
        except BackendConfigurationError:
            raise
        except Exception:
            if environment != 'development':
                raise BackendConfigurationError('Invalid production backend configuration; check required environment settings.') from None
            raise

    @classmethod
    def _from_env(cls, environment):
        from .deployment import BackendConfigurationError
        enabled = os.getenv('UNIVERSITY_COPILOT_AI_EXECUTION_ENABLED', '1')
        if enabled not in {'0', '1'}:
            raise BackendConfigurationError('UNIVERSITY_COPILOT_AI_EXECUTION_ENABLED must be 0 or 1.')
        if environment == 'production':
            # Development historically disables malformed pricing. Hosted startup
            # must reject malformed JSON, including otherwise-ignored stage overrides.
            import json
            for name in ('PRICING_JSON', 'STAGE_MODELS_JSON'):
                value = json.loads(os.getenv('UNIVERSITY_COPILOT_REASONING_' + name, '{}'))
                if not isinstance(value, dict):
                    raise ValueError()
        raw_days = os.getenv("UNIVERSITY_COPILOT_DEVICE_TOKEN_DAYS", "365").strip()
        return cls(
            ai_execution_enabled=enabled == '1',
            deployment_label=os.getenv('UNIVERSITY_COPILOT_DEPLOYMENT_LABEL', 'local'),
            environment=environment,
            public_url=os.getenv('UNIVERSITY_COPILOT_PUBLIC_URL') or None,
            temp_directory=os.getenv('UNIVERSITY_COPILOT_TEMP_DIRECTORY') or None,
            reasoning=ReasoningSettings.from_env(),
            database_url=os.getenv(
                "UNIVERSITY_COPILOT_DATABASE_URL",
                (os.getenv('DATABASE_URL', '') if environment == 'production'
                 else "sqlite:///./backend/university_copilot_dev.db"),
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
