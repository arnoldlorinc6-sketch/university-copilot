"""Authoritative provider-selection policy; execution remains in adapters."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from ai_contracts.execution import FailureKind, PAID_FALLBACK_FAILURES

from .capabilities import (FEATURE_STAGES, STAGE_CAPABILITIES, FeatureCapability,
                           FeatureStage, ProviderCapability)
from .providers import (BillingDomain, ProviderAvailability, ProviderId,
                        ProviderRegistry)


class RuntimeFailure(str, Enum):
    USAGE_EXHAUSTED = "usage_exhausted"
    ACCOUNT_INELIGIBLE = "account_ineligible"
    UNSUPPORTED_EXECUTION = "unsupported_execution"
    TEMPORARILY_UNAVAILABLE = "temporarily_unavailable"
    AUTHENTICATION_REQUIRED = "authentication_required"


class RouteOutcome(str, Enum):
    SELECTED = "selected"
    UNAVAILABLE = "unavailable"
    AUTHORIZATION_REQUIRED = "authorization_required"


class RouteReason(str, Enum):
    CHATGPT_PREFERRED = "chatgpt_preferred"
    API_REQUIRED = "api_required"
    API_ONLY_AVAILABLE = "api_only_available"
    API_FALLBACK = "api_fallback"
    FALLBACK_NOT_AUTHORIZED = "fallback_not_authorized"
    PROVIDER_UNAVAILABLE = "provider_unavailable"


class APIRole(str, Enum):
    NONE = "none"
    REQUIRED = "required"
    FALLBACK = "fallback"


@dataclass(frozen=True)
class RouteDecision:
    stage: FeatureStage
    capability: ProviderCapability
    outcome: RouteOutcome
    reason: RouteReason
    selected_provider: ProviderId | None = None
    billing_domain: BillingDomain | None = None
    api_role: APIRole = APIRole.NONE
    authorization_required: bool = False
    runtime_failure: RuntimeFailure | None = None
    unavailable_reason: str = ""

    @property
    def available(self):
        return self.outcome is RouteOutcome.SELECTED

    @property
    def requires_paid_api_fallback(self):
        return self.api_role is APIRole.FALLBACK


@dataclass(frozen=True)
class RoutingContext:
    api_fallback_allowed: bool = False
    cached_transcript: bool = False
    visual_reasoning_required: bool = True
    runtime_failures: dict[FeatureStage, RuntimeFailure] = field(default_factory=dict)
    cached_stages: frozenset[FeatureStage] = frozenset()
    require_agent_session: bool = False
    api_credit_available: int | None = None
    hybrid_mode: bool = False


@dataclass(frozen=True)
class FeatureRoute:
    feature: FeatureCapability
    decisions: tuple[RouteDecision, ...]

    @property
    def available(self):
        return all(item.available for item in self.decisions)

    def for_stage(self, stage):
        return next((item for item in self.decisions if item.stage is stage), None)


class AIRouter:
    """Single decision point used by production and availability checks."""

    def __init__(self, registry: ProviderRegistry):
        self.registry = registry

    def route_stage(self, stage, *, fallback_allowed=False, runtime_failure=None,
                    require_agent_session=False, api_credit_available=None, failure_kind=None, hybrid_mode=False):
        capability = STAGE_CAPABILITIES[stage]
        chatgpt = self.registry.get(ProviderId.CHATGPT_PLAN)
        api = self.registry.get(ProviderId.COPILOT_API)
        chatgpt_supports = bool(chatgpt and chatgpt.supports(capability))
        chatgpt_ready = bool(chatgpt and chatgpt.can_supply(capability))
        api_ready = bool(api and api.can_supply(capability))
        if require_agent_session and stage is FeatureStage.PLAN_REASONING:
            api_ready = bool(api_ready and 'agent_session' in api.execution_surfaces)
        if api_credit_available is not None and api_credit_available <= 0:
            api_ready = False
        if runtime_failure is None and chatgpt is not None:
            runtime_failure = {
                ProviderAvailability.USAGE_EXHAUSTED: RuntimeFailure.USAGE_EXHAUSTED,
                ProviderAvailability.INELIGIBLE: RuntimeFailure.ACCOUNT_INELIGIBLE,
                ProviderAvailability.AUTH_REQUIRED: RuntimeFailure.AUTHENTICATION_REQUIRED,
                ProviderAvailability.TEMPORARILY_UNAVAILABLE: RuntimeFailure.TEMPORARILY_UNAVAILABLE,
            }.get(chatgpt.availability)
        if hybrid_mode and chatgpt_supports and not chatgpt_ready and runtime_failure is None:
            runtime_failure = (RuntimeFailure.AUTHENTICATION_REQUIRED if chatgpt.availability is ProviderAvailability.DISCONNECTED
                               else RuntimeFailure.TEMPORARILY_UNAVAILABLE)

        # A capability absent from ChatGPT is an API-required stage, not a
        # fallback from a failed ChatGPT request.
        if not chatgpt_supports:
            if api_ready:
                return self._selected(stage, capability, api, RouteReason.API_REQUIRED,
                                      APIRole.REQUIRED, runtime_failure)
            return self._unavailable(stage, capability, runtime_failure,
                                     "No configured provider supports this required stage.")

        # A supplied runtime failure means ChatGPT was selected/attempted and
        # could not serve this request. API use now requires explicit fallback.
        if runtime_failure is not None:
            if (failure_kind is not None and failure_kind not in PAID_FALLBACK_FAILURES
                    or runtime_failure in {RuntimeFailure.AUTHENTICATION_REQUIRED,
                                           RuntimeFailure.ACCOUNT_INELIGIBLE, RuntimeFailure.UNSUPPORTED_EXECUTION}):
                return self._unavailable(stage, capability, runtime_failure,
                                         'This ChatGPT failure is not eligible for paid fallback.')
            if api_ready and fallback_allowed:
                return self._selected(stage, capability, api, RouteReason.API_FALLBACK,
                                      APIRole.FALLBACK, runtime_failure)
            if api_ready:
                return RouteDecision(
                    stage, capability, RouteOutcome.AUTHORIZATION_REQUIRED,
                    RouteReason.FALLBACK_NOT_AUTHORIZED,
                    authorization_required=True, runtime_failure=runtime_failure,
                    unavailable_reason="Copilot API fallback has not been authorized.")
            return self._unavailable(stage, capability, runtime_failure,
                                     "ChatGPT could not serve this request and no API route is available.")

        if chatgpt_ready:
            return self._selected(stage, capability, chatgpt, RouteReason.CHATGPT_PREFERRED)
        if api_ready:
            return self._selected(stage, capability, api, RouteReason.API_ONLY_AVAILABLE)
        return self._unavailable(stage, capability, None,
                                 "No currently available provider can serve this stage.")

    def route_feature(self, feature, context=None):
        context = context or RoutingContext()
        stages = list(FEATURE_STAGES[feature])
        stages = [stage for stage in stages if stage not in context.cached_stages]
        if feature is FeatureCapability.LECTURE_NOTES:
            if context.cached_transcript:
                if FeatureStage.LECTURE_TRANSCRIPTION in stages:
                    stages.remove(FeatureStage.LECTURE_TRANSCRIPTION)
            if not context.visual_reasoning_required:
                if FeatureStage.LECTURE_VISUAL_REASONING in stages:
                    stages.remove(FeatureStage.LECTURE_VISUAL_REASONING)
        decisions = tuple(self.route_stage(
            stage,
            fallback_allowed=context.api_fallback_allowed,
            runtime_failure=context.runtime_failures.get(stage),
            require_agent_session=context.require_agent_session,
            api_credit_available=context.api_credit_available,
            hybrid_mode=context.hybrid_mode,
        ) for stage in stages)
        return FeatureRoute(feature, decisions)

    @staticmethod
    def _selected(stage, capability, provider, reason, api_role=APIRole.NONE,
                  runtime_failure=None):
        return RouteDecision(
            stage, capability, RouteOutcome.SELECTED, reason,
            selected_provider=provider.provider_id,
            billing_domain=provider.billing_domain,
            api_role=api_role,
            runtime_failure=runtime_failure,
        )

    @staticmethod
    def _unavailable(stage, capability, runtime_failure, reason):
        return RouteDecision(
            stage, capability, RouteOutcome.UNAVAILABLE,
            RouteReason.PROVIDER_UNAVAILABLE,
            runtime_failure=runtime_failure,
            unavailable_reason=reason,
        )
