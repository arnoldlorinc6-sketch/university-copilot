"""Pure descriptors and explicit executor lookup; no routing side effects."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType

from .capabilities import ProviderCapability


class ProviderId(str, Enum):
    CHATGPT_PLAN = "chatgpt_plan"
    COPILOT_API = "copilot_api"


class BillingDomain(str, Enum):
    CHATGPT_PLAN = "chatgpt_plan"
    COPILOT_API = "copilot_api"


class ProviderAvailability(str, Enum):
    AVAILABLE = "available"
    DISCONNECTED = "disconnected"
    NOT_CONFIGURED = "not_configured"
    AUTH_REQUIRED = "auth_required"
    USAGE_EXHAUSTED = "usage_exhausted"
    INELIGIBLE = "ineligible"
    TEMPORARILY_UNAVAILABLE = "temporarily_unavailable"


CHATGPT_CAPABILITIES = frozenset({
    ProviderCapability.STRUCTURED_TEXT_REASONING,
    ProviderCapability.STRUCTURED_VISUAL_REASONING,
})

API_CAPABILITIES = frozenset({
    ProviderCapability.STRUCTURED_TEXT_REASONING,
    ProviderCapability.STRUCTURED_VISUAL_REASONING,
    ProviderCapability.AUDIO_TRANSCRIPTION,
})


@dataclass(frozen=True)
class ProviderDescriptor:
    provider_id: ProviderId
    billing_domain: BillingDomain
    supported_capabilities: frozenset[ProviderCapability]
    available_capabilities: frozenset[ProviderCapability]
    availability: ProviderAvailability
    availability_reason: str = ""
    execution_surfaces: frozenset[str] = frozenset()

    @property
    def available(self):
        return self.availability is ProviderAvailability.AVAILABLE

    def supports(self, capability):
        return capability in self.supported_capabilities

    def can_supply(self, capability):
        return self.available and capability in self.available_capabilities


def chatgpt_plan_descriptor(connected=False, *, availability=None,
                            available_capabilities=None, reason=""):
    state = availability or (ProviderAvailability.AVAILABLE if connected
                             else ProviderAvailability.DISCONNECTED)
    capabilities = (CHATGPT_CAPABILITIES if state is ProviderAvailability.AVAILABLE
                    else frozenset()) if available_capabilities is None else frozenset(available_capabilities)
    return ProviderDescriptor(
        ProviderId.CHATGPT_PLAN, BillingDomain.CHATGPT_PLAN, CHATGPT_CAPABILITIES,
        capabilities, state, reason, frozenset({'structured_reasoning', 'agent_session'}))


def copilot_api_descriptor(configured=False, *, availability=None,
                           available_capabilities=None, reason=""):
    state = availability or (ProviderAvailability.AVAILABLE if configured
                             else ProviderAvailability.NOT_CONFIGURED)
    capabilities = (API_CAPABILITIES if state is ProviderAvailability.AVAILABLE
                    else frozenset()) if available_capabilities is None else frozenset(available_capabilities)
    return ProviderDescriptor(
        ProviderId.COPILOT_API, BillingDomain.COPILOT_API, API_CAPABILITIES,
        capabilities, state, reason, frozenset({'structured_reasoning', 'audio_transcription'}))


class ProviderRegistry:
    def __init__(self, providers=(), *, executors=None):
        values = {provider.provider_id: provider for provider in providers}
        self._providers = MappingProxyType(values)
        self._executors = MappingProxyType(dict(executors or {}))

    def executor(self, provider_id):
        """Explicit execution lookup; never performs routing or fallback."""
        return self._executors.get(provider_id)

    def get(self, provider_id):
        return self._providers.get(provider_id)

    def providers(self):
        return tuple(self._providers.values())
