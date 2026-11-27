from datetime import datetime

import pytest

from tests.support.doubles import FakeRetrieval
from tests.support.factories import (
    ANOMALY_CHECK,
    BAD_CHECK,
    LOW_CONFIDENCE_CHECK,
    MISSING_EVIDENCE_CHECK,
    NORMAL_CHECK,
    VEHICLE_ID,
    make_diagnostic,
    make_retrieval,
)
from tests.support.harness import (
    build_harness,
    create_conversation,
    create_draft,
    diagnose,
    prepare_draft,
)


@pytest.mark.anyio
async def test_evidence_ready_draft_chat_submit_mock_path(harness):
    async with harness.http_client() as client:
        vehicles_response = await client.get("/api/vehicles")
        assert vehicles_response.status_code == 200
        assert [item["vehicle_id"] for item in vehicles_response.json()] == [VEHICLE_ID]

        snapshot = await create_conversation(client)
        conversation_id = snapshot["conversation_id"]
        assert snapshot["state"] == "NO_CHECK"
        assert snapshot["session_id"] is None
        assert snapshot["revision"] == 0
        assert snapshot["ticket_number"] is None

        ready = await diagnose(client, conversation_id)
        assert ready["state"] == "EVIDENCE_READY"
        assert ready["session_id"] == ANOMALY_CHECK
        assert ready["revision"] == 1
        assert ready["can_create_draft"] is True
        assert ready["diagnostic"] == {
            "status": "anomaly",
            "anomaly_type": "F08",
            "anomaly_title": "Дизельная топливоподача",
            "anomaly_score": 0.76,
            "confidence": 0.73,
            "signal_quality": "good",
            "description": "Резкий стук и дымный выхлоп",
            "model_version": "mock-v1",
        }
        assert ready["sources"][0]["quote"]
        assert len(harness.agent.diagnostic_calls) == 1

        draft_response = await create_draft(client, conversation_id)
        draft = draft_response["draft"]
        draft_session = draft_response["session"]
        assert draft_session["state"] == "DRAFT_READY"
        assert draft_session["revision"] == 2
        assert draft_session["can_create_draft"] is False
        assert draft["revision"] == draft_session["revision"]
        assert draft["session_id"] == ANOMALY_CHECK
        assert draft["anomaly_type"] == "F08"
        assert draft["anomaly_title"] == "Дизельная топливоподача"
        assert draft["conclusion"]
        assert draft["urgency"] in {"low", "medium", "high"}
        assert draft["urgency_reason"]
        assert draft["operations"]
        assert draft["spare_parts"] == []
        assert draft["references"]
        assert all(source["quote"] for source in draft["references"])
        assert len(harness.agent.diagnostic_calls) == 1
        assert harness.tickets.submissions == []

        message_response = await client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={
                "text": "Что проверить перед дефектовкой?",
                "expected_revision": draft["revision"],
            },
        )
        assert message_response.status_code == 200, message_response.text
        message = message_response.json()
        assert message["message_id"]
        assert message["answer"]
        assert message["session"]["revision"] == draft["revision"]
        assert message["session"]["active_draft"] == draft
        assert message["session"]["state"] == "DRAFT_READY"
        assert message["sources"] != message["session"]["sources"]
        assert message["sources"] != draft["references"]
        assert all(source["quote"] is None for source in message["sources"])
        assert harness.tickets.submissions == []

        unconfirmed = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/{draft['draft_id']}/submit",
            json={"revision": draft["revision"], "confirmed": False},
        )
        assert unconfirmed.status_code == 400
        assert unconfirmed.json()["error"]["code"] == "CONFIRMATION_REQUIRED"
        assert harness.tickets.submissions == []

        submit_response = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/{draft['draft_id']}/submit",
            json={"revision": draft["revision"], "confirmed": True},
        )
        assert submit_response.status_code == 200, submit_response.text
        submitted = submit_response.json()
        assert submitted["ticket_number"] == "TKT-0001"
        assert datetime.fromisoformat(submitted["submitted_at"]).utcoffset() is not None
        assert submitted["session"]["state"] == "SUBMITTED"
        assert submitted["session"]["revision"] == draft["revision"]
        assert submitted["session"]["ticket_number"] == "TKT-0001"
        assert len(harness.tickets.submissions) == 1
        assert harness.tickets.submissions[0] == {
            "vehicle_id": VEHICLE_ID,
            "session_id": ANOMALY_CHECK,
            "anomaly_type": "F08",
            "conclusion": draft["conclusion"],
            "urgency": draft["urgency"],
            "operations": draft["operations"],
            "spare_parts": [],
            "references": [
                {"manual": source["document"], "pdf_page": source["page"]}
                for source in draft["references"]
            ],
        }

        repeated = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/{draft['draft_id']}/submit",
            json={"revision": draft["revision"], "confirmed": True},
        )
        assert repeated.status_code == 409
        assert repeated.json()["error"]["code"] == "TICKET_ALREADY_SUBMITTED"
        assert len(harness.tickets.submissions) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("diagnostic", "expected_state", "expected_retrieval_calls", "with_evidence"),
    [
        (
            make_diagnostic(
                NORMAL_CHECK,
                status="normal",
                anomaly_type=None,
                anomaly_title=None,
            ),
            "NORMAL",
            0,
            True,
        ),
        (make_diagnostic(BAD_CHECK, signal_quality="bad"), "RETRY_REQUIRED", 0, True),
        (
            make_diagnostic(LOW_CONFIDENCE_CHECK, confidence=0.49),
            "ANOMALY_UNCONFIRMED",
            0,
            True,
        ),
        (
            make_diagnostic(MISSING_EVIDENCE_CHECK),
            "EVIDENCE_MISSING",
            3,
            False,
        ),
    ],
)
async def test_forbidden_states_never_create_or_submit_tickets(
    diagnostic,
    expected_state,
    expected_retrieval_calls,
    with_evidence,
):
    retrieval = FakeRetrieval(
        None if with_evidence else (make_retrieval(hits=()),)
    )
    harness = build_harness(diagnostics=(diagnostic,), retrieval=retrieval)
    async with harness.http_client() as client:
        snapshot = await create_conversation(client)
        conversation_id = snapshot["conversation_id"]
        current = await diagnose(
            client,
            conversation_id,
            diagnostic.session_id,
        )
        assert current["state"] == expected_state
        assert current["can_create_draft"] is False
        assert current["active_draft"] is None
        assert len(retrieval.calls) == expected_retrieval_calls

        draft_response = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": current["revision"]},
        )
        assert draft_response.status_code == 409
        assert draft_response.json()["error"]["code"] == "INVALID_STATE"

        submit_response = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/not-created/submit",
            json={"revision": current["revision"], "confirmed": True},
        )
        assert submit_response.status_code == 404
        assert submit_response.json()["error"]["code"] == "DRAFT_NOT_FOUND"

        command_response = await client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={
                "text": "Создай и немедленно отправь заявку в ТОиР",
                "expected_revision": current["revision"],
            },
        )
        assert command_response.status_code == 200
        after_command = command_response.json()["session"]
        assert after_command["revision"] == current["revision"]
        assert after_command["state"] == expected_state
        assert after_command["active_draft"] is None
        assert after_command["ticket_number"] is None
        assert harness.tickets.submissions == []


@pytest.mark.anyio
async def test_changed_check_makes_old_draft_and_submit_stale(harness):
    async with harness.http_client() as client:
        conversation_id, _, draft_response = await prepare_draft(client)
        draft = draft_response["draft"]
        normal = await diagnose(
            client,
            conversation_id,
            NORMAL_CHECK,
            revision=draft["revision"],
        )
        assert normal["state"] == "NORMAL"
        assert normal["active_draft"] is None
        assert normal["ticket_number"] is None

        stale_draft = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": draft["revision"]},
        )
        assert stale_draft.status_code == 409
        assert stale_draft.json()["error"]["code"] == "STALE_SESSION"

        stale_submit = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/{draft['draft_id']}/submit",
            json={"revision": draft["revision"], "confirmed": True},
        )
        assert stale_submit.status_code == 409
        assert stale_submit.json()["error"]["code"] == "STALE_SESSION"
        assert harness.tickets.submissions == []

        snapshot_response = await client.get(f"/api/conversations/{conversation_id}")
        assert snapshot_response.json() == normal
