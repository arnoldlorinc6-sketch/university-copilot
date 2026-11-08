from __future__ import annotations

from datetime import timedelta
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .credits import (IdempotencyConflict, InsufficientCredits, create_reservation,
                      InvalidCreditOperation)
from .models import Job, TranscriptionJobDetail, utcnow
from .transcription_pricing import price_transcription
from .transcription_provider import (OpenAITranscriptionProvider, ProviderOutcomeUnknown,
                                     ProviderRejected)
from .job_recovery import (register_execution, claim_dispatch, record_measurement,
                           mark_uncertain, finish_execution)


ALLOWED_SUFFIXES = {".mp3", ".m4a", ".wav", ".flac", ".ogg", ".aac", ".mp4"}
ALLOWED_TYPES = {
    "audio/mpeg", "audio/mp3", "audio/mp4", "audio/x-m4a", "audio/wav",
    "audio/x-wav", "audio/flac", "audio/ogg", "audio/aac", "video/mp4",
    "application/octet-stream",
}
logger = logging.getLogger("university_copilot.transcription")


def _fingerprint(values: dict) -> str:
    body = json.dumps(values, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def inspect_duration_ms(path: Path) -> int:
    mutagen_available = True
    try:
        from mutagen import File as MutagenFile
        media = MutagenFile(path)
        value = int(round(float(media.info.length) * 1000))
        if value > 0:
            return value
    except ImportError:
        mutagen_available = False
    except Exception:
        pass
    if path.suffix.casefold() == ".wav":
        try:
            import wave
            with wave.open(str(path), "rb") as stream:
                value = int(round(stream.getnframes() * 1000 / stream.getframerate()))
            if value > 0:
                return value
        except (OSError, ValueError, wave.Error, ZeroDivisionError):
            pass
    ffprobe = os.getenv("UNIVERSITY_COPILOT_BACKEND_FFPROBE") or shutil.which("ffprobe")
    if not ffprobe:
        base = Path(os.getenv("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
        ffprobe = next((str(item) for item in sorted(
            base.glob("Gyan.FFmpeg_*/ffmpeg-*/bin/ffprobe.exe"), reverse=True)), None)
    if not ffprobe:
        if mutagen_available:
            raise HTTPException(status_code=422, detail="The uploaded audio could not be inspected.")
        raise HTTPException(status_code=503, detail="Backend audio inspection is unavailable.")
    try:
        run = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, timeout=20, check=True,
        )
        value = int(round(float(run.stdout.strip()) * 1000))
    except (OSError, ValueError, subprocess.SubprocessError):
        raise HTTPException(status_code=422, detail="The uploaded audio could not be inspected.") from None
    if value <= 0:
        raise HTTPException(status_code=422, detail="The uploaded audio has no usable duration.")
    return value


def save_upload(upload: UploadFile, *, limit: int, directory=None):
    suffix = Path(upload.filename or "").suffix.casefold()
    content_type = (upload.content_type or "application/octet-stream").casefold()
    if suffix not in ALLOWED_SUFFIXES or content_type not in ALLOWED_TYPES:
        raise HTTPException(status_code=415, detail="Unsupported transcription media type.")
    digest = hashlib.sha256()
    size = 0
    temporary = tempfile.NamedTemporaryFile(prefix="uc-transcription-", suffix=suffix, delete=False, dir=directory)
    path = Path(temporary.name)
    try:
        while True:
            block = upload.file.read(1024 * 1024)
            if not block:
                break
            size += len(block)
            if size > limit:
                raise HTTPException(status_code=413, detail="Transcription upload is too large.")
            digest.update(block)
            temporary.write(block)
        temporary.close()
        if size == 0:
            raise HTTPException(status_code=422, detail="Transcription upload is empty.")
        return path, size, digest.hexdigest()
    except Exception:
        temporary.close()
        path.unlink(missing_ok=True)
        raise


def _metadata(detail: TranscriptionJobDetail | None):
    if detail is None:
        return None
    return {
        "duration_ms": detail.duration_ms,
        "provider": detail.provider,
        "model": detail.model,
        "provider_request_id": detail.provider_request_id,
        "usage": detail.usage_json,
        "pricing": detail.pricing_json,
        "failure_category": detail.failure_category,
        "failure_message": detail.failure_message,
    }


def job_payload(job: Job, detail: TranscriptionJobDetail | None = None):
    return {
        "id": job.id, "type": job.type, "status": job.status,
        "created_at": job.created_at, "updated_at": job.updated_at,
        "result": job.result_json, "transcription": _metadata(detail),
    }


def execute_transcription(*, app, user_id: str, upload: UploadFile,
                          idempotency_key: str, language: str | None, prompt: str | None,
                          provider=None):
    settings = app.state.settings
    if not settings.transcription_available:
        raise HTTPException(status_code=503, detail="Backend transcription is not configured.")
    if not idempotency_key or len(idempotency_key) > 200:
        raise HTTPException(status_code=422, detail="A bounded idempotency key is required.")
    path = None
    try:
        upload_options = {'limit': settings.transcription_max_upload_bytes}
        if settings.environment == 'production':
            upload_options['directory'] = settings.temp_directory
        path, size, sha256 = save_upload(upload, **upload_options)
        duration_ms = inspect_duration_ms(path)
        model = settings.transcription_model
        values = {
            "input_sha256": sha256, "size": size, "duration_ms": duration_ms,
            "model": model, "language": language or None,
            "prompt_sha256": hashlib.sha256((prompt or "").encode()).hexdigest(),
        }
        request_fingerprint = _fingerprint(values)
        factory = app.state.session_factory
        with factory() as session:
            existing = session.scalar(select(TranscriptionJobDetail).where(
                TranscriptionJobDetail.user_id == user_id,
                TranscriptionJobDetail.idempotency_key == idempotency_key))
            if existing:
                if existing.request_fingerprint != request_fingerprint:
                    raise HTTPException(status_code=409, detail="Idempotency key conflict.")
                return job_payload(session.get(Job, existing.job_id), existing)

        price = price_transcription(
            duration_ms=duration_ms,
            credits_per_minute=settings.transcription_credits_per_minute,
            minimum_credits=settings.transcription_minimum_credits,
            reservation_buffer_bps=settings.transcription_reservation_buffer_bps,
            provider_microdollars_per_minute=settings.transcription_provider_microdollars_per_minute,
            version=settings.transcription_pricing_version,
        )
        try:
            provider = provider or getattr(app.state, "transcription_provider", None) \
                or OpenAITranscriptionProvider(
                    api_key=settings.openai_api_key, timeout=settings.transcription_timeout_seconds)
        except Exception:
            raise HTTPException(status_code=503, detail="Backend transcription is unavailable.") from None
        with factory() as session:
            try:
                reservation = create_reservation(
                    session, user_id=user_id, amount=price.reserved_credits,
                    idempotency_key="transcription:" + idempotency_key,
                    expires_at=utcnow() + timedelta(hours=settings.transcription_reservation_hours),
                )
                job = Job(user_id=user_id, type="transcription", status="running",
                          result_json=None)
                session.add(job)
                session.flush()
                reservation.related_job_id = job.id
                detail = TranscriptionJobDetail(
                    job_id=job.id, user_id=user_id, idempotency_key=idempotency_key,
                    request_fingerprint=request_fingerprint, input_sha256=sha256,
                    input_size=size, duration_ms=duration_ms, model=model,
                    provider="openai",
                    language=language or None, prompt_sha256=values["prompt_sha256"],
                    reservation_id=reservation.id, pricing_json=price.as_dict(),
                    started_at=utcnow(),
                )
                session.add(detail)
                register_execution(session, job, reservation)
                session.commit()
                job_id, reservation_id = job.id, reservation.id
                logger.info("transcription job running", extra={
                    "job_id": job_id, "user_id": user_id, "job_status": "running",
                    "provider_model": model, "reservation_id": reservation_id,
                })
            except InsufficientCredits:
                session.rollback()
                raise HTTPException(status_code=402, detail="Insufficient Copilot Credits.") from None
            except (IdempotencyConflict, IntegrityError):
                session.rollback()
                existing = session.scalar(select(TranscriptionJobDetail).where(
                    TranscriptionJobDetail.user_id == user_id, TranscriptionJobDetail.idempotency_key == idempotency_key))
                if existing and existing.request_fingerprint == request_fingerprint:
                    return job_payload(session.get(Job, existing.job_id), existing)
                raise HTTPException(status_code=409, detail="Idempotency key conflict.") from None

        try:
            token = claim_dispatch(factory, job_id, settings.transcription_timeout_seconds)
        except InvalidCreditOperation:
            raise HTTPException(status_code=409, detail='Job dispatch was cancelled; inspect its saved state.') from None
        try:
            response = provider.transcribe(path, model=model, language=language, prompt=prompt)
        except ProviderRejected as error:
            with factory() as session:
                finish_execution(session, job_id, token=token, failure='provider_rejected', nonbillable=True)
                job, detail = session.get(Job, job_id), session.get(TranscriptionJobDetail, job_id)
                job.status = "failed"
                detail.failure_category = "provider_rejected"
                detail.failure_message = "The transcription provider rejected the request."
                detail.completed_at = utcnow()
                session.commit()
                logger.info("transcription job failed", extra={
                    "job_id": job_id, "user_id": user_id, "job_status": "failed",
                    "provider_model": model, "reservation_id": reservation_id,
                    "settlement_amount": 0, "failure_category": "provider_rejected",
                })
            raise HTTPException(status_code=502, detail="The transcription provider rejected the request.") from None
        except ProviderOutcomeUnknown as error:
            mark_uncertain(factory, job_id, token)
            with factory() as session:
                job, detail = session.get(Job, job_id), session.get(TranscriptionJobDetail, job_id)
                job.status = "needs_reconciliation"
                detail.failure_category = "provider_outcome_unknown"
                detail.failure_message = "The transcription provider outcome could not be confirmed."
                detail.completed_at = utcnow()
                session.commit()
                logger.info("transcription job failed", extra={
                    "job_id": job_id, "user_id": user_id, "job_status": "failed",
                    "provider_model": model, "reservation_id": reservation_id,
                    "failure_category": "provider_outcome_unknown",
                })
            raise HTTPException(status_code=502, detail="The transcription provider outcome is unknown; no automatic retry was made.") from None
        except Exception:
            mark_uncertain(factory, job_id, token)
            with factory() as session:
                job, detail = session.get(Job, job_id), session.get(TranscriptionJobDetail, job_id)
                job.status = "needs_reconciliation"
                detail.failure_category = "provider_outcome_unknown"
                detail.failure_message = "The transcription provider outcome could not be confirmed."
                detail.completed_at = utcnow()
                session.commit()
                logger.info("transcription job failed", extra={
                    "job_id": job_id, "user_id": user_id, "job_status": "failed",
                    "provider_model": model, "reservation_id": reservation_id,
                    "failure_category": "provider_outcome_unknown",
                })
            raise HTTPException(status_code=502, detail="The transcription provider outcome is unknown; no automatic retry was made.") from None

        # Duration-based service pricing is already measured from the actual upload;
        # record only safe numeric provider usage, never transcripts in recovery receipts.
        safe_usage = {k: v for k, v in response.usage.items()
                      if isinstance(k, str) and type(v) in (int, float, bool) and math.isfinite(v)}
        record_measurement(factory, job_id, token, price.actual_credits,
                           {**safe_usage, 'duration_ms': duration_ms})
        with factory() as session:
            finish_execution(session, job_id, token=token)
            job, detail = session.get(Job, job_id), session.get(TranscriptionJobDetail, job_id)
            job.status = "completed"
            job.result_json = {"text": response.text}
            detail.provider_request_id = response.request_id
            detail.usage_json = response.usage
            detail.completed_at = utcnow()
            session.commit()
            logger.info("transcription job completed", extra={
                "job_id": job_id, "user_id": user_id, "job_status": "completed",
                "provider_model": model, "reservation_id": reservation_id,
                "settlement_amount": price.actual_credits,
            })
            return job_payload(job, detail)
    finally:
        if path is not None:
            path.unlink(missing_ok=True)
