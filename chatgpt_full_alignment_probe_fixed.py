#!/usr/bin/env python3
"""
Full chemistry alignment feasibility probe using ChatGPT-plan-backed GPT-5.6 Sol.

Purpose:
- Reuse the existing cached chemistry benchmark artifacts.
- Run the COMPLETE text alignment stage on the full lecture with ChatGPT-plan OAuth.
- Run ONLY the existing selective visual fallback cases needed after text alignment.
- Do NOT transcribe.
- Do NOT generate notes.
- Do NOT overwrite the known-good benchmark artifacts.
- Save probe outputs separately for comparison.

Run from University Copilot repo root:
    python chatgpt_full_alignment_probe.py

Optional:
    python chatgpt_full_alignment_probe.py ^
      --benchmark-dir output/benchmark_chemistry_2026-09-17

Dependencies:
    requests
    cryptography
    pymupdf (fitz)

This is a standalone feasibility/usage probe, not production integration.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import secrets
import time
import uuid
import webbrowser
from dataclasses import dataclass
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
    import pymupdf
except ImportError:
    raise SystemExit(
        "Missing dependency: pymupdf\n"
        "Install it with:\n  python -m pip install pymupdf"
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
            b"<html><body><h2>Full alignment probe received the callback.</h2>"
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
) -> None:
    oidc = requests.get(OIDC_CONFIG_URL, timeout=20)
    oidc.raise_for_status()
    oidc_cfg = oidc.json()

    header, claims, signature, signed = jwt_parts(id_token)

    if header.get("alg") != "RS256":
        raise RuntimeError(f"Unexpected ID-token algorithm: {header.get('alg')!r}")

    kid = header.get("kid")
    if not kid:
        raise RuntimeError("ID token has no kid header.")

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
        raise RuntimeError("ID token is expired or invalid.")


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

    raise RuntimeError("GET /v1/models returned no parseable model identifiers.")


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
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def normalize_slide_text(record: dict[str, Any]) -> str:
    value = first_present(
        record,
        ("text", "extracted_text", "slide_text", "content", "raw_text"),
    )
    return value.strip() if isinstance(value, str) else ""


def normalize_segment_id(record: dict[str, Any]) -> str | None:
    value = first_present(record, ("segment_id", "id", "segment"))
    return str(value) if value is not None else None


def normalize_segment_text(record: dict[str, Any]) -> str:
    value = first_present(record, ("text", "transcript", "content", "transcription"))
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


@dataclass
class Slide:
    slide_number: int
    text: str


@dataclass
class Segment:
    segment_id: str
    start_s: float | None
    end_s: float | None
    text: str


def load_full_sample(
    slides_path: Path,
    transcript_path: Path,
) -> tuple[list[Slide], list[Segment]]:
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

    slides: list[Slide] = []
    for record in slide_records:
        number = normalize_slide_number(record)
        if number is None:
            continue
        slides.append(Slide(number, normalize_slide_text(record)))

    slides.sort(key=lambda s: s.slide_number)

    segments: list[Segment] = []
    for record in segment_records:
        seg_id = normalize_segment_id(record)
        if not seg_id:
            continue
        segments.append(
            Segment(
                seg_id,
                normalize_time(record, True),
                normalize_time(record, False),
                normalize_segment_text(record),
            )
        )

    if not slides:
        raise RuntimeError("No slides loaded.")
    if not segments:
        raise RuntimeError("No transcript segments loaded.")

    return slides, segments


ALIGNMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "records": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "slide_number": {
                        "anyOf": [
                            {"type": "integer"},
                            {"type": "null"},
                        ]
                    },
                    "segment_ids": {
                        "type": "array",
                        "items": {"type": "string"},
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
                    "slide_number",
                    "segment_ids",
                    "status",
                    "rationale",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["records"],
    "additionalProperties": False,
}


def make_full_alignment_prompt(
    slides: list[Slide],
    segments: list[Segment],
) -> str:
    slides_payload = [
        {"slide_number": s.slide_number, "text": s.text} for s in slides
    ]
    seg_payload = [
        {
            "segment_id": s.segment_id,
            "start_s": s.start_s,
            "end_s": s.end_s,
            "text": s.text,
        }
        for s in segments
    ]

    return (
        "Align the full lecture transcript to the supplied slide deck.\n"
        "Use only supplied slide text and transcript. Do not use outside chemistry knowledge.\n"
        "Slide order is a strong prior, but allow skipped slides, long stays, recap/back-reference, "
        "and a recording that begins part-way through the deck.\n"
        "Every transcript segment ID must appear exactly once across the returned records.\n"
        "Group consecutive transcript segments when they belong to the same slide.\n"
        "If content cannot be assigned confidently, return an unassigned record with slide_number null.\n"
        "Use probable/ambiguous conservatively rather than forcing a match.\n\n"
        "SLIDES:\n"
        + json.dumps(slides_payload, ensure_ascii=False, indent=2)
        + "\n\nTRANSCRIPT:\n"
        + json.dumps(seg_payload, ensure_ascii=False, indent=2)
    )


def sse_post_json(
    access_token: str,
    payload: dict[str, Any],
    timeout_read: int = 300,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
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
        timeout=(30, timeout_read),
    ) as resp:
        if not resp.ok:
            raise RuntimeError(
                f"POST /v1/responses failed ({resp.status_code}): "
                f"{resp.text[:1200]}"
            )

        for raw_line in resp.iter_lines():
            if not raw_line:
                continue
            line = (
                raw_line.decode("utf-8", errors="replace").strip()
                if isinstance(raw_line, bytes)
                else str(raw_line).strip()
            )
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
            f"Structured-output stream was not valid JSON: {raw_output[:1000]}"
        ) from exc

    return parsed, completed_response.get("usage")


def run_full_text_alignment(
    access_token: str,
    model: str,
    slides: list[Slide],
    segments: list[Segment],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    prompt = make_full_alignment_prompt(slides, segments)

    payload = {
        "model": model,
        "instructions": (
            "You are performing evidence-preserving slide-to-transcript alignment. "
            "Follow the JSON schema exactly."
        ),
        "input": [{"role": "user", "content": prompt}],
        "reasoning": {"effort": "medium"},
        "text": {
            "format": {
                "type": "json_schema",
                "name": "full_alignment_probe",
                "strict": True,
                "schema": ALIGNMENT_SCHEMA,
            }
        },
        "store": False,
        "stream": True,
    }
    return sse_post_json(access_token, payload, timeout_read=420)


def validate_coverage(
    result: dict[str, Any],
    segments: list[Segment],
) -> None:
    records = result.get("records")
    if not isinstance(records, list):
        raise RuntimeError("Alignment result contains no records array.")

    returned: list[str] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        ids = record.get("segment_ids")
        if isinstance(ids, list):
            returned.extend(str(x) for x in ids)

    expected = [s.segment_id for s in segments]

    if sorted(returned) != sorted(expected):
        missing = sorted(set(expected) - set(returned))
        extra = sorted(set(returned) - set(expected))
        duplicates = sorted({x for x in returned if returned.count(x) > 1})
        raise RuntimeError(
            f"Segment coverage invalid. missing={missing}, extra={extra}, duplicates={duplicates}"
        )


def records_by_segment(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for record in result.get("records", []):
        if not isinstance(record, dict):
            continue
        for seg_id in record.get("segment_ids", []):
            out[str(seg_id)] = record
    return out


def detect_same_slide_gaps(
    result: dict[str, Any],
    ordered_segments: list[Segment],
    max_gap_segments: int = 4,
) -> list[dict[str, Any]]:
    seg_map = records_by_segment(result)
    ordered_ids = [s.segment_id for s in ordered_segments]
    candidates: list[dict[str, Any]] = []

    i = 0
    while i < len(ordered_ids):
        current = seg_map.get(ordered_ids[i], {})
        if current.get("status") != "unassigned":
            i += 1
            continue

        start = i
        while i < len(ordered_ids) and seg_map.get(ordered_ids[i], {}).get("status") == "unassigned":
            i += 1
        end = i - 1

        gap_ids = ordered_ids[start : end + 1]
        if len(gap_ids) > max_gap_segments:
            continue

        if start == 0 or i >= len(ordered_ids):
            continue

        prev_rec = seg_map.get(ordered_ids[start - 1], {})
        next_rec = seg_map.get(ordered_ids[i], {})

        prev_slide = prev_rec.get("slide_number")
        next_slide = next_rec.get("slide_number")
        prev_status = prev_rec.get("status")
        next_status = next_rec.get("status")

        if (
            prev_slide is not None
            and prev_slide == next_slide
            and prev_status in {"aligned", "probable"}
            and next_status in {"aligned", "probable"}
        ):
            candidates.append(
                {
                    "trigger": "same_slide_gap",
                    "slide_number": int(prev_slide),
                    "segment_ids": gap_ids,
                    "prev_segment_id": ordered_ids[start - 1],
                    "next_segment_id": ordered_ids[i],
                }
            )

    return candidates


def render_slide_png(pdf_path: Path, slide_number: int, out_path: Path) -> None:
    doc = pymupdf.open(pdf_path)
    try:
        page_index = slide_number - 1
        if page_index < 0 or page_index >= doc.page_count:
            raise RuntimeError(
                f"Slide {slide_number} outside PDF page range 1-{doc.page_count}."
            )
        page = doc[page_index]
        pix = page.get_pixmap(matrix=fitz.Matrix(2.0, 2.0), alpha=False)
        pix.save(out_path)
    finally:
        doc.close()


VISUAL_SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {
            "type": "string",
            "enum": ["belongs", "does_not_belong", "ambiguous"],
        },
        "reason": {"type": "string"},
        "visual_evidence": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
    "required": ["decision", "reason", "visual_evidence"],
    "additionalProperties": False,
}


def run_visual_fallback(
    access_token: str,
    model: str,
    slide_number: int,
    slide_text: str,
    segment_rows: list[Segment],
    png_path: Path,
    prev_context: dict[str, Any],
    next_context: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    image_b64 = base64.b64encode(png_path.read_bytes()).decode("ascii")
    prompt_text = (
        f"Candidate slide: {slide_number}\n\n"
        f"Extracted slide text:\n{slide_text}\n\n"
        f"Unresolved transcript:\n"
        f"{json.dumps([s.__dict__ for s in segment_rows], ensure_ascii=False, indent=2)}\n\n"
        f"Previous alignment context:\n{json.dumps(prev_context, ensure_ascii=False)}\n"
        f"Next alignment context:\n{json.dumps(next_context, ensure_ascii=False)}\n\n"
        "Question: does this unresolved transcript belong to this slide?\n"
        "Use only the supplied image/text/transcript. Neighbor context is supporting context, not proof."
    )

    payload = {
        "model": model,
        "instructions": (
            "Perform a narrow multimodal alignment decision. "
            "Return only the requested structured result."
        ),
        "input": [
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": prompt_text},
                    {
                        "type": "input_image",
                        "image_url": f"data:image/png;base64,{image_b64}",
                    },
                ],
            }
        ],
        "reasoning": {"effort": "medium"},
        "text": {
            "format": {
                "type": "json_schema",
                "name": "visual_alignment_probe",
                "strict": True,
                "schema": VISUAL_SCHEMA,
            }
        },
        "store": False,
        "stream": True,
    }

    return sse_post_json(access_token, payload, timeout_read=300)


def apply_visual_recoveries(
    text_result: dict[str, Any],
    candidates: list[dict[str, Any]],
    visual_results: list[dict[str, Any]],
) -> dict[str, Any]:
    import copy

    final_result = copy.deepcopy(text_result)
    records = final_result.get("records", [])

    recovered_ids: set[str] = set()
    added_records: list[dict[str, Any]] = []

    for candidate, visual in zip(candidates, visual_results):
        if visual.get("decision") != "belongs":
            continue

        gap_ids = set(candidate["segment_ids"])
        recovered_ids |= gap_ids

        added_records.append(
            {
                "slide_number": candidate["slide_number"],
                "segment_ids": candidate["segment_ids"],
                "status": "aligned",
                "rationale": (
                    "[visual_fallback] "
                    + str(visual.get("reason", "")).strip()
                ),
                "alignment_source": "visual_fallback",
                "fallback_trigger": candidate["trigger"],
                "visual_evidence": visual.get("visual_evidence", []),
            }
        )

    new_records: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        ids = [str(x) for x in record.get("segment_ids", [])]
        if record.get("status") == "unassigned":
            remaining = [x for x in ids if x not in recovered_ids]
            if remaining:
                record["segment_ids"] = remaining
                new_records.append(record)
        else:
            new_records.append(record)

    new_records.extend(added_records)
    final_result["records"] = new_records
    return final_result


def compare_with_baseline(
    probe_result: dict[str, Any],
    baseline_path: Path,
) -> dict[str, Any]:
    if not baseline_path.exists():
        return {"baseline_available": False}

    baseline = load_json(baseline_path)

    def flatten(data: dict[str, Any]) -> dict[str, tuple[Any, Any]]:
        records = data.get("records")
        if not isinstance(records, list):
            records = data.get("alignments")
        if not isinstance(records, list):
            return {}

        out: dict[str, tuple[Any, Any]] = {}
        for rec in records:
            if not isinstance(rec, dict):
                continue
            slide = rec.get("slide_number", rec.get("slide"))
            status = rec.get("status")
            seg_ids = rec.get("segment_ids", rec.get("segments", []))
            if isinstance(seg_ids, list):
                for sid in seg_ids:
                    out[str(sid)] = (slide, status)
        return out

    probe_map = flatten(probe_result)
    base_map = flatten(baseline)

    if not base_map:
        return {
            "baseline_available": True,
            "baseline_parsed": False,
        }

    all_ids = sorted(set(probe_map) | set(base_map))
    same = 0
    diffs: list[dict[str, Any]] = []

    for sid in all_ids:
        p = probe_map.get(sid)
        b = base_map.get(sid)
        if p == b:
            same += 1
        else:
            diffs.append(
                {
                    "segment_id": sid,
                    "probe": p,
                    "baseline": b,
                }
            )

    return {
        "baseline_available": True,
        "baseline_parsed": True,
        "same_segment_assignments": same,
        "total_compared_segments": len(all_ids),
        "differences": diffs,
    }


def sum_usage(usages: list[dict[str, Any] | None]) -> dict[str, int]:
    totals = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    for usage in usages:
        if not isinstance(usage, dict):
            continue
        for key in totals:
            value = usage.get(key)
            if isinstance(value, int):
                totals[key] += value
    return totals


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--benchmark-dir",
        type=Path,
        default=Path("output") / "benchmark_chemistry_2026-09-17",
    )
    parser.add_argument(
        "--slides-pdf",
        type=Path,
        default=None,
        help="Path to the original clean chemistry slide PDF. If omitted, search the repository.",
    )
    args = parser.parse_args()

    benchmark_dir = args.benchmark_dir.resolve()
    slides_path = benchmark_dir / "slides.json"
    transcript_path = benchmark_dir / "transcript.json"
    baseline_alignment_path = benchmark_dir / "alignment.json"

    # Resolve the clean source PDF.
    source_pdf = None

    if args.slides_pdf is not None:
        candidate = args.slides_pdf.expanduser().resolve()
        if not candidate.exists():
            raise RuntimeError(f"--slides-pdf does not exist: {candidate}")
        source_pdf = candidate
    else:
        repo_root = Path.cwd().resolve()
        search_roots = [benchmark_dir, repo_root]

        candidates: list[Path] = []
        seen: set[Path] = set()

        for root in search_roots:
            try:
                found = root.rglob("*.pdf")
            except OSError:
                continue

            for candidate in found:
                candidate = candidate.resolve()
                if candidate in seen:
                    continue
                seen.add(candidate)

                name = candidate.name.lower()
                if any(token in name for token in ("annotated", "jegyzet", "note")):
                    continue

                try:
                    doc = pymupdf.open(candidate)
                    page_count = doc.page_count
                    doc.close()
                except Exception:
                    continue

                if page_count == 71:
                    candidates.append(candidate)

        if len(candidates) == 1:
            source_pdf = candidates[0]
        elif len(candidates) > 1:
            print("\nFound multiple clean-looking 71-page PDFs:")
            for idx, candidate in enumerate(candidates, start=1):
                print(f"  {idx}. {candidate}")
            raise RuntimeError(
                'Multiple candidate source PDFs found. Re-run with '
                '--slides-pdf "FULL_PATH_TO_ORIGINAL_PDF".'
            )

    if source_pdf is None:
        raise RuntimeError(
            'Could not locate the original clean 71-page chemistry PDF. '
            'Re-run with --slides-pdf "FULL_PATH_TO_ORIGINAL_PDF".'
        )

    probe_dir = benchmark_dir / "plan_full_alignment_probe"
    probe_dir.mkdir(parents=True, exist_ok=True)

    print("=== FULL CHEMISTRY PLAN-BACKED ALIGNMENT PROBE ===")
    print("No transcription will run.")
    print("No note generation will run.")
    print("No existing benchmark artifact will be overwritten.")
    print(f"Probe output directory: {probe_dir}\n")

    slides, segments = load_full_sample(slides_path, transcript_path)
    slide_text_map = {s.slide_number: s.text for s in slides}
    seg_map = {s.segment_id: s for s in segments}

    print(f"Loaded {len(slides)} slides and {len(segments)} transcript segments.")
    print(f"Source PDF: {source_pdf.name}")

    access_token = start_oauth()
    model = choose_sol_model(get_models(access_token))
    print(f"\nUsing plan-backed model: {model}")

    print("\nRunning ONE full text-alignment request...")
    text_result, text_usage = run_full_text_alignment(
        access_token,
        model,
        slides,
        segments,
    )
    validate_coverage(text_result, segments)

    (probe_dir / "alignment_text_only.json").write_text(
        json.dumps(text_result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    candidates = detect_same_slide_gaps(text_result, segments)

    print(f"Detected {len(candidates)} same-slide-gap visual fallback candidate(s).")

    text_seg_map = records_by_segment(text_result)
    visual_results: list[dict[str, Any]] = []
    visual_usages: list[dict[str, Any] | None] = []

    for index, candidate in enumerate(candidates, start=1):
        slide_number = candidate["slide_number"]
        gap_ids = candidate["segment_ids"]
        print(
            f"Visual fallback {index}/{len(candidates)}: "
            f"slide {slide_number}, segments {', '.join(gap_ids)}"
        )

        png_path = probe_dir / f"slide_{slide_number}_fallback.png"
        render_slide_png(source_pdf, slide_number, png_path)

        prev_id = candidate["prev_segment_id"]
        next_id = candidate["next_segment_id"]

        visual, usage = run_visual_fallback(
            access_token=access_token,
            model=model,
            slide_number=slide_number,
            slide_text=slide_text_map.get(slide_number, ""),
            segment_rows=[seg_map[sid] for sid in gap_ids],
            png_path=png_path,
            prev_context={
                "segment_id": prev_id,
                **text_seg_map.get(prev_id, {}),
            },
            next_context={
                "segment_id": next_id,
                **text_seg_map.get(next_id, {}),
            },
        )

        visual_results.append(visual)
        visual_usages.append(usage)

        (probe_dir / f"visual_fallback_{index:02d}.json").write_text(
            json.dumps(
                {
                    "candidate": candidate,
                    "result": visual,
                    "usage": usage,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    final_result = apply_visual_recoveries(
        text_result,
        candidates,
        visual_results,
    )

    (probe_dir / "alignment_plan_final.json").write_text(
        json.dumps(final_result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    comparison = compare_with_baseline(
        final_result,
        baseline_alignment_path,
    )

    usage_total = sum_usage([text_usage] + visual_usages)

    report = {
        "model": model,
        "slides": len(slides),
        "segments": len(segments),
        "text_alignment_usage": text_usage,
        "visual_fallback_candidate_count": len(candidates),
        "visual_fallback_usages": visual_usages,
        "total_usage": usage_total,
        "baseline_comparison": comparison,
        "visual_candidates": candidates,
        "visual_results": visual_results,
    }

    (probe_dir / "plan_alignment_probe_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("\n=== COMPLETE ===")
    print("Full plan-backed text alignment succeeded.")
    print(f"Visual fallback calls made: {len(visual_results)}")
    print(
        f"Total reported usage: "
        f"{usage_total['input_tokens']} input + "
        f"{usage_total['output_tokens']} output = "
        f"{usage_total['total_tokens']} tokens"
    )

    if comparison.get("baseline_parsed"):
        print(
            f"Baseline-identical segment assignments: "
            f"{comparison['same_segment_assignments']}/"
            f"{comparison['total_compared_segments']}"
        )
        diff_count = len(comparison.get("differences", []))
        print(f"Segment-level differences vs API baseline: {diff_count}")

    print(f"\nOutputs written to:\n  {probe_dir}")
    print(
        "\nNow refresh ChatGPT Settings -> Usage and record the remaining "
        "included usage percentage. Do not run another probe before checking it."
    )

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nCancelled.")
        raise SystemExit(130)
    except Exception as exc:
        print(f"\nFAILED: {exc}")
        print(
            "\nNo API key was used and no secret token was printed. "
            "Copy the non-secret error text back into ChatGPT."
        )
        raise SystemExit(1)
