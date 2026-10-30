"""Small, injectable automatic-code resolver for the existing login boundary."""
from __future__ import annotations

from dataclasses import dataclass, field
import time

from .service import generate_totp_preview


@dataclass(frozen=True)
class TotpCodeDecision:
    status: str
    code: str = field(default='', repr=False)
    wait_ms: int = 0


class TotpCodeProvider:
    """Load one stored config and return a current code or a non-blocking wait."""

    def __init__(self, store, clock=None):
        self.store = store
        self.clock = clock or time.time

    def resolve(self):
        try:
            config = self.store.load()
            if config is None:
                return TotpCodeDecision('not_configured')
            now = float(self.clock())
            preview = generate_totp_preview(config, now)
            if preview.seconds_remaining <= 5:
                # Wait until the code is actually valid; never submit a future code.
                fractional = max(0.0, now - int(now))
                return TotpCodeDecision(
                    'wait', wait_ms=max(100, int((preview.seconds_remaining - fractional) * 1000) + 150))
            return TotpCodeDecision('ready', preview.code)
        except Exception:
            # Secure-storage and validation exceptions are intentionally collapsed.
            return TotpCodeDecision('unavailable')
