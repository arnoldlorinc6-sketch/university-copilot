"""Sanitized value types for optional TOTP enrollment import."""
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class TotpImportStatus(str, Enum):
    SUCCESS = 'success'
    NO_QR_DETECTED = 'no_qr_detected'
    QR_UNDECODABLE = 'qr_undecodable'
    NOT_TOTP = 'not_totp'
    INVALID_CONFIG = 'invalid_totp_config'
    UNSUPPORTED_CONFIG = 'unsupported_totp_config'
    INPUT_FAILURE = 'input_failure'


@dataclass(frozen=True)
class TotpConfig:
    secret: str = field(repr=False)
    issuer: str = ''
    account: str = ''
    digits: int = 6
    period: int = 30
    algorithm: str = 'SHA1'


@dataclass(frozen=True)
class TotpImportResult:
    status: TotpImportStatus
    config: TotpConfig | None = None
    strategy: str = ''
    qr_detected: bool = False
    perspective_corrected: bool = False
    manual_crop_recommended: bool = False
    diagnostics: tuple[str, ...] = ()

    @property
    def success(self):
        return self.status is TotpImportStatus.SUCCESS and self.config is not None


@dataclass(frozen=True)
class TotpPreview:
    code: str = field(repr=False)
    seconds_remaining: int = 0
    rolls_over_at: datetime | None = None


class TotpValidationError(ValueError):
    """Carries only a stable safe code; never the URI or parser exception."""
    def __init__(self, code: TotpImportStatus):
        self.code = code
        super().__init__(code.value)
