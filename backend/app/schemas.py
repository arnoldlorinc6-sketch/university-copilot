from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class UserInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    display_name: str | None = None
    email: str | None = None
    role: Literal["user", "admin"]
    status: Literal["active", "disabled"]


class ActivationRequest(BaseModel):
    invite_code: str = Field(min_length=32, max_length=256)
    device_label: str | None = Field(default=None, max_length=200)


class ActivationResponse(BaseModel):
    device_token: str
    user: UserInfo


class HealthResponse(BaseModel):
    status: Literal["healthy"] = "healthy"
    version: str
    transcription_available: bool = False
    capabilities: dict[str, bool] = Field(default_factory=dict)


class JobCreate(BaseModel):
    type: Literal["connection_test"]


class JobInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    type: str
    status: str
    created_at: datetime
    updated_at: datetime
    result: dict | None = None
    transcription: dict | None = None
    reasoning: dict | None = None
    recovery: dict | None = None


class CreditBalanceInfo(BaseModel):
    posted: int
    reserved: int
    available: int


class CreditLedgerInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    amount: int
    entry_type: str
    status: str
    idempotency_key: str
    related_job_id: str | None = None
    reservation_id: str | None = None
    related_entry_id: str | None = None
    note: str | None = None
    created_at: datetime
    created_by: str | None = None


class CreditLedgerPage(BaseModel):
    items: list[CreditLedgerInfo]
    offset: int
    limit: int


class CreditReservationInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    amount_reserved: int
    amount_settled: int | None = None
    status: str
    related_job_id: str | None = None
    created_at: datetime
    expires_at: datetime | None = None
    settled_at: datetime | None = None
    released_at: datetime | None = None


class CreditReservationPage(BaseModel):
    items: list[CreditReservationInfo]
    offset: int
    limit: int
