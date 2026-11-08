"""Authenticated, bounded, idempotent paid reasoning; never persist inputs."""
import base64
from datetime import timedelta
import hashlib
from io import BytesIO
import logging
import time
import warnings

from fastapi import HTTPException
from PIL import Image
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ai_contracts.capabilities import ProviderCapability
from ai_contracts.reasoning import canonical_json, task_spec, validate_result
from .ai_jobs import ProviderNotStarted, ProviderOutcomeUnknown, ProviderRejected
from .credits import (IdempotencyConflict, InsufficientCredits, create_reservation,
                      InvalidCreditOperation)
from .models import Job, ReasoningJobDetail, utcnow
from .reasoning_pricing import ReasoningUsage, charge_for_usage, reservation_amount
from .reasoning_provider import OpenAIReasoningProvider
from .job_recovery import (register_execution, claim_dispatch, record_measurement,
                           mark_uncertain, finish_execution)

logger = logging.getLogger('university_copilot.reasoning')


def capabilities(settings):
    ready = lambda task: bool(settings.ai_execution_enabled and settings.openai_api_key and settings.reasoning.price_for(task))
    return {
        ProviderCapability.STRUCTURED_TEXT_REASONING.value: all(ready(t) for t in
            ('lecture_alignment', 'lecture_notes', 'lecture_notes_evidence_repair')),
        ProviderCapability.STRUCTURED_VISUAL_REASONING.value: ready('visual_alignment_fallback'),
        ProviderCapability.AUDIO_TRANSCRIPTION.value: settings.transcription_available,
    }


def purge_expired_results(session, *, user_id=None):
    query = select(Job).join(ReasoningJobDetail, ReasoningJobDetail.job_id == Job.id).where(
        ReasoningJobDetail.result_expires_at <= utcnow(), Job.result_json.is_not(None))
    if user_id is not None:
        query = query.where(Job.user_id == user_id)
    # JSON-null is not necessarily SQL NULL on every supported database.
    jobs = [job for job in session.scalars(query).all() if job.result_json is not None]
    for job in jobs:
        job.result_json = None
    session.flush()
    return len(jobs)


def reasoning_metadata(detail):
    return {'task_type': detail.task_type, 'schema_version': detail.schema_version,
            'provider': detail.provider, 'model': detail.model, 'provider_model': detail.provider_model,
            'provider_request_id': detail.provider_request_id, 'usage': detail.usage_json,
            'pricing': detail.pricing_json, 'reservation_id': detail.reservation_id,
            'image_count': detail.image_count, 'latency_ms': detail.latency_ms,
            'retry_count': detail.retry_count, 'failure_category': detail.failure_category,
            'result_expires_at': detail.result_expires_at}


def payload_for(job, detail):
    return {'id': job.id, 'type': job.type, 'status': job.status,
            'created_at': job.created_at, 'updated_at': job.updated_at,
            'result': job.result_json, 'reasoning': reasoning_metadata(detail)}


def _replay(session, user_id, key, fingerprint):
    detail = session.scalar(select(ReasoningJobDetail).where(
        ReasoningJobDetail.user_id == user_id, ReasoningJobDetail.idempotency_key == key))
    if detail is None:
        return None
    if detail.request_fingerprint != fingerprint:
        raise HTTPException(status_code=409, detail='Reasoning idempotency conflict.')
    purge_expired_results(session, user_id=user_id)
    result = payload_for(session.get(Job, detail.job_id), detail)
    session.commit()
    return result


def _reject_sensitive_fields(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key.casefold().replace('-', '_') in {'password', 'api_key', 'authorization',
                    'cookies', 'cookie', 'device_token', 'access_token', 'refresh_token',
                    'samlresponse', 'authstate', 'neptun_session', 'moodle_session'}:
                raise ValueError('Credential/session fields are not reasoning inputs')
            _reject_sensitive_fields(item)
    elif isinstance(value, list):
        for item in value:
            _reject_sensitive_fields(item)


def validate_inputs(body, config, spec):
    images = []
    try:
        _reject_sensitive_fields(body.structured_input)
        payload = spec.input_model.model_validate(body.structured_input).model_dump(mode='json')
        encoded = canonical_json(payload).encode()
        if len(encoded) > config.max_input_bytes:
            raise HTTPException(status_code=413, detail='Reasoning text input is too large.')
        if (spec.visual and not body.images) or (not spec.visual and body.images):
            raise ValueError('Task image requirements not met')
        if len(body.images) > config.max_image_count:
            raise HTTPException(status_code=413, detail='Too many reasoning images.')
        for attachment in body.images:
            if len(attachment.data_base64) > 4 * ((config.max_image_bytes + 2) // 3):
                raise HTTPException(status_code=413, detail='Reasoning image is too large.')
            data = base64.b64decode(attachment.data_base64, validate=True)
            if not data or len(data) > config.max_image_bytes:
                raise HTTPException(status_code=413, detail='Reasoning image is too large or empty.')
            with warnings.catch_warnings():
                warnings.simplefilter('error', Image.DecompressionBombWarning)
                with Image.open(BytesIO(data)) as image:
                    if (image.format not in {'PNG', 'JPEG'} or
                            attachment.media_type != ('image/png' if image.format == 'PNG' else 'image/jpeg') or
                            image.width * image.height > config.max_image_pixels):
                        raise ValueError('Invalid image format or dimensions')
                    image.verify()
            images.append((attachment.media_type, data))
        # UTF-8 bytes provide a conservative text-token budget plus schema/wrapper
        # overhead. Image usage is model-dependent; out-of-bound actuals reconcile.
        input_bound = (len(encoded) + len(spec.instructions.encode())
                       + len(canonical_json(spec.result_model.model_json_schema()).encode())
                       + 2048 + len(images) * config.image_token_budget)
        if input_bound > config.max_input_tokens:
            raise HTTPException(status_code=413, detail='Reasoning token budget exceeded.')
        return payload, images, len(encoded)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=422, detail='Invalid bounded reasoning input or image.') from None


def _log(job_id, user_id, model, status, reservation_id, **extra):
    logger.info('reasoning job ' + status, extra={
        'job_id': job_id, 'user_id': user_id, 'provider_model': model,
        'job_status': status, 'reservation_id': reservation_id, **extra})


def execute_reasoning(*, app, user_id, body, visual):
    settings, factory = app.state.settings, app.state.session_factory
    config, spec = settings.reasoning, task_spec(body.task_type)
    if spec.visual != visual:
        raise HTTPException(status_code=422, detail='Task does not match reasoning endpoint.')
    model, price = config.model_for(body.task_type), config.price_for(body.task_type)
    if not settings.ai_execution_enabled or not settings.openai_api_key or price is None:
        raise HTTPException(status_code=503, detail='Backend reasoning capability is not configured.')
    if body.expected_model is not None and body.expected_model != model:
        raise HTTPException(status_code=422, detail='Requested model does not match server stage configuration.')
    payload, images, input_bytes = validate_inputs(body, config, spec)
    fingerprint = hashlib.sha256(canonical_json({
        'task': body.task_type, 'schema_version': body.schema_version, 'payload': payload,
        'schema': spec.result_model.model_json_schema(), 'instructions': spec.instructions,
        'model': model, 'effort': body.effort, 'max_output_tokens': config.max_output_tokens,
        'images': [(mime, hashlib.sha256(data).hexdigest()) for mime, data in images],
    }).encode()).hexdigest()
    with factory() as session:
        existing = _replay(session, user_id, body.idempotency_key, fingerprint)
        if existing:
            return existing
    own_provider = False
    provider = getattr(app.state, 'reasoning_provider', None)
    try:
        if provider is None:
            try:
                provider = OpenAIReasoningProvider(api_key=settings.openai_api_key, timeout=config.timeout_seconds)
                own_provider = True
            except Exception:
                raise HTTPException(status_code=503, detail='Backend reasoning provider is unavailable.') from None
        reserved = reservation_amount(config, price)
        with factory() as session:
            try:
                reservation = create_reservation(session, user_id=user_id, amount=reserved,
                    idempotency_key='reasoning:' + hashlib.sha256(body.idempotency_key.encode()).hexdigest(),
                    expires_at=utcnow() + timedelta(hours=config.reservation_hours))
                job = Job(user_id=user_id, type=('structured_visual_reasoning' if visual else 'structured_text_reasoning'),
                          status='running', result_json=None)
                session.add(job)
                session.flush()
                reservation.related_job_id = job.id
                detail = ReasoningJobDetail(job_id=job.id, user_id=user_id,
                    idempotency_key=body.idempotency_key, request_fingerprint=fingerprint,
                    task_type=body.task_type, schema_version=body.schema_version, model=model,
                    reservation_id=reservation.id, input_bytes=input_bytes, image_count=len(images),
                    pricing_json={'version': config.pricing_version, 'model': model,
                        'rates': price.model_dump(), 'reserved_credits': reserved,
                        'input_token_budget': config.max_input_tokens,
                        'max_output_tokens': config.max_output_tokens, 'actual_credits': None})
                session.add(detail)
                register_execution(session, job, reservation)
                session.commit()
                job_id, reservation_id = job.id, reservation.id
            except InsufficientCredits:
                session.rollback()
                raise HTTPException(status_code=402, detail='Insufficient Copilot Credits.') from None
            except (IdempotencyConflict, IntegrityError):
                session.rollback()
                existing = _replay(session, user_id, body.idempotency_key, fingerprint)
                if existing:
                    return existing
                raise HTTPException(status_code=409, detail='Reasoning idempotency conflict.') from None
        _log(job_id, user_id, model, 'running', reservation_id)
        try:
            token = claim_dispatch(factory, job_id, config.timeout_seconds)
        except InvalidCreditOperation:
            raise HTTPException(status_code=409, detail='Job dispatch was cancelled; inspect its saved state.') from None
        started = time.monotonic()
        response, failure, release = None, None, False
        try:
            response = provider.execute(spec=spec, payload=payload, images=images,
                                        model=model, effort=body.effort, max_output_tokens=config.max_output_tokens)
        except (ProviderNotStarted, ProviderRejected) as error:
            failure = 'validation_before_provider' if isinstance(error, ProviderNotStarted) else 'provider_rejected'
            release = True
        except Exception:
            failure = 'provider_outcome_unknown'
        usage, actual, validated = None, None, None
        if response is not None:
            try:
                usage = ReasoningUsage.model_validate(response.usage)
                actual = charge_for_usage(usage, price)
                if usage.input_tokens > config.max_input_tokens or usage.output_tokens > config.max_output_tokens or actual > reserved:
                    failure = 'usage_exceeds_reservation'
            except (ValueError, TypeError):
                failure = 'usage_unavailable'
            if failure is None:
                record_measurement(factory, job_id, token, actual, usage.model_dump())
                try:
                    if response.status != 'completed' or len(response.text.encode()) > config.max_output_tokens * 16:
                        raise ValueError('Incomplete or excessive structured output')
                    validated = validate_result(spec, response.text, payload)
                except Exception:
                    failure = 'invalid_structured_output'
        elapsed = int((time.monotonic() - started) * 1000)
        uncertain = failure in {'provider_outcome_unknown', 'usage_unavailable', 'usage_exceeds_reservation'}
        if uncertain:
            mark_uncertain(factory, job_id, token)
        with factory() as session:
            # Financial primitives must begin before ORM queries on SQLite.
            if release:
                finish_execution(session, job_id, token=token, failure=failure, nonbillable=True)
            elif usage is not None and failure not in {'usage_exceeds_reservation', 'usage_unavailable'}:
                finish_execution(session, job_id, token=token, failure=failure)
            job, detail = session.get(Job, job_id), session.get(ReasoningJobDetail, job_id)
            job.status = 'needs_reconciliation' if uncertain else 'failed' if failure else 'completed'
            job.result_json = validated if not failure else None
            detail.failure_category = failure
            detail.completed_at = utcnow()
            detail.latency_ms = elapsed
            detail.usage_json = usage.model_dump() if usage else None
            if response:
                request_id = response.request_id
                detail.provider_request_id = request_id[:200] if isinstance(request_id, str) else None
                detail.provider_model = response.model[:100] if isinstance(response.model, str) else None
            detail.pricing_json = {**detail.pricing_json, 'actual_credits': actual,
                                   'settled_credits': 0 if release else actual if usage is not None and failure not in
                                   {'usage_exceeds_reservation', 'usage_unavailable'} else None}
            detail.result_expires_at = utcnow() + timedelta(seconds=config.result_retention_seconds)
            session.commit()
            result = payload_for(job, detail)
        _log(job_id, user_id, model, result['status'], reservation_id,
             failure_category=failure, settlement_amount=result['reasoning']['pricing']['settled_credits'])
        return result
    finally:
        images.clear()  # Images never touch backend disk.
        if own_provider:
            try:
                provider.close()
            except Exception:
                pass
