import pytest

from backend.tests.conftest import build_harness
from backend.tests.test_api_flow import create_conversation, create_draft, diagnose


def urgency_url(conversation_id, draft_id):
    return f"/api/conversations/{conversation_id}/ticket-drafts/{draft_id}/urgency"


def submit_url(conversation_id, draft_id):
    return f"/api/conversations/{conversation_id}/ticket-drafts/{draft_id}/submit"


@pytest.mark.parametrize("urgency", ["low", "medium", "high"])
def test_mechanic_urgency_is_submitted_without_new_llm(urgency):
    harness = build_harness()
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        diagnose(client, conversation_id)
        original_response = create_draft(client, conversation_id)
        original = original_response["draft"]
        response = client.post(
            urgency_url(conversation_id, original["draft_id"]),
            json={"urgency": urgency, "expected_revision": original["revision"]},
        )

        assert response.status_code == 200, response.text
        updated = response.json()["draft"]
        assert response.json()["session"]["revision"] == 3
        assert updated["revision"] == 3
        assert updated["proposed_urgency"] == original["proposed_urgency"] == "medium"
        assert updated["urgency"] == urgency
        assert updated["urgency_overridden"] is (urgency != "medium")
        assert updated["urgency_reason"] == original["urgency_reason"]
        for field in ("operations", "references", "conclusion", "spare_parts"):
            assert updated[field] == original[field]

        submitted = client.post(
            submit_url(conversation_id, original["draft_id"]),
            json={"revision": updated["revision"], "confirmed": True},
        )
        assert submitted.status_code == 200, submitted.text
        repeated = client.post(
            submit_url(conversation_id, original["draft_id"]),
            json={"revision": updated["revision"], "confirmed": True},
        )

    assert harness.agent.diagnostic_calls == 1
    assert harness.tickets.submissions[0]["urgency"] == urgency
    assert len(harness.tickets.submissions) == 1
    assert repeated.status_code == 409
    assert repeated.json()["error"]["code"] == "TICKET_ALREADY_SUBMITTED"


def test_urgency_change_invalidates_old_revision_and_requires_new_confirmation():
    harness = build_harness()
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        diagnose(client, conversation_id)
        draft = create_draft(client, conversation_id)["draft"]
        updated = client.post(
            urgency_url(conversation_id, draft["draft_id"]),
            json={"urgency": "low", "expected_revision": 2},
        ).json()["draft"]

        stale = client.post(
            submit_url(conversation_id, draft["draft_id"]),
            json={"revision": 2, "confirmed": True},
        )
        unconfirmed = client.post(
            submit_url(conversation_id, draft["draft_id"]),
            json={"revision": updated["revision"], "confirmed": False},
        )

    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "STALE_SESSION"
    assert unconfirmed.status_code == 400
    assert unconfirmed.json()["error"]["code"] == "CONFIRMATION_REQUIRED"
    assert harness.tickets.submissions == []
    assert harness.agent.diagnostic_calls == 1


@pytest.mark.parametrize(
    "payload",
    [
        {"urgency": "critical", "expected_revision": 2},
        {"urgency": "low", "expected_revision": 2, "operations": ["Подмена"]},
        {"urgency": "low", "expected_revision": 2, "references": []},
    ],
)
def test_urgency_channel_rejects_other_payload_changes(payload):
    harness = build_harness()
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        diagnose(client, conversation_id)
        draft = create_draft(client, conversation_id)["draft"]
        response = client.post(urgency_url(conversation_id, draft["draft_id"]), json=payload)
        snapshot = client.get(f"/api/conversations/{conversation_id}").json()

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    assert snapshot["active_draft"] == draft
    assert snapshot["revision"] == 2
    assert harness.tickets.submissions == []
