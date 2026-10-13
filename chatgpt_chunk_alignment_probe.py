#!/usr/bin/env python3
"""
Tiny real-data feasibility probe for ChatGPT-plan-backed structured alignment.

Run from the University Copilot repository root:

    python chatgpt_alignment_probe.py

Optional:
    python chatgpt_alignment_probe.py --benchmark-dir output/benchmark_chemistry_2026-09-17

What it does:
- Signs in with ChatGPT using the same local OAuth/PKCE flow as the earlier probe.
- Reads the EXISTING cached chemistry benchmark artifacts.
- Extracts slides 8-10 and transcript segments seg_0002-seg_0004.
- Makes exactly ONE plan-backed GPT Sol Responses API call.
- Uses Structured Outputs (`text.format` JSON schema).
- Compares the returned alignment with the known API-backed benchmark mapping:
    seg_0002 -> slide 8
    seg_0003 -> slide 9
    seg_0004 -> slide 10

What it does NOT do:
- No transcription call.
- No API key.
- No lecture pipeline modification.
- No artifact overwrite.
- No token persistence.
- No second inference call.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import secrets
import sys
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import parse_qs, urlencode, urlparse

try:
    import requests
except ImportError:
    raise SystemExit(
        "Missing dependency: requests\n"
        "Install it with:\n  python -m pip install requests"
    )

try:
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from cryptography.hazmat.primitives import hashes
except ImportError:
    raise SystemExit(
        "Missing dependency: cryptography\n"
        "Install it with:\n  python -m pip install cryptography"
    )


AUTH_BASE = "https://auth.openai.com"
AUTHORIZE_URL = f"{AUTH_BASE}/api/accounts/authorize"
TOKEN_URL = f"{AUTH_BASE}/api/accounts/oauth/token"
OIDC_CONFIG_URL = f"{AUTH_BASE}/.well-known/openid-configuration"

RESOURCE = "https://api.openai.com/v1"
MODELS_URL = f"{RESOURCE}/models"
RESPONSES_URL = f"{RESOURCE}/responses"

SCOPES = (
    "openid profile email offline_access "
    "resource.invoke chatgpt.tokens.use.direct"
)

APP_NAME = "University Copilot"
STATE_DIR = Path.home() / ".university_copilot" / "chatgpt_plan_probe"
HOST_ID_FILE = STATE_DIR / "host_id.txt"
CLIENT_ID_FILE = STATE_DIR / "client_id.txt"

PREFERRED_MODELS = ["gpt-6.1-sol", "gpt-5.6-sol"]

TARGET_SLIDES = [7, 8, 9, 10, 11, 12]
TARGET_SEGMENTS = [
    "seg_0001", "seg_0002", "seg_0003", "seg_0004", "seg_0005",
    "seg_0006", "seg_0007", "seg_0008", "seg_0009",
]
EXPECTED_MAPPING = {
    "seg_0001": 7,
    "seg_0002": 8,
    "seg_0003": 9,
    "seg_0004": 10,
    "seg_0005": 10,
    "seg_0006": 10,
    "seg_0007": 11,
    "seg_0008": 12,
    "seg_0009": 12,
}


class CallbackHandler(BaseHTTPRequestHandler):
    result: dict[str, list[str]] | None = None

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/auth/callback":
            self.send_response(404)
            self.end_headers()
            return

        type(self).result = parse_qs(parsed.query, keep_blank_values=True)
        body = (
            b"<html><body><h2>Alignment probe received the callback.</h2>"
            b"<p>You can close this tab and return to the terminal.</p></body></html>"
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args: Any) -> None:
        return


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + ("=" * ((-len(text)) % 4)))


def load_or_create_host_id() -> str:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if HOST_ID_FILE.exists():
        value = HOST_ID_FILE.read_text(encoding="utf-8").strip()
        if value:
            return value
    value = f"urn:uuid:{uuid.uuid4()}"
    HOST_ID_FILE.write_text(value, encoding="utf-8")
    return value


def load_saved_client_id() -> str | None:
    if not CLIENT_ID_FILE.exists():
        return None
    value = CLIENT_ID_FILE.read_text(encoding="utf-8").strip()
    return value or None


def save_client_id(client_id: str) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    CLIENT_ID_FILE.write_text(client_id, encoding="utf-8")


def jwt_parts(token: str) -> tuple[dict[str, Any], dict[str, Any], bytes, bytes]:
    parts = token.split(".")
    if len(parts) != 3:
        raise RuntimeError("ID token is not a three-part JWT.")
    header = json.loads(b64url_decode(parts[0]))
    payload = json.loads(b64url_decode(parts[1]))
    signature = b64url_decode(parts[2])
    signed = f"{parts[0]}.{parts[1]}".encode("ascii")
    return header, payload, signature, signed


def verify_id_token(
    id_token: str,
    expected_client_id: str,
    expected_nonce: str,
) -> dict[str, Any]:
    oidc = requests.get(OIDC_CONFIG_URL, timeout=20)
    oidc.raise_for_status()
    oidc_cfg = oidc.json()

    header, claims, signature, signed = jwt_parts(id_token)

    if header.get("alg") != "RS256":
        raise RuntimeError(f"Unexpected ID-token algorithm: {header.get('alg')!r}")

    kid = header.get("kid")
    if not kid:
        raise RuntimeError("ID token has no 'kid' header.")

    jwks_resp = requests.get(oidc_cfg["jwks_uri"], timeout=20)
    jwks_resp.raise_for_status()
    jwk = next(
        (k for k in jwks_resp.json().get("keys", []) if k.get("kid") == kid),
        None,
    )
    if jwk is None:
        raise RuntimeError("Could not find matching OpenAI JWKS key.")

    n = int.from_bytes(b64url_decode(jwk["n"]), "big")
    e = int.from_bytes(b64url_decode(jwk["e"]), "big")
    public_key = rsa.RSAPublicNumbers(e, n).public_key()

    public_key.verify(
        signature,
        signed,
        padding.PKCS1v15(),
        hashes.SHA256(),
    )

    now = int(time.time())

    if claims.get("iss") != oidc_cfg["issuer"]:
        raise RuntimeError("ID-token issuer mismatch.")

    aud = claims.get("aud")
    audience_ok = (
        aud == expected_client_id
        if isinstance(aud, str)
        else isinstance(aud, list) and expected_client_id in aud
    )
    if not audience_ok:
        raise RuntimeError("ID-token audience mismatch.")

    if claims.get("nonce") != expected_nonce:
        raise RuntimeError("ID-token nonce mismatch.")

    exp = claims.get("exp")
    if not isinstance(exp, int) or exp <= now:
        raise RuntimeError("ID token is expired or has invalid exp.")

    return claims


def start_oauth() -> str:
    host_id = load_or_create_host_id()
    saved_client_id = load_saved_client_id()
    registration_client_id = saved_client_id or "dynamic_agent_client"

    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = b64url(hashlib.sha256(verifier.encode("ascii")).digest())

    server = HTTPServer(("127.0.0.1", 0), CallbackHandler)
    redirect_uri = f"http://127.0.0.1:{server.server_port}/auth/callback"

    params = {
        "client_id": registration_client_id,
        "ext_agent_host_id": host_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": SCOPES,
        "resource": RESOURCE,
        "state": state,
        "nonce": nonce,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
    }
    if not saved_client_id:
        params["agent_name_hint"] = APP_NAME

    auth_url = f"{AUTHORIZE_URL}?{urlencode(params)}"

    print("Opening OpenAI authorization in your browser...")
    print("This probe does not persist OAuth tokens, so browser authorization is expected.")
    if not webbrowser.open(auth_url):
        print("\nOpen this URL manually:\n")
        print(auth_url)
        print()

    server.timeout = 300
    try:
        server.handle_request()
    finally:
        server.server_close()

    result = CallbackHandler.result
    CallbackHandler.result = None

    if not result:
        raise RuntimeError("No OAuth callback received within 5 minutes.")

    if result.get("state", [None])[0] != state:
        raise RuntimeError("OAuth state mismatch.")

    if "error" in result:
        error = result.get("error", ["unknown_error"])[0]
        description = result.get("error_description", [""])[0]
        raise RuntimeError(f"Authorization returned {error!r}: {description}")

    code = result.get("code", [None])[0]
    if not code:
        raise RuntimeError("OAuth callback contained no authorization code.")

    callback_client_id = result.get("client_id", [None])[0]

    if saved_client_id:
        if callback_client_id and callback_client_id != saved_client_id:
            raise RuntimeError("Callback client_id differs from saved registration.")
        issued_client_id = saved_client_id
    else:
        if not callback_client_id:
            raise RuntimeError("First-time registration returned no client_id.")
        issued_client_id = callback_client_id
        save_client_id(issued_client_id)

    token_resp = requests.post(
        TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "client_id": issued_client_id,
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": redirect_uri,
            "resource": RESOURCE,
        },
        timeout=30,
    )
    if not token_resp.ok:
        raise RuntimeError(
            f"Token exchange failed ({token_resp.status_code}): "
            f"{token_resp.text[:500]}"
        )

    token_data = token_resp.json()
    access_token = token_data.get("access_token")
    id_token = token_data.get("id_token")
    if not access_token or not id_token:
        raise RuntimeError("Token response lacked access_token and/or id_token.")

    verify_id_token(id_token, issued_client_id, nonce)

    scopes = set((token_data.get("scope") or "").split())
    if "chatgpt.tokens.use.direct" not in scopes:
        raise RuntimeError("Missing chatgpt.tokens.use.direct scope.")

    print("ChatGPT plan-use authorization verified.")
    return access_token


def get_models(access_token: str) -> list[str]:
    resp = requests.get(
        MODELS_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=30,
    )
    if not resp.ok:
        raise RuntimeError(
            f"GET /v1/models failed ({resp.status_code}): {resp.text[:500]}"
        )

    payload = resp.json()

    # Sign in with ChatGPT currently returns an account-specific catalog under
    # `models`, using `slug` as the inference identifier. Keep a compatibility
    # fallback for ordinary API-style `{data: [{id: ...}]}` responses.
    items = payload.get("models")
    if isinstance(items, list):
        models = [
            item["slug"]
            for item in items
            if isinstance(item, dict)
            and item.get("visibility", "list") == "list"
            and isinstance(item.get("slug"), str)
        ]
        if models:
            return models

    items = payload.get("data")
    if isinstance(items, list):
        models = [
            item["id"]
            for item in items
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        ]
        if models:
            return sorted(models)

    # Diagnostic only: never print tokens, but make catalog-shape failures clear.
    top_level = ", ".join(sorted(str(k) for k in payload.keys()))
    raise RuntimeError(
        "GET /v1/models succeeded, but no model slugs could be parsed. "
        f"Top-level response keys: {top_level or '<none>'}"
    )


def choose_sol_model(models: list[str]) -> str:
    for preferred in PREFERRED_MODELS:
        if preferred in models:
            return preferred
    sol_models = [m for m in models if "sol" in m.lower()]
    if sol_models:
        return sorted(sol_models, reverse=True)[0]
    raise RuntimeError("No Sol model was returned by /v1/models.")


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise RuntimeError(f"Required file not found: {path}")
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid JSON in {path}: {exc}") from exc


def iter_records(data: Any, candidate_keys: Iterable[str]) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for key in candidate_keys:
            value = data.get(key)
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
    raise RuntimeError(
        f"Could not locate record list. Tried keys: {', '.join(candidate_keys)}"
    )


def first_present(record: dict[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key in record and record[key] is not None:
            return record[key]
    return None


def normalize_slide_number(record: dict[str, Any]) -> int | None:
    value = first_present(
        record,
        ("slide_number", "slide", "page_number", "page", "number", "index"),
    )
    if isinstance(value, int):
        # Only "index" is plausibly zero-based. We cannot infer safely, so accept
        # exact values first and rely on the target lookup.
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def normalize_slide_text(record: dict[str, Any]) -> str:
    value = first_present(
        record,
        ("text", "extracted_text", "slide_text", "content", "raw_text"),
    )
    if isinstance(value, str):
        return value.strip()
    return ""


def normalize_segment_id(record: dict[str, Any]) -> str | None:
    value = first_present(record, ("segment_id", "id", "segment"))
    return str(value) if value is not None else None


def normalize_segment_text(record: dict[str, Any]) -> str:
    value = first_present(
        record,
        ("text", "transcript", "content", "transcription"),
    )
    return value.strip() if isinstance(value, str) else ""


def normalize_time(record: dict[str, Any], start: bool) -> float | None:
    keys = (
        ("start_s", "start", "start_time", "start_seconds")
        if start
        else ("end_s", "end", "end_time", "end_seconds")
    )
    value = first_present(record, keys)
    if isinstance(value, (int, float)):
        return float(value)
    return None


def extract_real_sample(
    slides_path: Path,
    transcript_path: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    slides_data = load_json(slides_path)
    transcript_data = load_json(transcript_path)

    slide_records = iter_records(
        slides_data,
        ("slides", "pages", "items", "records", "data"),
    )
    segment_records = iter_records(
        transcript_data,
        ("segments", "items", "records", "data", "transcript"),
    )

    slide_map: dict[int, dict[str, Any]] = {}
    for record in slide_records:
        number = normalize_slide_number(record)
        if number is not None:
            slide_map[number] = record

    segment_map: dict[str, dict[str, Any]] = {}
    for record in segment_records:
        seg_id = normalize_segment_id(record)
        if seg_id:
            segment_map[seg_id] = record

    missing_slides = [n for n in TARGET_SLIDES if n not in slide_map]
    missing_segments = [s for s in TARGET_SEGMENTS if s not in segment_map]

    if missing_slides:
        raise RuntimeError(
            f"Could not find target slides {missing_slides} in {slides_path}. "
            "If this artifact uses zero-based slide indices, use the existing "
            "benchmark's normal exported slides.json rather than editing the file."
        )
    if missing_segments:
        raise RuntimeError(
            f"Could not find target segments {missing_segments} in {transcript_path}."
        )

    slides: list[dict[str, Any]] = []
    for number in TARGET_SLIDES:
        text = normalize_slide_text(slide_map[number])
        if not text:
            raise RuntimeError(f"Slide {number} has no extracted text.")
        slides.append({"slide_number": number, "text": text})

    segments: list[dict[str, Any]] = []
    for seg_id in TARGET_SEGMENTS:
        record = segment_map[seg_id]
        text = normalize_segment_text(record)
        if not text:
            raise RuntimeError(f"Segment {seg_id} has no transcript text.")
        segments.append(
            {
                "segment_id": seg_id,
                "start_s": normalize_time(record, True),
                "end_s": normalize_time(record, False),
                "text": text,
            }
        )

    return slides, segments


def make_prompt(
    slides: list[dict[str, Any]],
    segments: list[dict[str, Any]],
) -> str:
    return (
        "Align each transcript segment to the single best matching slide in this bounded lecture chunk.\n"
        "Use only the supplied slide text and transcript. Slide order is a strong prior. Do not add outside "
        "chemistry knowledge. Preserve segment IDs exactly. Return one assignment "
        "for each transcript segment. If the evidence is insufficient, use "
        "ambiguous or unassigned rather than forcing a match.\n\n"
        "SLIDES:\n"
        + json.dumps(slides, ensure_ascii=False, indent=2)
        + "\n\nTRANSCRIPT SEGMENTS:\n"
        + json.dumps(segments, ensure_ascii=False, indent=2)
    )


ALIGNMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "assignments": {
            "type": "array",
            "minItems": len(TARGET_SEGMENTS),
            "maxItems": len(TARGET_SEGMENTS),
            "items": {
                "type": "object",
                "properties": {
                    "segment_id": {
                        "type": "string",
                        "enum": TARGET_SEGMENTS,
                    },
                    "slide_number": {
                        "anyOf": [
                            {"type": "integer", "enum": TARGET_SLIDES},
                            {"type": "null"},
                        ]
                    },
                    "status": {
                        "type": "string",
                        "enum": [
                            "aligned",
                            "probable",
                            "ambiguous",
                            "unassigned",
                        ],
                    },
                    "rationale": {"type": "string"},
                },
                "required": [
                    "segment_id",
                    "slide_number",
                    "status",
                    "rationale",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["assignments"],
    "additionalProperties": False,
}


def run_alignment_probe(
    access_token: str,
    model: str,
    prompt: str,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    payload = {
        "model": model,
        "instructions": (
            "You are performing a narrow slide-to-transcript alignment task. "
            "Follow the supplied schema exactly."
        ),
        "input": [{"role": "user", "content": prompt}],
        "reasoning": {"effort": "medium"},
        "text": {
            "format": {
                "type": "json_schema",
                "name": "alignment_probe",
                "strict": True,
                "schema": ALIGNMENT_SCHEMA,
            }
        },
        "store": False,
        "stream": True,
    }

    output_parts: list[str] = []
    completed_response: dict[str, Any] | None = None

    with requests.post(
        RESPONSES_URL,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        json=payload,
        stream=True,
        timeout=(30, 900),
    ) as resp:
        if not resp.ok:
            raise RuntimeError(
                f"POST /v1/responses failed ({resp.status_code}): "
                f"{resp.text[:1200]}"
            )

        for raw_line in resp.iter_lines():
            if not raw_line:
                continue

            if isinstance(raw_line, bytes):
                line = raw_line.decode("utf-8", errors="replace").strip()
            else:
                line = str(raw_line).strip()

            if not line.startswith("data:"):
                continue

            data_text = line[5:].strip()
            if data_text == "[DONE]":
                continue

            try:
                event = json.loads(data_text)
            except json.JSONDecodeError:
                continue

            event_type = event.get("type")

            if event_type == "response.output_text.delta":
                delta = event.get("delta")
                if isinstance(delta, str):
                    output_parts.append(delta)

            elif event_type == "response.failed":
                err = (event.get("response") or {}).get("error") or {}
                raise RuntimeError(
                    "Plan-backed inference failed: "
                    f"{err.get('code', 'unknown_error')}: {err.get('message', '')}"
                )

            elif event_type == "response.incomplete":
                raise RuntimeError("Plan-backed response was incomplete.")

            elif event_type == "response.completed":
                response_obj = event.get("response")
                if isinstance(response_obj, dict):
                    completed_response = response_obj

    if completed_response is None:
        raise RuntimeError("Stream ended without response.completed.")

    raw_output = "".join(output_parts).strip()
    try:
        parsed = json.loads(raw_output)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Structured-output stream was not valid JSON: {raw_output[:800]}"
        ) from exc

    return parsed, completed_response.get("usage")


def evaluate(result: dict[str, Any]) -> tuple[bool, list[str]]:
    assignments = result.get("assignments")
    if not isinstance(assignments, list):
        return False, ["No assignments array returned."]

    seen: dict[str, dict[str, Any]] = {}
    messages: list[str] = []

    for item in assignments:
        if not isinstance(item, dict):
            continue
        seg_id = item.get("segment_id")
        if isinstance(seg_id, str):
            seen[seg_id] = item

    all_match = True

    for seg_id in TARGET_SEGMENTS:
        item = seen.get(seg_id)
        expected = EXPECTED_MAPPING[seg_id]

        if item is None:
            all_match = False
            messages.append(f"{seg_id}: MISSING (expected slide {expected})")
            continue

        actual = item.get("slide_number")
        status = item.get("status")
        rationale = item.get("rationale", "")

        if seg_id == "seg_0001":
            match = actual == 7 and status in {"aligned", "probable", "ambiguous"}
        else:
            match = actual == expected and status in {"aligned", "probable"}
        if not match:
            all_match = False

        verdict = "MATCH" if match else "DIFFERS"
        messages.append(
            f"{seg_id}: slide {actual}, {status} — {verdict} "
            f"(API baseline: slide {expected})\n"
            f"  rationale: {rationale}"
        )

    return all_match, messages


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--benchmark-dir",
        type=Path,
        default=Path("output") / "benchmark_chemistry_2026-09-17",
        help="Path to the existing chemistry benchmark output directory.",
    )
    args = parser.parse_args()

    benchmark_dir = args.benchmark_dir.resolve()
    slides_path = benchmark_dir / "slides.json"
    transcript_path = benchmark_dir / "transcript.json"

    print("=== ChatGPT Plan Chunked Alignment Probe (slides 7-12) ===")
    print("No transcription will be run.")
    print("No OPENAI_API_KEY will be used.")
    print("Exactly one inference request will be made.\n")

    slides, segments = extract_real_sample(slides_path, transcript_path)

    print(f"Loaded real benchmark sample from: {benchmark_dir}")
    print("Slides:", ", ".join(str(s["slide_number"]) for s in slides))
    print("Segments:", ", ".join(s["segment_id"] for s in segments))

    access_token = start_oauth()

    print("\nQuerying plan-available models...")
    model = choose_sol_model(get_models(access_token))
    print(f"Using: {model}")

    prompt = make_prompt(slides, segments)

    print("\nMaking ONE bounded plan-backed structured alignment request...")
    started = time.perf_counter()
    result, usage = run_alignment_probe(access_token, model, prompt)
    elapsed = time.perf_counter() - started
    print(f"Alignment latency: {elapsed:.1f} s ({elapsed/60:.1f} min)")

    print("\nReturned alignment:")
    all_match, messages = evaluate(result)
    for message in messages:
        print(message)

    if usage:
        print("\nUsage reported by Responses API:")
        print(json.dumps(usage, indent=2))

    print("\n=== RESULT ===")
    if all_match:
        print(
            "SUCCESS: plan-backed Sol structured output worked and matched the "
            "known API-backed mapping for all three real transcript segments."
        )
        return 0

    print(
        "PARTIAL SUCCESS: plan-backed structured inference worked, but one or more "
        "alignment decisions differed from the known API-backed benchmark."
    )
    print(
        "This still proves transport + Structured Outputs compatibility; inspect "
        "the differences before deciding whether to integrate it."
    )
    return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nCancelled.")
        raise SystemExit(130)
    except Exception as exc:
        print(f"\nFAILED: {exc}")
        print(
            "\nNo secret token was printed. Copy the non-secret error text back "
            "into ChatGPT."
        )
        raise SystemExit(1)
