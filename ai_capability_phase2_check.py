"""Offline contract tests for Phase 2 AI capabilities, providers and routing."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from companion.ai import (
    AIAvailability, AIRouter, APIRole, BillingDomain, FeatureCapability, FeatureStage,
    ProviderAvailability, ProviderCapability, ProviderId, ProviderRegistry, RouteOutcome,
    RouteReason, RoutingContext, RuntimeFailure,
)
from companion.ai.providers import (API_CAPABILITIES, CHATGPT_CAPABILITIES,
    chatgpt_plan_descriptor, copilot_api_descriptor)
from companion.materials_view import MaterialsView


class CapabilityProviderPhase2Check(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def router(self, *, chatgpt=False, api=False, chat_status=None, api_status=None):
        chat = chatgpt_plan_descriptor(chatgpt, availability=chat_status)
        api_provider = copilot_api_descriptor(api, availability=api_status)
        return AIRouter(ProviderRegistry((chat, api_provider)))

    def test_chatgpt_reports_only_current_reasoning_capabilities(self):
        provider = chatgpt_plan_descriptor(True)
        self.assertEqual(provider.supported_capabilities, CHATGPT_CAPABILITIES)
        self.assertTrue(provider.supports(ProviderCapability.STRUCTURED_TEXT_REASONING))
        self.assertTrue(provider.supports(ProviderCapability.STRUCTURED_VISUAL_REASONING))
        self.assertFalse(provider.supports(ProviderCapability.AUDIO_TRANSCRIPTION))
        self.assertEqual(provider.billing_domain, BillingDomain.CHATGPT_PLAN)

    def test_api_reports_current_text_visual_and_transcription_capabilities(self):
        provider = copilot_api_descriptor(True)
        self.assertEqual(provider.supported_capabilities, API_CAPABILITIES)
        self.assertTrue(all(provider.supports(item) for item in ProviderCapability))
        self.assertEqual(provider.billing_domain, BillingDomain.COPILOT_API)

    def test_disconnected_and_absent_provider_statuses_are_unavailable(self):
        chat = chatgpt_plan_descriptor(False)
        api = copilot_api_descriptor(False)
        self.assertEqual(chat.availability, ProviderAvailability.DISCONNECTED)
        self.assertEqual(api.availability, ProviderAvailability.NOT_CONFIGURED)
        self.assertFalse(chat.available)
        self.assertFalse(api.available)

    def test_no_ai_makes_both_features_unavailable(self):
        router = self.router()
        self.assertFalse(router.route_feature(FeatureCapability.PLAN_ASSISTANT).available)
        self.assertFalse(router.route_feature(FeatureCapability.LECTURE_NOTES).available)

    def test_chatgpt_only_plan_is_available_and_preferred(self):
        route = self.router(chatgpt=True).route_feature(FeatureCapability.PLAN_ASSISTANT)
        decision = route.for_stage(FeatureStage.PLAN_REASONING)
        self.assertTrue(route.available)
        self.assertEqual(decision.selected_provider, ProviderId.CHATGPT_PLAN)
        self.assertEqual(decision.reason, RouteReason.CHATGPT_PREFERRED)

    def test_api_only_plan_is_available(self):
        route = self.router(api=True).route_feature(FeatureCapability.PLAN_ASSISTANT)
        self.assertTrue(route.available)
        self.assertEqual(route.decisions[0].selected_provider, ProviderId.COPILOT_API)
        self.assertEqual(route.decisions[0].reason, RouteReason.API_ONLY_AVAILABLE)
        self.assertEqual(route.decisions[0].api_role, APIRole.NONE)

    def test_chatgpt_wins_plan_when_both_are_available(self):
        decision = self.router(chatgpt=True, api=True).route_feature(
            FeatureCapability.PLAN_ASSISTANT).decisions[0]
        self.assertEqual(decision.selected_provider, ProviderId.CHATGPT_PLAN)
        self.assertEqual(decision.billing_domain, BillingDomain.CHATGPT_PLAN)

    def test_materials_non_ai_controls_are_not_hidden_by_no_ai(self):
        view = MaterialsView(ai_availability=AIAvailability.for_testing())
        self.addCleanup(view.close)
        for widget in (view.subjects, view.weeks, view.occurrences, view.search_button,
                       view.retrieve, view.outputs, view.open_button, view.reveal_button):
            self.assertFalse(widget.isHidden())
        self.assertFalse(view.note_ai_required.isHidden())
        self.assertFalse(view.note_run.isEnabled())

    def test_lecture_route_mixes_api_transcription_with_chatgpt_reasoning(self):
        route = self.router(chatgpt=True, api=True).route_feature(FeatureCapability.LECTURE_NOTES)
        self.assertTrue(route.available)
        transcription = route.for_stage(FeatureStage.LECTURE_TRANSCRIPTION)
        text = route.for_stage(FeatureStage.LECTURE_TEXT_REASONING)
        visual = route.for_stage(FeatureStage.LECTURE_VISUAL_REASONING)
        self.assertEqual((transcription.selected_provider, transcription.api_role),
                         (ProviderId.COPILOT_API, APIRole.REQUIRED))
        self.assertEqual(text.selected_provider, ProviderId.CHATGPT_PLAN)
        self.assertEqual(visual.selected_provider, ProviderId.CHATGPT_PLAN)

    def test_api_only_lecture_notes_are_representable(self):
        route = self.router(api=True).route_feature(FeatureCapability.LECTURE_NOTES)
        self.assertTrue(route.available)
        self.assertEqual({item.selected_provider for item in route.decisions},
                         {ProviderId.COPILOT_API})
        self.assertEqual(route.for_stage(FeatureStage.LECTURE_TRANSCRIPTION).api_role,
                         APIRole.REQUIRED)
        self.assertEqual(route.for_stage(FeatureStage.LECTURE_TEXT_REASONING).api_role,
                         APIRole.NONE)

    def test_missing_transcription_blocks_uncached_chatgpt_job(self):
        route = self.router(chatgpt=True).route_feature(FeatureCapability.LECTURE_NOTES)
        self.assertFalse(route.available)
        self.assertEqual(route.for_stage(FeatureStage.LECTURE_TRANSCRIPTION).outcome,
                         RouteOutcome.UNAVAILABLE)

    def test_cached_transcript_removes_transcription_requirement(self):
        route = self.router(chatgpt=True).route_feature(
            FeatureCapability.LECTURE_NOTES, RoutingContext(cached_transcript=True))
        self.assertTrue(route.available)
        self.assertIsNone(route.for_stage(FeatureStage.LECTURE_TRANSCRIPTION))
        self.assertEqual({item.selected_provider for item in route.decisions},
                         {ProviderId.CHATGPT_PLAN})

    def test_runtime_chatgpt_failure_uses_authorized_api_fallback(self):
        route = self.router(chatgpt=True, api=True).route_feature(
            FeatureCapability.PLAN_ASSISTANT,
            RoutingContext(api_fallback_allowed=True, runtime_failures={
                FeatureStage.PLAN_REASONING: RuntimeFailure.USAGE_EXHAUSTED}))
        decision = route.decisions[0]
        self.assertTrue(route.available)
        self.assertEqual(decision.selected_provider, ProviderId.COPILOT_API)
        self.assertEqual(decision.api_role, APIRole.FALLBACK)
        self.assertTrue(decision.requires_paid_api_fallback)

    def test_runtime_chatgpt_failure_never_silently_uses_api(self):
        route = self.router(chatgpt=True, api=True).route_feature(
            FeatureCapability.PLAN_ASSISTANT,
            RoutingContext(runtime_failures={
                FeatureStage.PLAN_REASONING: RuntimeFailure.TEMPORARILY_UNAVAILABLE}))
        decision = route.decisions[0]
        self.assertFalse(route.available)
        self.assertEqual(decision.outcome, RouteOutcome.AUTHORIZATION_REQUIRED)
        self.assertTrue(decision.authorization_required)
        self.assertIsNone(decision.selected_provider)

    def test_audio_is_required_api_use_not_reasoning_fallback(self):
        decision = self.router(chatgpt=True, api=True).route_stage(
            FeatureStage.LECTURE_TRANSCRIPTION, fallback_allowed=False)
        self.assertEqual(decision.selected_provider, ProviderId.COPILOT_API)
        self.assertEqual(decision.reason, RouteReason.API_REQUIRED)
        self.assertEqual(decision.api_role, APIRole.REQUIRED)
        self.assertFalse(decision.requires_paid_api_fallback)

    def test_chatgpt_credit_continuation_stays_in_chatgpt_billing_domain(self):
        # Included allowance versus eligible purchased ChatGPT credits is not a
        # routing distinction visible to University Copilot.
        decision = self.router(chatgpt=True, api=True).route_stage(
            FeatureStage.LECTURE_TEXT_REASONING)
        self.assertEqual(decision.selected_provider, ProviderId.CHATGPT_PLAN)
        self.assertEqual(decision.billing_domain, BillingDomain.CHATGPT_PLAN)
        self.assertNotEqual(decision.billing_domain, BillingDomain.COPILOT_API)

    def test_runtime_failure_categories_remain_distinct(self):
        self.assertEqual(len(set(RuntimeFailure)), 5)
        for failure in RuntimeFailure:
            decision = self.router(chatgpt=True, api=True).route_stage(
                FeatureStage.PLAN_REASONING, runtime_failure=failure)
            self.assertEqual(decision.runtime_failure, failure)
            expected = (RouteOutcome.AUTHORIZATION_REQUIRED if failure in {
                RuntimeFailure.USAGE_EXHAUSTED, RuntimeFailure.TEMPORARILY_UNAVAILABLE}
                else RouteOutcome.UNAVAILABLE)
            self.assertEqual(decision.outcome, expected)

    def test_runtime_provider_status_cannot_silently_select_api(self):
        for status in (ProviderAvailability.USAGE_EXHAUSTED,
                       ProviderAvailability.INELIGIBLE,
                       ProviderAvailability.AUTH_REQUIRED,
                       ProviderAvailability.TEMPORARILY_UNAVAILABLE):
            with self.subTest(status=status):
                decision = self.router(
                    api=True, chat_status=status).route_stage(FeatureStage.PLAN_REASONING)
                expected = (RouteOutcome.UNAVAILABLE if status in {
                    ProviderAvailability.INELIGIBLE, ProviderAvailability.AUTH_REQUIRED}
                    else RouteOutcome.AUTHORIZATION_REQUIRED)
                self.assertEqual(decision.outcome, expected)
                self.assertIsNone(decision.selected_provider)

    def test_routing_contracts_make_no_model_or_auth_calls(self):
        with patch("openai.OpenAI", side_effect=AssertionError("No model client")), \
             patch("openai.AsyncOpenAI", side_effect=AssertionError("No model client")), \
             patch("lecture_note_pipeline.chatgpt_auth.ChatGPTPlanAuth.authenticate",
                   side_effect=AssertionError("No auth")):
            route = self.router(chatgpt=True, api=True).route_feature(
                FeatureCapability.LECTURE_NOTES)
        self.assertTrue(route.available)


if __name__ == "__main__":
    import socket
    with patch("socket.socket.connect", side_effect=AssertionError("No external network")):
        unittest.main()
