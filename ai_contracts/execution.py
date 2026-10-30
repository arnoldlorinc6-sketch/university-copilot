"""Local execution status, independent of UI, auth storage and routing policy."""
from dataclasses import dataclass
from enum import Enum
from typing import Protocol
from .capabilities import ProviderCapability


class FailureKind(str, Enum):
    AUTHENTICATION_REQUIRED = 'authentication_required'
    ACCOUNT_INELIGIBLE = 'account_ineligible'
    USAGE_EXHAUSTED = 'usage_exhausted'
    UNSUPPORTED_EXECUTION = 'unsupported_execution'
    TEMPORARILY_UNAVAILABLE = 'temporarily_unavailable'
    TIMEOUT = 'timeout'
    MALFORMED_OUTPUT = 'malformed_output'
    UNKNOWN = 'unknown'

    @property
    def routing_failure(self):
        """Value compatible with Phase 2's deliberately smaller failure model."""
        return {self.TIMEOUT: 'temporarily_unavailable',
                self.MALFORMED_OUTPUT: 'temporarily_unavailable',
                self.UNKNOWN: 'temporarily_unavailable'}.get(self, self.value)


@dataclass(frozen=True)
class ExecutionStatus:
    state: str
    failure: FailureKind | None = None

    @property
    def available(self):
        return self.state in {'connected', 'expired_refreshable'}


PAID_FALLBACK_FAILURES = frozenset({FailureKind.USAGE_EXHAUSTED,
    FailureKind.TEMPORARILY_UNAVAILABLE, FailureKind.TIMEOUT})


class StructuredExecutionProvider(Protocol):
    provider_name: str
    def supports(self, capability: ProviderCapability) -> bool: ...
    def status(self) -> ExecutionStatus: ...
    def request(self, **kwargs): ...
    def request_visual(self, **kwargs): ...
