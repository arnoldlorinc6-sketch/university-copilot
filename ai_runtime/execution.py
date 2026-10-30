"""Authoritative execution boundary. No feature chooses a paid provider itself."""
import logging
from ai_contracts.execution import FailureKind, PAID_FALLBACK_FAILURES
from companion.ai.capabilities import FeatureStage, ProviderCapability
from companion.ai.providers import (ProviderId, ProviderRegistry,
                        copilot_api_descriptor, chatgpt_plan_descriptor)
from companion.ai.routing import AIRouter, RuntimeFailure
from companion.ai.settings import AISettingsStore
from lecture_note_pipeline.errors import ReasoningProviderError

logger = logging.getLogger(__name__)
ELIGIBLE_FALLBACK = PAID_FALLBACK_FAILURES


class AIExecutionError(ReasoningProviderError):
    """Stable product message; never wrap raw upstream errors."""


def nonfallback_message(kind):
    explanation = {
        FailureKind.AUTHENTICATION_REQUIRED: 'ChatGPT authorization needs renewal. Reconnect ChatGPT in AI settings.',
        FailureKind.ACCOUNT_INELIGIBLE: 'This ChatGPT account cannot serve this request. Check account access.',
        FailureKind.UNSUPPORTED_EXECUTION: 'The configured ChatGPT model or request is unsupported. Check the AI model configuration.',
        FailureKind.MALFORMED_OUTPUT: 'ChatGPT returned an invalid response. Retry the request or report the response error.',
        FailureKind.UNKNOWN: 'ChatGPT execution failed for an unclassified reason.',
    }.get(kind, 'ChatGPT could not complete this request.')
    return explanation + ' No paid fallback was made. Failure category: ' + kind.value + '.'


def fallback_eligible(error):
    from lecture_note_pipeline.providers import classify_failure
    return classify_failure(error) in ELIGIBLE_FALLBACK


class ExecutionSession:
    def __init__(self, *, registry=None, settings=None, client=None, chatgpt=None,
                 backend_reasoning=None, backend_transcriber=None):
        self._stored_consent = settings is None and registry is None
        self.settings = settings or AISettingsStore().load()
        self._injected = registry is not None
        if registry is None:
            from companion.ai.availability import AIAvailability
            registry = AIAvailability.detect().registry
        self.registry = registry
        self._client = client
        self._chatgpt = chatgpt
        self._reasoning = backend_reasoning
        self._transcriber = backend_transcriber
        self._refreshed = False
        self.diagnostics = []
        self._runtime_failures = {}
        self.on_route = None

    @property
    def backend(self):
        if self._client is None:
            from companion.backend_storage import WindowsBackendCredentialStore
            from companion.backend_client import BackendClient
            token = WindowsBackendCredentialStore().load()
            if not token:
                raise AIExecutionError('Connect Copilot API in AI settings to continue.')
            self._client = BackendClient(token=token)
        return self._client

    @property
    def chatgpt(self):
        if self._chatgpt is None:
            from lecture_note_pipeline.providers import ChatGPTPlanProvider
            self._chatgpt = ChatGPTPlanProvider(max_retries=0)
        return self._chatgpt

    def _registry(self):
        if self.settings.mode != 'api_only':
            return self.registry
        return ProviderRegistry((chatgpt_plan_descriptor(False),
            self.registry.get(ProviderId.COPILOT_API) or copilot_api_descriptor(False)))

    def _refresh_backend(self):
        if self._injected or self._refreshed:
            return
        self._refreshed = True
        try:
            observed = self.backend.refresh_capabilities()
        except Exception:
            return
        caps = {cap for cap in ProviderCapability if observed.get(cap.value) is True}
        self.registry = ProviderRegistry((self.registry.get(ProviderId.CHATGPT_PLAN),
            copilot_api_descriptor(bool(caps), available_capabilities=caps)))

    def select(self, stage, *, failure=None, cached=False, plan=False):
        if cached:
            self._record(stage, None, cached=True)
            return None
        if self._stored_consent:
            from dataclasses import replace
            self.settings = replace(self.settings, paid_fallback=AISettingsStore().load().paid_fallback)
        if failure is None and stage in self._runtime_failures and self.settings.mode != 'api_only':
            from lecture_note_pipeline.providers import ChatGPTExecutionError
            failure = ChatGPTExecutionError(self._runtime_failures[stage], 'Observed ChatGPT runtime limit')
        if failure is not None and not fallback_eligible(failure):
            from lecture_note_pipeline.providers import classify_failure
            kind = classify_failure(failure)
            denied = AIRouter(self._registry()).route_stage(stage, fallback_allowed=self.settings.paid_fallback,
                runtime_failure=RuntimeFailure(kind.routing_failure), failure_kind=kind, require_agent_session=plan)
            self._record(stage, denied, failure=kind)
            raise AIExecutionError(nonfallback_message(kind)) from None
        runtime = None
        kind = None
        if failure is not None:
            from lecture_note_pipeline.providers import classify_failure
            kind = classify_failure(failure)
            runtime = RuntimeFailure(kind.routing_failure)
        def decision(credits=None):
            return AIRouter(self._registry()).route_stage(stage,
                fallback_allowed=self.settings.paid_fallback, runtime_failure=runtime,
                require_agent_session=plan, api_credit_available=credits, failure_kind=kind,
                hybrid_mode=self.settings.mode == 'hybrid')
        route = decision()
        if not route.available and route.runtime_failure in {RuntimeFailure.AUTHENTICATION_REQUIRED, RuntimeFailure.ACCOUNT_INELIGIBLE}:
            self._record(stage, route, failure=route.runtime_failure)
            raise AIExecutionError('AI connection required. Reconnect ChatGPT in AI settings, or explicitly select Copilot API only.')
        if not route.available or route.selected_provider is ProviderId.COPILOT_API:
            self._refresh_backend()
            route = decision()
        self._record(stage, route, failure=kind or runtime)
        if not route.available:
            if plan:
                raise AIExecutionError('AI planning requires a connected ChatGPT account. '
                    'Copilot API planning is not supported yet; lecture AI remains available through Copilot API.')
            if route.authorization_required:
                raise AIExecutionError('ChatGPT cannot complete this request right now. '
                    'You can enable paid Copilot API fallback in AI settings.')
            raise AIExecutionError('AI connection required. Connect or refresh AI settings. '
                                   'Copilot API may be temporarily unavailable.')
        if route.selected_provider is ProviderId.COPILOT_API:
            try:
                balance = self.backend.credit_balance()
            except Exception:
                raise AIExecutionError('Copilot API is temporarily unavailable. Refresh its connection in AI settings.') from None
            if not isinstance(balance, dict) or type(balance.get('available')) not in {int, float}:
                raise AIExecutionError('Copilot API returned an invalid credit balance. Refresh AI settings.')
            if balance['available'] <= 0:
                self._record(stage, decision(balance['available']), failure=kind)
                raise AIExecutionError('Not enough Copilot Credits to complete this task.')
        return route

    def _record(self, stage, decision, *, cached=False, failure=None):
        value = {'task': stage.value, 'provider': decision.selected_provider.value if decision and decision.selected_provider else None,
                 'reason': decision.reason.value if decision else 'cached',
                 'billing_domain': decision.billing_domain.value if decision and decision.billing_domain else None,
                 'fallback': bool(decision and decision.requires_paid_api_fallback),
                 'failure': failure.value if failure else None, 'cached': cached}
        self.diagnostics.append(value)
        logger.info('AI route %s', value)
        if self.on_route is not None:
            self.on_route(dict(value))

    def reasoning(self, stage, method, kwargs):
        route = self.select(stage)
        if route.selected_provider is ProviderId.CHATGPT_PLAN:
            try:
                self.chatgpt.auth.access_token(interactive=False)
                return getattr(self.chatgpt, method)(**kwargs)
            except Exception as error:
                if fallback_eligible(error):
                    from lecture_note_pipeline.providers import classify_failure
                    self._runtime_failures[stage] = classify_failure(error)
                route = self.select(stage, failure=error)
        if self._reasoning is None:
            from companion.backend_reasoning import BackendReasoningProvider
            self._reasoning = BackendReasoningProvider(self.backend)
        result, usage = getattr(self._reasoning, method)(**kwargs)
        return result, dict(usage, fallback_used=route.requires_paid_api_fallback)

    def transcribe(self, *args):
        self.select(FeatureStage.LECTURE_TRANSCRIPTION)
        if self._transcriber is None:
            from companion.backend_transcription import BackendTranscriber
            self._transcriber = BackendTranscriber(self.backend)
        return self._transcriber.transcribe(*args)

    def plan_model(self, model):
        self.select(FeatureStage.PLAN_REASONING, plan=True)
        if self._chatgpt is None:
            from lecture_note_pipeline.providers import ChatGPTPlanProvider
            self._chatgpt = ChatGPTPlanProvider(max_retries=0, read_timeout=45)
        return RoutedPlanModel(self, model)

    def close(self):
        if self._client is not None:
            self._client.close()


class RoutedReasoning:
    # Preserve existing ChatGPT workflow cache fingerprints across fallback.
    provider_name = 'chatgpt_plan'
    def __init__(self, session=None):
        self.session = session or ExecutionSession()
    def request(self, **kwargs):
        return self.session.reasoning(FeatureStage.LECTURE_TEXT_REASONING, 'request', kwargs)
    def request_visual(self, **kwargs):
        return self.session.reasoning(FeatureStage.LECTURE_VISUAL_REASONING, 'request_visual', kwargs)

    def stage_cached(self, name):
        stage = {'transcribing_recording': FeatureStage.LECTURE_TRANSCRIPTION,
                 'aligning_lecture': FeatureStage.LECTURE_TEXT_REASONING,
                 'extracting_notes': FeatureStage.LECTURE_TEXT_REASONING}.get(name)
        if stage is not None:
            self.session.select(stage, cached=True)


class RoutedTranscriber:
    def __init__(self, session=None):
        self.session = session or ExecutionSession()
    def transcribe(self, *args):
        return self.session.transcribe(*args)


def RoutedPlanModel(session, model):
    # SDK Model wrapper routes each reasoning turn, never replays the Runner or
    # its tools. Backend has no tool-session capability, so it fails closed.
    from agents.models.interface import Model
    class PlanModel(Model):
        async def get_response(self, *args, **kwargs):
            session.select(FeatureStage.PLAN_REASONING, plan=True)
            try:
                session.chatgpt.auth.access_token(interactive=False)
                return await session.chatgpt.agent_model(model).get_response(*args, **kwargs)
            except Exception as error:
                session.select(FeatureStage.PLAN_REASONING, failure=error, plan=True)
                raise AIExecutionError('Copilot API planning is not supported yet.') from None
        async def stream_response(self, *args, **kwargs):
            raise AIExecutionError('Streaming Plan execution is unavailable.')
            yield
    return PlanModel()
