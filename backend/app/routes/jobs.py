from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from ..auth import current_identity, database_session
from ..models import Job, TranscriptionJobDetail, ReasoningJobDetail, AIJobExecution
from ..reasoning import reasoning_metadata, purge_expired_results
from ..schemas import JobCreate, JobInfo
from ..services import create_connection_job

router = APIRouter()


def job_info(job: Job, detail=None, reasoning_detail=None, execution=None) -> JobInfo:
    return JobInfo(id=job.id, type=job.type, status=job.status,
                   created_at=job.created_at, updated_at=job.updated_at,
                   result=job.result_json,
                   recovery=({'phase': execution.phase,
                              'requires_admin_review': execution.phase == 'needs_reconciliation',
                              'measured_credits': execution.measured_credits} if execution else None),
                   reasoning=reasoning_metadata(reasoning_detail) if reasoning_detail else None,
                   transcription=(None if detail is None else {
                       "duration_ms": detail.duration_ms,
                       "provider": detail.provider,
                       "model": detail.model,
                       "provider_request_id": detail.provider_request_id,
                       "usage": detail.usage_json,
                       "pricing": detail.pricing_json,
                       "failure_category": detail.failure_category,
                       "failure_message": detail.failure_message,
                   }))


@router.post("/jobs", response_model=JobInfo, status_code=201)
def create_job(_body: JobCreate, identity=Depends(current_identity),
               session=Depends(database_session)):
    user, _device = identity
    return job_info(create_connection_job(session, user))


@router.get("/jobs", response_model=list[JobInfo])
def list_jobs(identity=Depends(current_identity), session=Depends(database_session)):
    user, _device = identity
    purge_expired_results(session, user_id=user.id)
    jobs = session.scalars(select(Job).where(Job.user_id == user.id).order_by(Job.created_at)).all()
    return [job_info(job, session.get(TranscriptionJobDetail, job.id),
                     session.get(ReasoningJobDetail, job.id), session.get(AIJobExecution, job.id)) for job in jobs]


@router.get("/jobs/{job_id}", response_model=JobInfo)
def get_job(job_id: str, identity=Depends(current_identity), session=Depends(database_session)):
    user, _device = identity
    job = session.get(Job, job_id)
    if job is None or (job.user_id != user.id and user.role != "admin"):
        raise HTTPException(status_code=404, detail="Job not found")
    reasoning_detail = session.get(ReasoningJobDetail, job.id)
    if reasoning_detail and job.user_id != user.id:
        raise HTTPException(status_code=404, detail='Job not found')
    purge_expired_results(session, user_id=job.user_id)
    return job_info(job, session.get(TranscriptionJobDetail, job.id), reasoning_detail,
                    session.get(AIJobExecution, job.id))
