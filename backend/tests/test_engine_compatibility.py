import json
from pathlib import Path

from backend.adapters import InMemoryVehicleRepository, JsonVehicleRepository
from backend.models import Diagnostic
from backend.tests.conftest import build_harness
from backend.tests.factories import make_diagnostic, make_vehicle
from backend.tests.test_api_flow import create_conversation, diagnose


def assert_incompatible_result(harness, snapshot):
    assert snapshot["state"] == "ANOMALY_UNCONFIRMED"
    assert snapshot["revision"] == 1
    assert snapshot["diagnostic"]["anomaly_type"] == "F08"
    assert snapshot["decision_reasons"] == [
        "ml_engine_incompatible",
        "ticket_forbidden",
    ]
    assert "не является диагнозом" in snapshot["explanation"]
    assert "бензиновым двигателем" in snapshot["explanation"]
    assert "F13" not in snapshot["explanation"]
    assert snapshot["sources"] == []
    assert snapshot["can_create_draft"] is False
    assert snapshot["active_draft"] is None
    assert harness.retrieval.requests == []
    assert harness.agent.diagnostic_calls == 0
    assert harness.tickets.submissions == []


def test_f08_on_gasoline_engine_stops_before_retrieval_regardless_of_confidence():
    vehicle = make_vehicle().model_copy(update={"fuel": "бензин"})
    harness = build_harness(
        diagnostics=(make_diagnostic(confidence=0.99, anomaly_score=0.99),),
        vehicles=InMemoryVehicleRepository((vehicle,)),
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        snapshot = diagnose(client, conversation_id)
        response = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": snapshot["revision"]},
        )

    assert_incompatible_result(harness, snapshot)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "INVALID_STATE"


def test_real_y652ck98_s0132_does_not_use_rag_llm_or_toir():
    root = Path(__file__).resolve().parents[2]
    data = json.loads((root / "data" / "vehicles.json").read_text(encoding="utf-8"))
    raw_vehicle = next(item for item in data["vehicles"] if item["vehicle_id"] == "Y652CK98")
    raw_session = next(item for item in raw_vehicle["sessions"] if item["session_id"] == "S-0132")
    diagnostic = Diagnostic.model_validate(
        {field: raw_session[field] for field in Diagnostic.model_fields}
    )
    harness = build_harness(
        diagnostics=(diagnostic,),
        vehicles=JsonVehicleRepository(root / "data" / "vehicles.json"),
    )

    with harness.client() as client:
        created = client.post("/api/conversations", json={"vehicle_id": "Y652CK98"})
        conversation_id = created.json()["conversation_id"]
        snapshot = diagnose(client, conversation_id, "S-0132")

    assert raw_vehicle["fuel"] == "бензин"
    assert diagnostic.anomaly_type == "F08"
    assert snapshot["vehicle"]["fuel"] == "бензин"
    assert_incompatible_result(harness, snapshot)


def test_f08_on_diesel_engine_keeps_normal_evidence_flow():
    harness = build_harness()

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        snapshot = diagnose(client, conversation_id)

    assert snapshot["state"] == "EVIDENCE_READY"
    assert snapshot["decision_reasons"] != [
        "ml_engine_incompatible",
        "ticket_forbidden",
    ]
    assert len(harness.retrieval.requests) == 3
    assert harness.agent.diagnostic_calls == 1
