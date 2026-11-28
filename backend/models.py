from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from agent.models import SourceRef


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CheckRef(ApiModel):
    session_id: str = Field(min_length=1)
    checked_at: datetime


class Vehicle(ApiModel):
    vehicle_id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    model: str | None
    engine_model: str = Field(min_length=1)
    fuel: Literal["дизель", "бензин"] | None = None
    checks: tuple[CheckRef, ...]


class DiagnosticView(ApiModel):
    status: Literal["normal", "anomaly", "check_failed"]
    anomaly_type: str | None = Field(default=None, pattern=r"^F(0[1-9]|1[0-4])$")
    anomaly_title: str | None = None
    anomaly_score: float | None = Field(default=None, ge=0, le=1)
    confidence: float | None = Field(default=None, ge=0, le=1)
    signal_quality: Literal["good", "warning", "bad"]
    description: str
    model_version: str = Field(min_length=1)


class Diagnostic(DiagnosticView):
    vehicle_id: str = Field(min_length=1)
    session_id: str = Field(min_length=1)

    def view(self) -> DiagnosticView:
        return DiagnosticView(
            **self.model_dump(exclude={"vehicle_id", "session_id"})
        )


class TicketDraftView(ApiModel):
    draft_id: str = Field(min_length=1)
    revision: int = Field(ge=0)
    conversation_id: str = Field(min_length=1)
    vehicle: Vehicle
    session_id: str = Field(min_length=1)
    anomaly_type: str = Field(pattern=r"^F(0[1-9]|1[0-4])$")
    anomaly_title: str = Field(min_length=1)
    conclusion: str = Field(min_length=1)
    proposed_urgency: Literal["low", "medium", "high"]
    urgency: Literal["low", "medium", "high"]
    urgency_overridden: bool
    urgency_reason: str = Field(min_length=1)
    operations: tuple[str, ...] = Field(min_length=1)
    spare_parts: tuple[str, ...]
    references: tuple[SourceRef, ...] = Field(min_length=1)


class SessionSnapshot(ApiModel):
    conversation_id: str
    vehicle: Vehicle
    session_id: str | None
    state: Literal[
        "NO_CHECK",
        "RETRY_REQUIRED",
        "NORMAL",
        "ANOMALY_UNCONFIRMED",
        "EVIDENCE_MISSING",
        "EVIDENCE_READY",
        "DRAFT_READY",
        "SUBMITTED",
    ]
    revision: int = Field(ge=0)
    diagnostic: DiagnosticView | None
    explanation: str | None
    sources: tuple[SourceRef, ...]
    decision_reasons: tuple[str, ...]
    warnings: tuple[str, ...] = ()
    can_create_draft: bool
    active_draft: TicketDraftView | None
    submit_outcome_unknown: bool = False
    ticket_number: str | None
    inspection_result: Literal["matches", "mismatch"] | None = None


class InspectionResultRequest(ApiModel):
    result: Literal["matches", "mismatch"]
    expected_revision: int = Field(ge=0)


class CreateConversationRequest(ApiModel):
    vehicle_id: str = Field(min_length=1)


class DiagnosticRequest(ApiModel):
    session_id: str = Field(min_length=1)
    expected_revision: int = Field(ge=0)


class MessageRequest(ApiModel):
    text: str = Field(min_length=1)
    expected_revision: int = Field(ge=0)

    @field_validator("text")
    @classmethod
    def text_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("text must not be blank")
        return value


class CreateDraftRequest(ApiModel):
    expected_revision: int = Field(ge=0)


class UpdateUrgencyRequest(ApiModel):
    urgency: Literal["low", "medium", "high"]
    expected_revision: int = Field(ge=0)


class SubmitRequest(ApiModel):
    revision: int = Field(ge=0)
    confirmed: bool


class MessageResponse(ApiModel):
    message_id: str
    answer: str
    sources: tuple[SourceRef, ...]
    session: SessionSnapshot


class DraftResponse(ApiModel):
    draft: TicketDraftView
    session: SessionSnapshot


class SubmitResponse(ApiModel):
    ticket_number: str
    submitted_at: datetime
    session: SessionSnapshot
