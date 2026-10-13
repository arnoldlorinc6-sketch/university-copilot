import base64
import json
from pathlib import Path
import time

from pydantic import ValidationError

from .errors import APIRateLimitError, AlignmentError, NoteExtractionError, StructuredOutputError, TranscriptionError


def _rate_limited(error):
    try:
        from openai import RateLimitError
        return isinstance(error, RateLimitError)
    except Exception:
        return False


def _usage(value) -> dict:
    usage = getattr(value, "usage", None)
    if usage is None:
        return {}
    if hasattr(usage, "model_dump"):
        usage = usage.model_dump()
    if not isinstance(usage, dict):
        return {}
    result = {key: int(usage.get(key, 0) or 0) for key in ("input_tokens", "output_tokens", "total_tokens")}
    details = usage.get("output_tokens_details") or {}
    result["reasoning_tokens"] = int(details.get("reasoning_tokens", 0) or 0)
    return result


class OpenAITranscriber:
    def __init__(self, client=None):
        if client is None:
            from openai import OpenAI
            client = OpenAI(max_retries=2)
        self.client = client

    def transcribe(self, audio_path, model, language, prompt):
        try:
            with open(audio_path, "rb") as stream:
                response = self.client.audio.transcriptions.create(file=stream, model=model,
                    language=language, prompt=prompt, response_format="json")
            text = getattr(response, "text", None)
            if not isinstance(text, str):
                raise ValueError()
            return text, _usage(response)
        except Exception as error:
            if _rate_limited(error):
                raise APIRateLimitError("OpenAI rate limit reached. Wait and resume this stage later.") from None
            raise TranscriptionError("OpenAI transcription failed. Check access and retry this stage.") from None


class OpenAIStructuredAdapter:
    provider_name = "openai_api"

    def __init__(self, client=None):
        if client is None:
            from openai import OpenAI
            client = OpenAI(max_retries=2)
        self.client = client

    def request(self, *, model, effort, instructions, payload, schema_name, schema, result_model, error_type):
        try:
            started = time.perf_counter()
            response = self.client.responses.create(model=model, reasoning={"effort": effort},
                instructions=instructions, input=json.dumps(payload, ensure_ascii=False), store=False,
                text={"format": {"type": "json_schema", "name": schema_name,
                                  "strict": True, "schema": schema}})
            raw = response.output_text
            value = result_model.model_validate_json(raw)
            usage = _usage(response)
            usage.update({"provider": self.provider_name, "model": model,
                          "latency_s": time.perf_counter() - started, "multimodal": False})
            return value, usage
        except (ValidationError, json.JSONDecodeError, ValueError, TypeError):
            raise StructuredOutputError("The model returned malformed structured output; this stage was not saved.") from None
        except StructuredOutputError:
            raise
        except Exception as error:
            if _rate_limited(error):
                raise APIRateLimitError("OpenAI rate limit reached. Wait and resume this stage later.") from None
            raise error_type("OpenAI processing failed. Completed earlier stages were preserved.") from None

    def request_visual(self, *, model, effort, instructions, payload, image_path, schema_name,
                       schema, result_model, error_type):
        try:
            started = time.perf_counter()
            encoded = base64.b64encode(Path(image_path).read_bytes()).decode("ascii")
            content = [
                {"type": "input_text", "text": json.dumps(payload, ensure_ascii=False)},
                {"type": "input_image", "image_url": f"data:image/png;base64,{encoded}", "detail": "high"},
            ]
            response = self.client.responses.create(model=model, reasoning={"effort": effort},
                instructions=instructions, input=[{"role": "user", "content": content}], store=False,
                text={"format": {"type": "json_schema", "name": schema_name,
                                  "strict": True, "schema": schema}})
            value = result_model.model_validate_json(response.output_text)
            usage = _usage(response)
            usage.update({"provider": self.provider_name, "model": model,
                          "latency_s": time.perf_counter() - started, "multimodal": True})
            return value, usage
        except (ValidationError, json.JSONDecodeError, ValueError, TypeError, OSError):
            raise StructuredOutputError("The model returned malformed structured output; this stage was not saved.") from None
        except StructuredOutputError:
            raise
        except Exception as error:
            if _rate_limited(error):
                raise APIRateLimitError("OpenAI rate limit reached. Wait and resume this stage later.") from None
            raise error_type("OpenAI visual processing failed. The text-first alignment was preserved.") from None
