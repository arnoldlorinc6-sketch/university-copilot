#!/usr/bin/env python3
"""
Focused multimodal visual-fallback probe for the chemistry benchmark.

Goal:
Test whether ChatGPT-plan-backed GPT-5.6 Sol can recover the known slide-16
alignment using the rendered slide image, transcript segments seg_0020-0022,
and neighboring alignment context.

This probe makes exactly ONE plan-backed multimodal Responses API request.

Run from the University Copilot repository root:
    python chatgpt_visual_fallback_probe.py

Optional:
    python chatgpt_visual_fallback_probe.py ^
      --benchmark-dir output/benchmark_chemistry_2026-09-17 ^
      --slides-pdf "C:\path\to\original_chemistry_slides.pdf"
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

TARGET_SLIDE = 16
TARGET_SEGMENTS = ["seg_0020", "seg_0021", "seg_0022"]
EXPECTED_DECISION = "belongs"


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
            b"<html><body><h2>Visual fallback probe received the callback.</h2>"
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
    print("This test does not persist OAuth tokens.")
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


def load_sample(
    benchmark_dir: Path,
) -> tuple[str, list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    slides_path = benchmark_dir / "slides.json"
    transcript_path = benchmark_dir / "transcript.json"
    alignment_path = benchmark_dir / "alignment.json"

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

    if TARGET_SLIDE not in slide_map:
        raise RuntimeError(f"Slide {TARGET_SLIDE} not found in slides.json.")

    missing_segments = [s for s in TARGET_SEGMENTS + ["seg_0019", "seg_0023"] if s not in segment_map]
    if missing_segments:
        raise RuntimeError(f"Missing transcript segments: {missing_segments}")

    target_slide_text = normalize_slide_text(slide_map[TARGET_SLIDE])
    unresolved = [
        {
            "segment_id": sid,
            "start_s": normalize_time(segment_map[sid], True),
            "end_s": normalize_time(segment_map[sid], False),
            "text": normalize_segment_text(segment_map[sid]),
        }
        for sid in TARGET_SEGMENTS
    ]

    prev_context = {
        "segment_id": "seg_0019",
        "start_s": normalize_time(segment_map["seg_0019"], True),
        "end_s": normalize_time(segment_map["seg_0019"], False),
        "text": normalize_segment_text(segment_map["seg_0019"]),
        "slide_number": 15,
        "status": "aligned",
    }

    next_context = {
        "segment_id": "seg_0023",
        "start_s": normalize_time(segment_map["seg_0023"], True),
        "end_s": normalize_time(segment_map["seg_0023"], False),
        "text": normalize_segment_text(segment_map["seg_0023"]),
        "slide_number": 16,
        "status": "aligned",
    }

    if alignment_path.exists():
        try:
            alignment = load_json(alignment_path)
            records = alignment.get("records")
            if not isinstance(records, list):
                records = alignment.get("alignments")
            if isinstance(records, list):
                for rec in records:
                    if not isinstance(rec, dict):
                        continue
                    seg_ids = rec.get("segment_ids", rec.get("segments", []))
                    if not isinstance(seg_ids, list):
                        continue
                    slide_num = rec.get("slide_number", rec.get("slide"))
                    status = rec.get("status")
                    if "seg_0019" in seg_ids:
                        if slide_num is not None:
                            prev_context["slide_number"] = slide_num
                        if isinstance(status, str):
                            prev_context["status"] = status
                    if "seg_0023" in seg_ids:
                        if slide_num is not None:
                            next_context["slide_number"] = slide_num
                        if isinstance(status, str):
                            next_context["status"] = status
        except Exception:
            pass

    return target_slide_text, unresolved, prev_context, next_context


def resolve_source_pdf(benchmark_dir: Path, explicit_pdf: Path | None) -> Path:
    if explicit_pdf is not None:
        candidate = explicit_pdf.expanduser().resolve()
        if not candidate.exists():
            raise RuntimeError(f"--slides-pdf does not exist: {candidate}")
        return candidate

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
        return candidates[0]

    if len(candidates) > 1:
        print("\nFound multiple clean-looking 71-page PDFs:")
        for idx, candidate in enumerate(candidates, start=1):
            print(f"  {idx}. {candidate}")
        raise RuntimeError(
            'Multiple candidate source PDFs found. Re-run with '
            '--slides-pdf "FULL_PATH_TO_ORIGINAL_PDF".'
        )

    raise RuntimeError(
        'Could not locate the original clean 71-page chemistry PDF. '
        'Re-run with --slides-pdf "FULL_PATH_TO_ORIGINAL_PDF".'
    )


def render_slide_png(pdf_path: Path, slide_number: int, out_path: Path) -> None:
    doc = pymupdf.open(pdf_path)
    try:
        page_index = slide_number - 1
        if page_index < 0 or page_index >= doc.page_count:
            raise RuntimeError(
                f"Slide {slide_number} outside PDF page range 1-{doc.page_count}."
            )
        page = doc[page_index]
        pix = page.get_pixmap(matrix=pymupdf.Matrix(2.0, 2.0), alpha=False)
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


def run_probe(
    access_token: str,
    model: str,
    slide_text: str,
    unresolved: list[dict[str, Any]],
    prev_context: dict[str, Any],
    next_context: dict[str, Any],
    png_path: Path,
) -> tuple[dict[str, Any], dict[str, Any] | None, float]:
    image_b64 = base64.b64encode(png_path.read_bytes()).decode("ascii")

    prompt_text = (
        f"Candidate slide: {TARGET_SLIDE}\n\n"
        f"Extracted slide text:\n{slide_text}\n\n"
        "Question: do the unresolved transcript segments belong to this slide?\n"
        "Use only the supplied image, slide text, transcript, and neighbor context. "
        "Neighbor context is supporting context, not proof.\n\n"
        f"Unresolved transcript segments:\n{json.dumps(unresolved, ensure_ascii=False, indent=2)}\n\n"
        f"Previous context:\n{json.dumps(prev_context, ensure_ascii=False, indent=2)}\n\n"
        f"Next context:\n{json.dumps(next_context, ensure_ascii=False, indent=2)}\n"
    )

    payload = {
        "model": model,
        "instructions": (
            "Perform a narrow multimodal slide-alignment fallback decision. "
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
                "name": "visual_fallback_probe",
                "strict": True,
                "schema": VISUAL_SCHEMA,
            }
        },
        "store": False,
        "stream": True,
    }

    output_parts: list[str] = []
    completed_response: dict[str, Any] | None = None
    started = time.perf_counter()

    with requests.post(
        RESPONSES_URL,
        headers={
            "Authorization": f"Bearer {access_token}"},
        json=payload,
        stream=True,
        timeout=(30, 600),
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
                    f"{err.get('code', 'unknown_error')}: "
                    f"{err.get('message', '')}"
                )

            elif event_type == "response.incomplete":
                raise RuntimeError("Plan-backed response was incomplete.")

            elif event_type == "response.completed":
                response_obj = event.get("response")
                if isinstance(response_obj, dict):
                    completed_response = response_obj

    elapsed = time.perf_counter() - started

    if completed_response is None:
        raise RuntimeError("Stream ended without response.completed.")

    raw_output = "".join(output_parts).strip()
    try:
        parsed = json.loads(raw_output)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Structured output was not valid JSON: {raw_output[:1000]}"
        ) from exc

    return parsed, completed_response.get("usage"), elapsed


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

    print("=== CHEMISTRY VISUAL FALLBACK PROBE ===")
    print("One bounded multimodal request only.")
    print("Candidate slide: 16")
    print("Unresolved segments: seg_0020-seg_0022")
    print("No transcription. No notes.\n")

    slide_text, unresolved, prev_context, next_context = load_sample(benchmark_dir)
    source_pdf = resolve_source_pdf(benchmark_dir, args.slides_pdf)

    output_dir = benchmark_dir / "plan_visual_probe"
    output_dir.mkdir(parents=True, exist_ok=True)
    png_path = output_dir / "slide_16_probe.png"
    render_slide_png(source_pdf, TARGET_SLIDE, png_path)

    print(f"Rendered slide image: {png_path}")
    print(f"Source PDF: {source_pdf}")

    access_token = start_oauth()
    model = choose_sol_model(get_models(access_token))
    print(f"\nUsing plan-backed model: {model}")

    print("\nStarting one multimodal visual-fallback request...")
    result, usage, elapsed = run_probe(
        access_token=access_token,
        model=model,
        slide_text=slide_text,
        unresolved=unresolved,
        prev_context=prev_context,
        next_context=next_context,
        png_path=png_path,
    )

    print(f"Latency: {elapsed:.1f} s ({elapsed / 60:.1f} min)\n")
    print("Returned decision:")
    print(json.dumps(result, ensure_ascii=False, indent=2))

    if usage:
        print("\nUsage:")
        print(json.dumps(usage, indent=2))

    out = {
        "model": model,
        "latency_seconds": elapsed,
        "expected_decision": EXPECTED_DECISION,
        "usage": usage,
        "result": result,
        "slide_png": str(png_path),
    }
    out_path = output_dir / "visual_fallback_probe_result.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== RESULT ===")
    if result.get("decision") == EXPECTED_DECISION:
        print(
            "SUCCESS: plan-backed multimodal fallback recovered the expected "
            "slide-16 association."
        )
    else:
        print(
            "STRUCTURED MULTIMODAL REQUEST SUCCEEDED, but the decision differed "
            "from the expected slide-16 recovery."
        )

    print(f"Result saved to: {out_path}")
    print(
        "\nNow check ChatGPT Settings -> Usage before running any other "
        "Codex/Work task, and note the remaining included-usage percentage."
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
