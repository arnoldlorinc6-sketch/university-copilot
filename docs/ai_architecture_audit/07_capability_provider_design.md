# 07 — Capability and provider design

## Minimal capability model

Use both provider-facing atomic capabilities and feature-facing composite capabilities.

### Provider capabilities

| Capability | Current consumers | Current providers | UI visibility |
|---|---|---|---|
| `structured_text_reasoning` | Plan orchestration; lecture alignment; note extraction | ChatGPT plan for lecture reasoning; OpenAI API for Plan and optional lecture reasoning | Usually indirect; setup diagnostics may name provider. |
| `structured_visual_reasoning` | Selective slide visual fallback | ChatGPT plan or OpenAI API | Indirect; lecture-notes feature status only. |
| `audio_transcription` | Lecture transcription | OpenAI API only | Indirect; lecture-notes feature status should explain missing backend/credits. |

`structured_output` is a requirement/property of reasoning calls, not a separate user feature. Usage reporting, multimodal input, streaming transport and tool calling are provider properties.

### Feature capabilities

| Capability | Composition | Notes |
|---|---|---|
| `plan_assistant` | structured text reasoning + local tool-loop support | Feature requires a provider capable of the Plan tool protocol. Deterministic schedule rendering/evaluation is not gated. |
| `lecture_notes` | audio transcription + structured text reasoning; visual reasoning is optional/degradable if policy permits | PDF annotation is local and should remain available for existing notes. |

**RECOMMENDATION.** UI should ask feature capabilities (`plan_assistant`, `lecture_notes`). The router and diagnostics should reason about atomic provider capabilities. Avoid exposing a large enum for every pipeline stage.

## Conceptual interfaces

```python
class AIProvider(Protocol):
    provider_id: str
    def status(self) -> ProviderStatus: ...
    def supports(self, capability: ProviderCapability) -> bool: ...
    def structured_text(self, request: StructuredRequest) -> AIResult: ...
    def structured_visual(self, request: VisualStructuredRequest) -> AIResult: ...
    def transcribe(self, request: TranscriptionRequest) -> AIResult: ...

class AIRouter(Protocol):
    def feature_status(self, feature: FeatureCapability) -> FeatureStatus: ...
    def route(self, capability, policy: RoutingPolicy) -> AIProvider: ...
```

`AIResult` should contain the typed/validated result plus normalized usage: provider, model, request/job ID, input/output/reasoning tokens where applicable, audio seconds, cache status, latency, and backend charge metadata. Provider exceptions should map to typed unavailable/auth/rate-limit/credit/transient/invalid-output errors.

## Wrapping strategy

- Wrap `ChatGPTPlanProvider.request/request_visual` unchanged first.
- Wrap the future University Copilot backend endpoints behind all three atomic capabilities.
- Adapt `OpenAITranscriber` and `OpenAIStructuredAdapter` behind the backend during migration; do not expose the OpenAI SDK as the long-term distributed provider.
- Adapt Plan's `run_chat` separately because it needs a tool loop. The provider layer may supply a model/tool-turn transport, but `PlanningSession` remains the local authorization and deterministic evaluation boundary.

## Exclusions from provider layer

Never move into a generic provider:

- Neptun/Moodle clients, credentials or sessions;
- planning course rules, tool authorization, approval or Register handoff;
- transcript windowing, alignment chunk construction/reconciliation, evidence validation and note deduplication;
- Materials discovery/download/storage;
- cache fingerprints and artifact ownership policy;
- UI/QThread lifecycle.

These are feature/domain responsibilities and already provide important safety boundaries.
