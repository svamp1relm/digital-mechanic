from datetime import datetime
from pathlib import Path

from backend.adapters import JsonVehicleRepository


def create_conversation(client):
    response = client.post("/api/conversations", json={"vehicle_id": "V-1"})
    assert response.status_code == 201
    return response.json()


def diagnose(client, conversation_id, session_id="S-ANOMALY", revision=0):
    response = client.post(
        f"/api/conversations/{conversation_id}/diagnostics",
        json={"session_id": session_id, "expected_revision": revision},
    )
    assert response.status_code == 200, response.text
    return response.json()


def create_draft(client, conversation_id, revision=1):
    response = client.post(
        f"/api/conversations/{conversation_id}/ticket-drafts",
        json={"expected_revision": revision},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_full_draft_chat_submit_flow_without_second_llm(harness):
    with harness.client() as client:
        snapshot = create_conversation(client)
        conversation_id = snapshot["conversation_id"]
        assert snapshot["state"] == "NO_CHECK"
        assert snapshot["revision"] == 0
        assert snapshot["session_id"] is None

        ready = diagnose(client, conversation_id)
        assert ready["state"] == "EVIDENCE_READY"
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
        assert harness.agent.diagnostic_calls == 1

        draft_response = create_draft(client, conversation_id)
        draft = draft_response["draft"]
        assert draft_response["session"]["state"] == "DRAFT_READY"
        assert draft_response["session"]["revision"] == 2
        assert draft["revision"] == 2
        assert draft["session_id"] == "S-ANOMALY"
        assert draft["anomaly_type"] == "F08"
        assert draft["anomaly_title"] == "Дизельная топливоподача"
        assert draft["conclusion"]
        assert draft["urgency"] == "medium"
        assert draft["operations"]
        assert draft["spare_parts"] == []
        assert draft["references"]
        assert harness.agent.diagnostic_calls == 1

        message_response = client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={"text": "Что проверить?", "expected_revision": 2},
        )
        assert message_response.status_code == 200
        message = message_response.json()
        assert message["session"]["revision"] == 2
        assert message["session"]["active_draft"] == draft
        assert message["sources"] != message["session"]["sources"]

        submit_response = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/{draft['draft_id']}/submit",
            json={"revision": 2, "confirmed": True},
        )
        assert submit_response.status_code == 200, submit_response.text
        submitted = submit_response.json()
        assert submitted["ticket_number"] == "TKT-0001"
        assert datetime.fromisoformat(submitted["submitted_at"]).utcoffset() is not None
        assert submitted["session"]["state"] == "SUBMITTED"
        assert submitted["session"]["revision"] == 2
        assert submitted["session"]["ticket_number"] == "TKT-0001"

        assert len(harness.tickets.submissions) == 1
        payload = harness.tickets.submissions[0]
        assert payload == {
            "vehicle_id": "V-1",
            "session_id": "S-ANOMALY",
            "anomaly_type": "F08",
            "conclusion": draft["conclusion"],
            "urgency": "medium",
            "operations": draft["operations"],
            "spare_parts": [],
            "references": [
                {
                    "manual": source["document"],
                    "pdf_page": source["page"],
                }
                for source in draft["references"]
            ],
        }

        repeated = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/{draft['draft_id']}/submit",
            json={"revision": 2, "confirmed": True},
        )
        assert repeated.status_code == 409
        assert repeated.json()["error"]["code"] == "TICKET_ALREADY_SUBMITTED"
        assert len(harness.tickets.submissions) == 1


def test_same_check_is_idempotent_and_preserves_draft(harness):
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        diagnose(client, conversation_id)
        draft = create_draft(client, conversation_id)
        ml_calls = len(harness.ml.calls)
        retrieval_calls = len(harness.retrieval.requests)
        agent_calls = harness.agent.diagnostic_calls

        response = client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )
        assert response.status_code == 200
        assert response.json() == draft["session"]
        assert len(harness.ml.calls) == ml_calls
        assert len(harness.retrieval.requests) == retrieval_calls
        assert harness.agent.diagnostic_calls == agent_calls


def test_confirmation_and_uniform_errors(harness):
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        diagnose(client, conversation_id)
        draft = create_draft(client, conversation_id)["draft"]

        unconfirmed = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/{draft['draft_id']}/submit",
            json={"revision": 2, "confirmed": False},
        )
        assert unconfirmed.status_code == 400
        assert unconfirmed.json()["error"]["code"] == "CONFIRMATION_REQUIRED"
        assert unconfirmed.json()["error"]["retryable"] is False
        assert harness.tickets.submissions == []

        missing = client.get("/api/conversations/unknown")
        assert missing.status_code == 404
        assert set(missing.json()["error"]) == {
            "code",
            "message",
            "retryable",
            "details",
        }


def test_legacy_ticket_fields_are_rejected(harness):
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": 0, "works": ["legacy"]},
        )
        assert response.status_code == 418
        assert response.json()["error"]["code"] == "LEGACY_FIELDS_UNSUPPORTED"


def test_real_vehicle_repository_exposes_contract(harness):
    harness.service._vehicles = JsonVehicleRepository(Path("data/vehicles.json"))
    with harness.client() as client:
        response = client.get("/api/vehicles")
        assert response.status_code == 200
        vehicles = response.json()
        assert len(vehicles) == 50
        vehicle = next(item for item in vehicles if item["vehicle_id"] == "M333YK47")
        assert vehicle["engine_model"] == "ЯМЗ-236М2"
        assert {check["session_id"] for check in vehicle["checks"]} == {
            "S-0004",
            "S-0005",
            "S-0006",
        }
