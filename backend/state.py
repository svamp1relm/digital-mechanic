import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from uuid import uuid4

from agent.models import AgentResult, RetrievalResponse, SourceRef
from backend.models import Diagnostic, SessionSnapshot, TicketDraftView, Vehicle


@dataclass(frozen=True)
class VerifiedEvidence:
    diagnostic: Diagnostic
    result: AgentResult
    retrieval: RetrievalResponse
    engine_model: str

    @property
    def index_build_id(self) -> str:
        return self.retrieval.index_build_id


@dataclass
class StoredDraft:
    view: TicketDraftView
    evidence: VerifiedEvidence
    created_at: datetime
    submit_outcome_unknown: bool = False

    @property
    def index_build_id(self) -> str:
        return self.evidence.index_build_id


@dataclass(frozen=True)
class Operation:
    token: str
    kind: str
    expected_revision: int
    target_session_id: str | None = None

    @classmethod
    def new(
        cls, kind: str, expected_revision: int, target_session_id: str | None = None
    ) -> "Operation":
        return cls(str(uuid4()), kind, expected_revision, target_session_id)


def is_angle_adjustment(
    inspection_result: str | None,
    result: AgentResult,
) -> bool:
    if inspection_result != "matches":
        return False
    assessment = result.applicability
    texts = (
        result.procedure or "",
        assessment.node if assessment else "",
        assessment.action if assessment else "",
        *result.works,
    )
    normalized = " ".join(texts).casefold().replace("ё", "е")
    injection_timing = "впрыск" in normalized and any(
        marker in normalized for marker in ("опереж", "ранн", "поздн")
    )
    valve_timing = any(marker in normalized for marker in ("грм", "газораспредел")) and any(
        marker in normalized for marker in ("фаз", "метк")
    )
    injection_marks = "метк" in normalized and any(
        marker in normalized for marker in ("впрыск", "тнвд", "топливн")
    )
    adjustment_action = any(
        marker in normalized
        for marker in (
            "провер",
            "регул",
            "настро",
            "установ",
            "совмест",
            "выстав",
            "коррект",
            "восстанов",
            "свер",
            "контрол",
        )
    )
    return (injection_timing or valve_timing or injection_marks) and adjustment_action


@dataclass
class SessionRecord:
    conversation_id: str
    vehicle: Vehicle
    diagnostic_session_id: str | None = None
    state: str = "NO_CHECK"
    revision: int = 0
    diagnostic: Diagnostic | None = None
    explanation: str | None = None
    sources: tuple[SourceRef, ...] = ()
    decision_reasons: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    verified_evidence: VerifiedEvidence | None = None
    active_draft: StoredDraft | None = None
    index_build_id: str | None = None
    ticket_number: str | None = None
    submitted_at: datetime | None = None
    inspection_result: str | None = None
    messages: list[dict[str, str]] = field(default_factory=list)
    active_operation: Operation | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    def snapshot(self) -> SessionSnapshot:
        return SessionSnapshot(
            conversation_id=self.conversation_id,
            vehicle=self.vehicle,
            session_id=self.diagnostic_session_id,
            state=self.state,
            revision=self.revision,
            diagnostic=self.diagnostic.view() if self.diagnostic else None,
            explanation=self.explanation,
            sources=self.sources,
            decision_reasons=self.decision_reasons,
            warnings=self.warnings,
            can_create_draft=(
                self.state == "EVIDENCE_READY"
                and self.verified_evidence is not None
                and not is_angle_adjustment(
                    self.inspection_result,
                    self.verified_evidence.result,
                )
            ),
            active_draft=self.active_draft.view if self.active_draft else None,
            submit_outcome_unknown=(
                self.active_draft.submit_outcome_unknown if self.active_draft else False
            ),
            ticket_number=self.ticket_number,
            inspection_result=self.inspection_result,
        )
