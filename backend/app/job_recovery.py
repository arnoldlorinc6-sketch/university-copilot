"""Committed dispatch fence, metering receipt, and explicit uncertain-job resolution.

No provider I/O occurs here. Reservation -> user -> execution is the common lock order.
"""
from datetime import timedelta
import hashlib
import json
import uuid

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from .credits import (_load_reservation_for_write, _aware, InvalidCreditOperation,
                      IdempotencyConflict, release_reservation, settle_reservation)
from .models import (AIJobExecution, AIJobResolution, CreditReservation, Job,
                     ReasoningJobDetail, TranscriptionJobDetail, utcnow)

PAID_TYPES = ('transcription', 'structured_text_reasoning', 'structured_visual_reasoning')
TERMINAL = {'completed', 'known_failed', 'resolved'}


def register_execution(session, job, reservation):
    session.add(AIJobExecution(job_id=job.id, reservation_id=reservation.id, phase='reserved'))
    job.status = 'reserved'


def _locked(session, job_id):
    # Read only the immutable reservation pointer before the financial lock.
    rid = session.scalar(select(AIJobExecution.reservation_id).where(AIJobExecution.job_id == job_id))
    if rid is None:
        raise InvalidCreditOperation('Recovery record not found')
    reservation = _load_reservation_for_write(session, rid)
    execution = session.scalar(select(AIJobExecution).where(AIJobExecution.job_id == job_id)
                               .execution_options(populate_existing=True))
    return execution, reservation, session.get(Job, job_id)


def claim_dispatch(factory, job_id, timeout):
    token = str(uuid.uuid4())
    with factory.begin() as session:
        execution, reservation, job = _locked(session, job_id)
        if execution.phase != 'reserved' or reservation.status != 'active':
            raise InvalidCreditOperation('Job is not available for provider dispatch; inspect existing job state')
        now = utcnow()
        changed = session.execute(update(AIJobExecution).where(
            AIJobExecution.job_id == job_id, AIJobExecution.phase == 'reserved').values(
                phase='running', claim_token=token, dispatched_at=now,
                lease_expires_at=now + timedelta(seconds=timeout + 120)))
        if changed.rowcount != 1:
            raise InvalidCreditOperation('Dispatch already claimed')
        job.status = 'running'
    # Returning is permitted only after COMMIT succeeded.
    return token


def _claim(execution, token):
    if execution.claim_token != token or execution.phase not in {'running', 'needs_reconciliation', 'measured'}:
        raise InvalidCreditOperation('Execution is fenced or already resolved')


def record_measurement(factory, job_id, token, amount, usage):
    with factory.begin() as session:
        execution, reservation, _job = _locked(session, job_id)
        _claim(execution, token)
        if type(amount) is not int or not 0 <= amount <= reservation.amount_reserved or not isinstance(usage, dict):
            raise InvalidCreditOperation('Invalid or over-reservation measurement; reconciliation required')
        if execution.phase == 'measured' and (execution.measured_credits != amount or execution.usage_json != usage):
            raise IdempotencyConflict('Measurement already recorded differently')
        execution.phase = 'measured'
        execution.measured_credits, execution.usage_json = amount, usage


def mark_uncertain(factory, job_id, token):
    with factory.begin() as session:
        execution, _reservation, job = _locked(session, job_id)
        _claim(execution, token)
        # A receipt already committed is stronger evidence than a subsequent exception.
        if execution.phase != 'measured':
            execution.phase = 'needs_reconciliation'
            job.status = 'needs_reconciliation'


def finish_execution(session, job_id, *, token, failure=None, nonbillable=False):
    execution, reservation, job = _locked(session, job_id)
    if execution.phase in {'completed', 'known_failed'} and execution.claim_token == token and reservation.status != 'active':
        return job
    _claim(execution, token)
    if nonbillable:
        if execution.phase == 'measured':
            raise InvalidCreditOperation('Cannot release a measured billable job')
        release_reservation(session, reservation_id=reservation.id, idempotency_key='ai-release:' + job_id,
                            user_id=job.user_id, recovery_authorized=True)
    else:
        if execution.phase != 'measured':
            raise InvalidCreditOperation('A committed measurement is required for settlement')
        settle_reservation(session, reservation_id=reservation.id, actual_amount=execution.measured_credits,
                           idempotency_key='ai-settle:' + job_id, user_id=job.user_id,
                           created_by='ai-service', recovery_authorized=True)
    execution.phase = 'known_failed' if failure else 'completed'
    job.status = 'failed' if failure else 'completed'
    return job


def _detail_failure(session, job_id, category, execution=None):
    detail = session.get(ReasoningJobDetail, job_id) or session.get(TranscriptionJobDetail, job_id)
    if detail:
        detail.failure_category = category
        detail.completed_at = utcnow()
        if execution and execution.usage_json is not None:
            detail.usage_json = execution.usage_json
            detail.pricing_json = {**(detail.pricing_json or {}),
                                  'actual_credits': execution.measured_credits,
                                  'settled_credits': execution.measured_credits}


def reconcile_jobs(factory, *, limit=100):
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise InvalidCreditOperation('Reconciliation limit must be 1..1000')
    counts = {'cancelled_unstarted': 0, 'settled_measured': 0, 'uncertain': 0}
    # Legacy paid holds are conservative, even if they expired under the old policy.
    with factory() as session:
        legacy = list(session.execute(select(Job.id, CreditReservation.id).join(
            CreditReservation, CreditReservation.related_job_id == Job.id).outerjoin(
            AIJobExecution, AIJobExecution.job_id == Job.id).where(
            Job.type.in_(PAID_TYPES), CreditReservation.status == 'active',
            AIJobExecution.job_id.is_(None)).limit(limit)))
    for job_id, rid in legacy:
        with factory.begin() as session:
            reservation = _load_reservation_for_write(session, rid)
            if reservation.status != 'active':
                continue
            if session.get(AIJobExecution, job_id) is None:
                session.add(AIJobExecution(job_id=job_id, reservation_id=rid, phase='needs_reconciliation'))
                session.get(Job, job_id).status = 'needs_reconciliation'
                counts['uncertain'] += 1
    with factory() as session:
        ids = list(session.scalars(select(AIJobExecution.job_id).where(
            (AIJobExecution.phase == 'reserved') |
            ((AIJobExecution.phase.in_(['running', 'measured'])) & (AIJobExecution.lease_expires_at <= utcnow()))
        ).limit(limit)))
    for job_id in ids:
        with factory.begin() as session:
            execution, reservation, job = _locked(session, job_id)
            if execution.phase == 'reserved':
                release_reservation(session, reservation_id=reservation.id, idempotency_key='unstarted:' + job_id,
                                    recovery_authorized=True)
                execution.phase, job.status = 'known_failed', 'failed'
                _detail_failure(session, job_id, 'interrupted_before_dispatch')
                counts['cancelled_unstarted'] += 1
            elif (execution.phase == 'measured' and execution.lease_expires_at and
                  _aware(execution.lease_expires_at) <= utcnow()):
                settle_reservation(session, reservation_id=reservation.id,
                                   actual_amount=execution.measured_credits, idempotency_key='ai-settle:' + job_id,
                                   created_by='ai-recovery', recovery_authorized=True)
                execution.phase, job.status = 'known_failed', 'failed'
                _detail_failure(session, job_id, 'result_interrupted', execution)
                counts['settled_measured'] += 1
            elif (execution.phase == 'running' and execution.lease_expires_at and
                  _aware(execution.lease_expires_at) <= utcnow()):
                execution.phase, job.status = 'needs_reconciliation', 'needs_reconciliation'
                _detail_failure(session, job_id, 'provider_outcome_unknown')
                counts['uncertain'] += 1
    return counts


def inspect_recovery(session, *, limit=100):
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise InvalidCreditOperation('Inspection limit must be 1..1000')
    rows = session.execute(select(AIJobExecution, Job, CreditReservation).join(
        Job, Job.id == AIJobExecution.job_id).join(CreditReservation,
        CreditReservation.id == AIJobExecution.reservation_id).where(
        AIJobExecution.phase.not_in(TERMINAL)).order_by(AIJobExecution.updated_at).limit(limit))
    return [{'job_id': job.id, 'phase': execution.phase, 'held_credits': reservation.amount_reserved
             if reservation.status == 'active' else 0, 'measured_credits': execution.measured_credits,
             'lease_expires_at': execution.lease_expires_at.isoformat() if execution.lease_expires_at else None}
            for execution, job, reservation in rows]


def resolve_job(session, *, job_id, decision, amount, reference, reason, evidence_reference,
                evidence_kind, usage_basis, actor, usage=None, execution_stopped=False, cap_to_reservation=False,
                accept_unknown_cost=False):
    for value, bound in ((reference, 160), (reason, 1000), (evidence_reference, 200),
                         (usage_basis, 1000), (actor, 200)):
        if not isinstance(value, str) or not value.strip() or len(value) > bound:
            raise InvalidCreditOperation('Bounded reason, evidence reference, usage basis, actor and reference are required')
    if not execution_stopped or decision not in {'settle', 'release', 'waive_uncertain'} or type(amount) is not int or amount < 0:
        raise InvalidCreditOperation('Explicit stopped-execution confirmation and a valid decision/amount are required')
    if decision != 'settle' and amount != 0:
        raise InvalidCreditOperation('Release requires zero charge and documented nonbillable evidence')
    if decision != 'settle' and usage is not None:
        raise InvalidCreditOperation('Nonbillable confirmation must not invent metered usage')
    if type(cap_to_reservation) is not bool or (decision != 'settle' and cap_to_reservation):
        raise InvalidCreditOperation('A charge cap is only valid for an explicit settlement')
    if type(accept_unknown_cost) is not bool or accept_unknown_cost != (decision == 'waive_uncertain'):
        raise InvalidCreditOperation('Unrecoverable outcomes require explicit acceptance of unknown provider expense')
    if evidence_kind != {'release': 'provider_nonbillable_confirmation', 'settle': 'provider_metered_usage',
                         'waive_uncertain': 'operator_risk_acceptance'}[decision]:
        raise InvalidCreditOperation('Provider nonbillable confirmation or documented metered usage is required; guesses are not evidence')
    fingerprint = hashlib.sha256(json.dumps([decision, amount, reference, reason, evidence_reference, evidence_kind,
                                            usage_basis, actor, usage, cap_to_reservation, accept_unknown_cost], sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    execution, reservation, job = _locked(session, job_id)
    previous = session.get(AIJobResolution, job_id)
    if previous:
        if previous.fingerprint != fingerprint:
            raise IdempotencyConflict('Job was already resolved differently')
        return previous
    if (execution.phase != 'needs_reconciliation' or reservation.status != 'active' or
            (execution.lease_expires_at and _aware(execution.lease_expires_at) > utcnow())):
        raise InvalidCreditOperation('Only an uncertain, quiescent active hold can be manually resolved')
    if amount > reservation.amount_reserved:
        raise InvalidCreditOperation('Charge cannot exceed the hold; no extra debit is inferred')
    calculated = None if decision == 'waive_uncertain' else 0
    if decision == 'settle':
        try:
            if job.type == 'transcription':
                detail = session.get(TranscriptionJobDetail, job_id)
                if usage != {'duration_ms': detail.duration_ms}:
                    raise ValueError()
                calculated = detail.pricing_json['actual_credits']
            else:
                from .reasoning_pricing import ReasoningUsage, charge_for_usage
                from .reasoning_config import ModelPrice
                detail = session.get(ReasoningJobDetail, job_id)
                measured = ReasoningUsage.model_validate(usage)
                calculated = charge_for_usage(measured, ModelPrice.model_validate(detail.pricing_json['rates']))
                usage = measured.model_dump()
            if type(calculated) is not int or not 0 <= calculated < 2**63:
                raise ValueError()
            if cap_to_reservation:
                if calculated <= reservation.amount_reserved or amount != reservation.amount_reserved:
                    raise ValueError()
            elif calculated != amount:
                raise ValueError()
        except Exception:
            raise InvalidCreditOperation('Documented structured usage must match the saved pricing and explicit charged credits') from None
        settle_reservation(session, reservation_id=reservation.id, actual_amount=amount,
                           idempotency_key='ai-manual:' + job_id, created_by=actor, recovery_authorized=True)
    else:
        release_reservation(session, reservation_id=reservation.id, idempotency_key='ai-manual:' + job_id,
                            recovery_authorized=True)
    waived = None if calculated is None else calculated-amount
    audit = AIJobResolution(job_id=job_id, reference=reference, decision=decision,
        charged_credits=amount, calculated_credits=calculated, waived_credits=waived,
        cap_to_reservation=cap_to_reservation, reason=reason, evidence_reference=evidence_reference,
        evidence_kind=evidence_kind, usage_basis=usage_basis, usage_json=usage, actor=actor, fingerprint=fingerprint)
    session.add(audit)
    execution.phase, job.status = 'resolved', 'failed'
    _detail_failure(session, job_id, 'administratively_reconciled')
    detail = session.get(ReasoningJobDetail, job_id) or session.get(TranscriptionJobDetail, job_id)
    if detail:
        detail.pricing_json = {**(detail.pricing_json or {}), 'settled_credits': amount,
                               'waived_credits': waived,
                               'operator_waived_uncertain': decision == 'waive_uncertain'}
        if decision == 'settle':
            detail.usage_json = usage
            detail.pricing_json = {**detail.pricing_json, 'actual_credits': calculated}
    if decision == 'settle':
        execution.measured_credits, execution.usage_json = calculated, usage
    try:
        session.flush()
    except IntegrityError:
        raise IdempotencyConflict('Reconciliation reference was already used') from None
    return audit
