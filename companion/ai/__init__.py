"""Shared Phase 2 AI capability, provider and routing contracts."""
from .availability import AIAvailability
from .capabilities import (FeatureCapability, FeatureStage, ProviderCapability,
                           FEATURE_STAGES, STAGE_CAPABILITIES)
from .providers import (BillingDomain, ProviderAvailability, ProviderDescriptor,
                        ProviderId, ProviderRegistry)
from .routing import (AIRouter, APIRole, FeatureRoute, RouteDecision, RouteOutcome,
                      RouteReason, RoutingContext, RuntimeFailure)

__all__ = [
    "AIAvailability", "AIRouter", "APIRole", "BillingDomain", "FeatureCapability",
    "FeatureRoute", "FeatureStage", "ProviderAvailability", "ProviderCapability",
    "ProviderDescriptor", "ProviderId", "ProviderRegistry", "RouteDecision",
    "RouteOutcome", "RouteReason", "RoutingContext", "RuntimeFailure",
    "FEATURE_STAGES", "STAGE_CAPABILITIES",
]
