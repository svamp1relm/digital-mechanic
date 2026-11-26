from datetime import datetime
from typing import Any
from uuid import uuid4

from agent.models import SourceRef
from backend.models import Diagnostic, TicketDraftView, Vehicle
from backend.state import StoredDraft, VerifiedEvidence


class TicketService:
    def create_draft(
        self,
        *,
        conversation_id: str,
        revision: int,
        vehicle: Vehicle,
        diagnostic: Diagnostic,
        evidence: VerifiedEvidence,
        references: tuple[SourceRef, ...],
        urgency: str,
        urgency_reason: str,
        created_at: datetime,
    ) -> StoredDraft:
        result = evidence.result
        view = TicketDraftView(
            draft_id=str(uuid4()),
            revision=revision,
            conversation_id=conversation_id,
            vehicle=vehicle,
            session_id=diagnostic.session_id,
            anomaly_type=diagnostic.anomaly_type,
            anomaly_title=diagnostic.anomaly_title,
            conclusion=result.conclusion,
            urgency=urgency,
            urgency_reason=urgency_reason,
            operations=result.works,
            spare_parts=result.parts,
            references=references,
        )
        return StoredDraft(view=view, evidence=evidence, created_at=created_at)

    def external_payload(self, draft: StoredDraft) -> dict[str, Any]:
        view = draft.view
        return {
            "vehicle_id": view.vehicle.vehicle_id,
            "session_id": view.session_id,
            "anomaly_type": view.anomaly_type,
            "conclusion": view.conclusion,
            "urgency": view.urgency,
            "operations": list(view.operations),
            "spare_parts": list(view.spare_parts),
            "references": [
                {"manual": source.document, "pdf_page": source.page}
                for source in view.references
            ],
        }
