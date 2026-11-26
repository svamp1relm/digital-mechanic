import pytest

from agent.orchestrator import (
    DeclarativeToolOrchestrator,
    EvidenceContext,
    Intent,
    Tool,
    ToolContext,
    ToolSelectionError,
)
from tests.support.harness import build_harness, prepare_draft


class RecordingOrchestrator:
    def __init__(self) -> None:
        self.delegate = DeclarativeToolOrchestrator()
        self.contexts: list[ToolContext] = []

    def select(self, context: ToolContext) -> Tool:
        self.contexts.append(context)
        return self.delegate.select(context)


@pytest.mark.anyio
async def test_application_selects_tools_from_intent_state_and_evidence():
    orchestrator = RecordingOrchestrator()
    harness = build_harness(orchestrator=orchestrator)
    async with harness.http_client() as client:
        conversation_id, _, draft_response = await prepare_draft(client)
        draft = draft_response["draft"]
        message = await client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={"text": "Что проверить?", "expected_revision": draft["revision"]},
        )
        assert message.status_code == 200
        submitted = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/{draft['draft_id']}/submit",
            json={"revision": draft["revision"], "confirmed": True},
        )
        assert submitted.status_code == 200

    assert orchestrator.contexts == [
        ToolContext(Intent.DIAGNOSE, "NO_CHECK", EvidenceContext()),
        ToolContext(
            Intent.PREPARE_TICKET,
            "EVIDENCE_READY",
            EvidenceContext(has_evidence=True, evidence_current=True),
        ),
        ToolContext(
            Intent.ASK,
            "DRAFT_READY",
            EvidenceContext(has_evidence=True, has_draft=True),
        ),
        ToolContext(
            Intent.SUBMIT_TICKET,
            "DRAFT_READY",
            EvidenceContext(
                has_evidence=True,
                has_draft=True,
                evidence_current=True,
                confirmed=True,
            ),
        ),
    ]
    assert all(not hasattr(context, "anomaly_type") for context in orchestrator.contexts)


@pytest.mark.parametrize(
    "context",
    [
        ToolContext(
            Intent.PREPARE_TICKET,
            "NORMAL",
            EvidenceContext(has_evidence=True),
        ),
        ToolContext(
            Intent.PREPARE_TICKET,
            "EVIDENCE_READY",
            EvidenceContext(has_evidence=False),
        ),
        ToolContext(
            Intent.PREPARE_TICKET,
            "EVIDENCE_READY",
            EvidenceContext(has_evidence=True, evidence_current=False),
        ),
        ToolContext(
            Intent.SUBMIT_TICKET,
            "DRAFT_READY",
            EvidenceContext(
                has_evidence=True,
                has_draft=True,
                confirmed=False,
            ),
        ),
        ToolContext(
            Intent.SUBMIT_TICKET,
            "EVIDENCE_READY",
            EvidenceContext(
                has_evidence=True,
                has_draft=True,
                confirmed=True,
            ),
        ),
    ],
)
def test_ticket_tool_rules_reject_missing_preconditions(context):
    with pytest.raises(ToolSelectionError):
        DeclarativeToolOrchestrator().select(context)
