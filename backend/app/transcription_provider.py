from __future__ import annotations

from dataclasses import dataclass


from .ai_jobs import ProviderRejected, ProviderOutcomeUnknown


@dataclass(frozen=True)
class ProviderTranscript:
    text: str
    request_id: str | None
    usage: dict


class OpenAITranscriptionProvider:
    def __init__(self, *, api_key: str, timeout: float):
        from openai import OpenAI
        self.client = OpenAI(api_key=api_key, timeout=timeout, max_retries=0)

    def transcribe(self, path, *, model: str, language: str | None, prompt: str | None):
        try:
            with open(path, "rb") as stream:
                response = self.client.audio.transcriptions.create(
                    file=stream, model=model, language=language or None,
                    prompt=prompt or None, response_format="json")
        except Exception as error:
            status = getattr(error, "status_code", None)
            if status is not None and 400 <= int(status) < 500 and int(status) != 408:
                raise ProviderRejected("The transcription provider rejected the request.") from None
            raise ProviderOutcomeUnknown("The transcription provider outcome could not be confirmed.") from None
        usage = getattr(response, "usage", None)
        if hasattr(usage, "model_dump"):
            usage = usage.model_dump(exclude_none=True)
        elif not isinstance(usage, dict):
            usage = {}
        return ProviderTranscript(
            text=str(getattr(response, "text", "")),
            request_id=getattr(response, "_request_id", None) or getattr(response, "id", None),
            usage={str(k): v for k, v in usage.items()
                   if isinstance(v, (str, int, float, bool))},
        )
