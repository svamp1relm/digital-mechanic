import pytest

from backend.adapters import MockRetrievalService
from backend.tests.conftest import build_harness
from backend.tests.factories import make_diagnostic
from backend.tests.test_api_flow import create_conversation, create_draft, diagnose


@pytest.mark.parametrize(
    ("diagnostic", "expected_state", "retrieval_calls"),
    [
        (
            make_diagnostic(
                status="normal",
                anomaly_type=None,
                anomaly_title=None,
                description="Норма",
            ),
            "NORMAL",
            0,
        ),
        (make_diagnostic(signal_quality="bad"), "RETRY_REQUIRED", 0),
        (
            make_diagnostic(
                status="check_failed",
                anomaly_type=None,
                anomaly_title=None,
                anomaly_score=None,
                confidence=None,
                signal_quality="bad",
            ),
            "RETRY_REQUIRED",
            0,
        ),
        (make_diagnostic(confidence=None), "ANOMALY_UNCONFIRMED", 0),
    ],
)
def test_terminal_diagnostic_states(diagnostic, expected_state, retrieval_calls):
    harness = build_harness(diagnostics=(diagnostic,))
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        snapshot = diagnose(client, conversation_id)
        assert snapshot["state"] == expected_state
        assert snapshot["can_create_draft"] is False
        assert len(harness.retrieval.requests) == retrieval_calls
        assert harness.tickets.submissions == []


@pytest.mark.parametrize(
    ("confidence", "expected_state", "retrieval_calls"),
    [
        (0.59, "ANOMALY_UNCONFIRMED", 0),
        (0.6, "EVIDENCE_READY", 1),
        (0.61, "EVIDENCE_READY", 1),
    ],
)
def test_confidence_threshold_boundaries(confidence, expected_state, retrieval_calls):
    harness = build_harness(
        diagnostics=(make_diagnostic(confidence=confidence),)
    )
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        snapshot = diagnose(client, conversation_id)
        assert snapshot["state"] == expected_state
        assert snapshot["can_create_draft"] is (expected_state == "EVIDENCE_READY")
        assert len(harness.retrieval.requests) == retrieval_calls


def test_no_candidates_exhausts_fixed_filtered_attempts():
    harness = build_harness(retrieval=MockRetrievalService(hits=()))
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        snapshot = diagnose(client, conversation_id)
        assert snapshot["state"] == "EVIDENCE_MISSING"
        assert snapshot["can_create_draft"] is False
        assert "fixed_search_attempts_exhausted" in snapshot["decision_reasons"]
        assert len(harness.retrieval.requests) == 3
        assert all(
            request.engine_model == "ЯМЗ-236М2"
            for request in harness.retrieval.requests
        )
        assert harness.agent.diagnostic_calls == 0

        response = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": 1},
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "INVALID_STATE"
        assert harness.tickets.submissions == []


def test_stale_draft_and_submit_never_reach_toir(harness):
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        diagnose(client, conversation_id)

        stale_draft = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": 0},
        )
        assert stale_draft.status_code == 409
        assert stale_draft.json()["error"]["code"] == "STALE_SESSION"
        assert harness.agent.diagnostic_calls == 1

        draft = create_draft(client, conversation_id)["draft"]
        normal = diagnose(client, conversation_id, "S-NORMAL", revision=2)
        assert normal["revision"] == 3
        assert normal["active_draft"] is None
        assert normal["ticket_number"] is None

        stale_submit = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/{draft['draft_id']}/submit",
            json={"revision": 2, "confirmed": True},
        )
        assert stale_submit.status_code == 409
        assert stale_submit.json()["error"]["code"] == "STALE_SESSION"
        assert harness.tickets.submissions == []


def test_chat_checks_revision_without_invalidating_draft(harness):
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        diagnose(client, conversation_id)
        draft = create_draft(client, conversation_id)
        response = client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={"text": "Вопрос", "expected_revision": 1},
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "STALE_SESSION"
        snapshot = client.get(f"/api/conversations/{conversation_id}").json()
        assert snapshot["revision"] == 2
        assert snapshot["active_draft"] == draft["draft"]


def test_changed_index_invalidates_saved_draft_before_submit(harness):
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        diagnose(client, conversation_id)
        draft = create_draft(client, conversation_id)["draft"]
        harness.retrieval._index_build_id = "new-index"

        response = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/{draft['draft_id']}/submit",
            json={"revision": 2, "confirmed": True},
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "EVIDENCE_INVALID"
        assert harness.tickets.submissions == []
