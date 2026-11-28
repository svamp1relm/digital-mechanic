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
        (0.49, "ANOMALY_UNCONFIRMED", 0),
        (0.5, "EVIDENCE_READY", 3),
        (0.51, "EVIDENCE_READY", 3),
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
        assert [request.query for request in harness.retrieval.requests] == [
            "Дизельная топливоподача",
            "Дизельная топливоподача Резкий стук и дымный выхлоп",
            "проверка регулировка угла опережения впрыска по установочным меткам",
        ]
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


def test_signal_warning_is_explicit_when_confidence_passes():
    harness = build_harness(
        diagnostics=(make_diagnostic(confidence=0.5, signal_quality="warning"),)
    )
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        snapshot = diagnose(client, conversation_id)
        assert snapshot["state"] == "EVIDENCE_READY"
        assert "помех" in snapshot["explanation"]
        assert "warning" in snapshot["explanation"]
        assert "0.50" in snapshot["explanation"]
        assert "signal_warning_review_required" in snapshot["decision_reasons"]


def test_signal_warning_is_explicit_when_evidence_is_missing():
    harness = build_harness(
        diagnostics=(make_diagnostic(confidence=0.5, signal_quality="warning"),),
        retrieval=MockRetrievalService(hits=()),
    )
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        snapshot = diagnose(client, conversation_id)
        assert snapshot["state"] == "EVIDENCE_MISSING"
        assert "warning" in snapshot["explanation"]
        assert "Применимая инструкция не найдена" in snapshot["explanation"]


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


@pytest.mark.parametrize(
    ("code", "score", "expected", "adjusted"),
    [
        ("F02", 0.20, "high", False),
        ("F08", 0.84, "medium", False),
        ("F08", 0.85, "high", True),
        ("F11", 0.84, "low", False),
        ("F11", 0.90, "medium", True),
        ("F10", 0.01, "high", False),
    ],
)
def test_urgency_uses_f_code_and_limited_score_increase(code, score, expected, adjusted):
    from backend.policy import DiagnosticPolicy

    urgency, reason = DiagnosticPolicy().urgency(
        make_diagnostic(anomaly_type=code, anomaly_score=score)
    )

    assert urgency == expected
    assert f"Повышение на одну ступень применено: {'да' if adjusted else 'нет'}" in reason
    assert f"Оценка отклонения: {score:.2f}" in reason
    assert "Это рекомендация, а не запрет эксплуатации" in reason
