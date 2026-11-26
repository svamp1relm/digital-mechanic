import pytest

from agent.orchestrator import (
    DeclarativeToolOrchestrator,
    EvidenceContext,
    Intent,
    Tool,
    ToolContext,
    ToolSelectionError,
)


@pytest.mark.parametrize(
    ("intent", "state", "evidence", "expected"),
    [
        (Intent.DIAGNOSE, "NO_CHECK", EvidenceContext(), Tool.DIAGNOSE),
        (Intent.DIAGNOSE, "SUBMITTED", EvidenceContext(), Tool.DIAGNOSE),
        (Intent.ASK, "DRAFT_READY", EvidenceContext(), Tool.ANSWER_QUESTION),
        (
            Intent.PREPARE_TICKET,
            "EVIDENCE_READY",
            EvidenceContext(has_evidence=True),
            Tool.PREPARE_TICKET,
        ),
        (
            Intent.SUBMIT_TICKET,
            "DRAFT_READY",
            EvidenceContext(
                has_evidence=True,
                has_draft=True,
                confirmed=True,
            ),
            Tool.SUBMIT_TICKET,
        ),
    ],
)
def test_declarative_tool_selection(intent, state, evidence, expected):
    context = ToolContext(intent=intent, state=state, evidence=evidence)
    assert DeclarativeToolOrchestrator().select(context) == expected


@pytest.mark.parametrize(
    "context",
    [
        ToolContext(Intent.PREPARE_TICKET, "NORMAL", EvidenceContext()),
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
            EvidenceContext(has_evidence=True, has_draft=True, confirmed=False),
        ),
        ToolContext(
            Intent.SUBMIT_TICKET,
            "EVIDENCE_READY",
            EvidenceContext(has_evidence=True, has_draft=True, confirmed=True),
        ),
    ],
)
def test_preconditions_cannot_be_bypassed(context):
    with pytest.raises(ToolSelectionError):
        DeclarativeToolOrchestrator().select(context)
