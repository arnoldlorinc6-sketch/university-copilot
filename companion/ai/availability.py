"""Local provider detection and feature availability for Phase 2 gating."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from typing import Callable

from .capabilities import FeatureCapability, ProviderCapability
from .providers import (API_CAPABILITIES, CHATGPT_CAPABILITIES, ProviderRegistry,
                        chatgpt_plan_descriptor, copilot_api_descriptor)
from .routing import AIRouter, RoutingContext


class AIAvailability:
    """Feature availability derived from provider descriptors and pure routes."""

    def __init__(self, registry: ProviderRegistry,
                 detector: Callable[[], ProviderRegistry] | None = None, settings=None):
        self.registry = registry
        self.router = AIRouter(registry)
        self._detector = detector
        from .settings import AISettings
        self.settings = settings or AISettings()

    @classmethod
    def detect(cls):
        registry = _detect_registry()
        from .settings import AISettingsStore
        return cls(registry, _detect_registry, AISettingsStore().load())

    @classmethod
    def for_testing(cls, *, chatgpt=False, api=False, chatgpt_capabilities=None,
                    api_capabilities=None):
        chat_caps = (CHATGPT_CAPABILITIES if chatgpt else frozenset()) if chatgpt_capabilities is None \
            else frozenset(chatgpt_capabilities)
        api_caps = (API_CAPABILITIES if api else frozenset()) if api_capabilities is None \
            else frozenset(api_capabilities)
        return cls(ProviderRegistry((
            chatgpt_plan_descriptor(chatgpt, available_capabilities=chat_caps),
            copilot_api_descriptor(api, available_capabilities=api_caps),
        )))

    def refresh(self):
        if self._detector is not None:
            self.registry = self._detector()
            self.router = AIRouter(self.registry)
            from .settings import AISettingsStore
            self.settings = AISettingsStore().load()
        return self

    def route(self, feature, *, cached_transcript=False, visual_reasoning_required=True,
              api_fallback_allowed=None, runtime_failures=None, cached_stages=frozenset()):
        router = self.router
        if self.settings.mode == 'api_only':
            from .providers import ProviderId
            router = AIRouter(ProviderRegistry((chatgpt_plan_descriptor(False),
                self.registry.get(ProviderId.COPILOT_API) or copilot_api_descriptor(False))))
        return router.route_feature(feature, RoutingContext(
            api_fallback_allowed=self.settings.paid_fallback if api_fallback_allowed is None else api_fallback_allowed,
            cached_transcript=cached_transcript,
            visual_reasoning_required=visual_reasoning_required,
            runtime_failures=runtime_failures or {},
            cached_stages=cached_stages,
            require_agent_session=self._detector is not None or self.settings.mode == 'api_only',
            hybrid_mode=self._detector is not None and self.settings.mode == 'hybrid',
        ))

    def feature_available(self, feature, **kwargs):
        return self.route(feature, **kwargs).available


def _module_available(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, AttributeError, ValueError):
        return False


def _plan_api_configured():
    if not (_module_available("openai") and _module_available("agents")):
        return False
    try:
        from planner.runtime import configuration, direct_plan_enabled
        if not direct_plan_enabled():
            return False
        model, key = configuration()
        return bool(model and key)
    except Exception:
        return False


def _local_openai_key_present():
    if os.environ.get("OPENAI_API_KEY"):
        return True
    try:
        from dotenv import dotenv_values
        root = Path(__file__).resolve().parents[2]
        return bool(dotenv_values(root / ".env").get("OPENAI_API_KEY"))
    except Exception:
        return False


def _backend_transcription_ready():
    if os.getenv("UNIVERSITY_COPILOT_BACKEND_TRANSCRIPTION_ENABLED", "").casefold() not in {"1", "true", "yes"}:
        return False
    try:
        from companion.backend_storage import WindowsBackendCredentialStore
        return WindowsBackendCredentialStore().load() is not None
    except Exception:
        return False


def _direct_transcription_ready():
    from companion.backend_transcription import direct_transcription_enabled
    return (_module_available("openai") and direct_transcription_enabled()
            and _local_openai_key_present())


def _chatgpt_credentials_present():
    try:
        from lecture_note_pipeline.providers import ChatGPTPlanProvider
        return ChatGPTPlanProvider().status().available
    except Exception:
        return False


def _detect_development_registry():
    chatgpt = _chatgpt_credentials_present()
    from planner.runtime import direct_plan_enabled
    local_api = direct_plan_enabled() and _module_available("openai") and _local_openai_key_present()
    plan_api = _plan_api_configured()
    api_capabilities = set()
    if local_api:
        api_capabilities.update({ProviderCapability.STRUCTURED_TEXT_REASONING,
                                 ProviderCapability.STRUCTURED_VISUAL_REASONING})
    if _backend_transcription_ready() or _direct_transcription_ready():
        api_capabilities.add(ProviderCapability.AUDIO_TRANSCRIPTION)
    # Report backend reasoning only for explicit development adapters. This is
    # an availability observation, not authority to reroute production inference.
    from companion.backend_reasoning import backend_reasoning_enabled
    if backend_reasoning_enabled():
        try:
            from companion.backend_capabilities import cached_capabilities
            from companion.backend_config import BackendClientConfig
            from companion.backend_storage import WindowsBackendCredentialStore
            observed = cached_capabilities(BackendClientConfig.from_env().base_url,
                                           WindowsBackendCredentialStore().load())
            for capability in (ProviderCapability.STRUCTURED_TEXT_REASONING,
                               ProviderCapability.STRUCTURED_VISUAL_REASONING):
                if observed.get(capability.value) is True:
                    api_capabilities.add(capability)
        except Exception:
            pass
    if plan_api:
        # The current Plan Agents execution path is API text reasoning. The
        # future router is not yet used to invoke it.
        api_capabilities.add(ProviderCapability.STRUCTURED_TEXT_REASONING)
    api = bool(api_capabilities)
    from .providers import ProviderId
    from lecture_note_pipeline.providers import ChatGPTPlanProvider
    executor = ChatGPTPlanProvider()
    return ProviderRegistry((
        chatgpt_plan_descriptor(chatgpt),
        copilot_api_descriptor(api, available_capabilities=api_capabilities),
    ), executors={ProviderId.CHATGPT_PLAN: executor})


def _detect_registry():
    from .settings import AISettingsStore
    from .providers import ProviderId, ProviderAvailability
    from lecture_note_pipeline.providers import ChatGPTPlanProvider
    from companion.backend_capabilities import cached_capabilities
    from companion.backend_config import BackendClientConfig
    from companion.backend_storage import WindowsBackendCredentialStore
    executor = ChatGPTPlanProvider(max_retries=0)
    status = executor.status()
    connected = _chatgpt_credentials_present()
    state = {'reauthentication_required': ProviderAvailability.AUTH_REQUIRED,
             'authentication_required': ProviderAvailability.AUTH_REQUIRED,
             'account_ineligible': ProviderAvailability.INELIGIBLE,
             'usage_exhausted': ProviderAvailability.USAGE_EXHAUSTED,
             'temporarily_unavailable': ProviderAvailability.TEMPORARILY_UNAVAILABLE}.get(status.state)
    chat = chatgpt_plan_descriptor(connected, availability=state)
    try:
        observed = cached_capabilities(BackendClientConfig.from_env().base_url,
                                      WindowsBackendCredentialStore().load())
    except Exception:
        observed = {}
    caps = {cap for cap in ProviderCapability if observed.get(cap.value) is True}
    return ProviderRegistry((chat, copilot_api_descriptor(bool(caps), available_capabilities=caps)),
                            executors={ProviderId.CHATGPT_PLAN: executor})
