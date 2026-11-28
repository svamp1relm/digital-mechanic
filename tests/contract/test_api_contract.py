import pytest
from fastapi.testclient import TestClient


MODEL_FIELDS = {
    "CheckRef": {"session_id", "checked_at"},
    "Vehicle": {"vehicle_id", "label", "model", "engine_model", "fuel", "checks"},
    "DiagnosticView": {
        "status",
        "anomaly_type",
        "anomaly_title",
        "anomaly_score",
        "confidence",
        "signal_quality",
        "description",
        "model_version",
    },
    "SourceRef": {"document", "page", "chunk_id", "quote"},
    "TicketDraftView": {
        "draft_id",
        "revision",
        "conversation_id",
        "vehicle",
        "session_id",
        "anomaly_type",
        "anomaly_title",
        "conclusion",
        "proposed_urgency",
        "urgency",
        "urgency_overridden",
        "urgency_reason",
        "operations",
        "spare_parts",
        "references",
    },
    "SessionSnapshot": {
        "conversation_id",
        "vehicle",
        "session_id",
        "state",
        "revision",
        "diagnostic",
        "explanation",
        "sources",
        "decision_reasons",
        "warnings",
        "can_create_draft",
        "active_draft",
        "submit_outcome_unknown",
        "ticket_number",
        "inspection_result",
    },
    "MessageResponse": {"message_id", "answer", "sources", "session"},
    "DraftResponse": {"draft", "session"},
    "SubmitResponse": {"ticket_number", "submitted_at", "session"},
}

REQUEST_SCHEMAS = {
    "CreateConversationRequest": {"vehicle_id"},
    "DiagnosticRequest": {"session_id", "expected_revision"},
    "MessageRequest": {"text", "expected_revision"},
    "CreateDraftRequest": {"expected_revision"},
    "InspectionResultRequest": {"result", "expected_revision"},
    "UpdateUrgencyRequest": {"urgency", "expected_revision"},
    "SubmitRequest": {"revision", "confirmed"},
}


def test_openapi_exposes_all_g1_operations(harness):
    paths = harness.app.openapi()["paths"]
    expected = {
        "/api/vehicles": {"get"},
        "/api/conversations": {"post"},
        "/api/conversations/{conversation_id}": {"get"},
        "/api/conversations/{conversation_id}/diagnostics": {"post"},
        "/api/conversations/{conversation_id}/messages": {"post"},
        "/api/conversations/{conversation_id}/inspection-result": {"post"},
        "/api/conversations/{conversation_id}/ticket-drafts": {"post"},
        "/api/conversations/{conversation_id}/ticket-drafts/{draft_id}/urgency": {
            "post"
        },
        "/api/conversations/{conversation_id}/ticket-drafts/{draft_id}/submit": {
            "post"
        },
    }
    for path, methods in expected.items():
        assert path in paths
        assert methods <= set(paths[path])


@pytest.mark.parametrize("model_name", sorted(MODEL_FIELDS))
def test_response_models_match_updated_contract(harness, model_name):
    schema = harness.app.openapi()["components"]["schemas"][model_name]
    assert set(schema["properties"]) == MODEL_FIELDS[model_name]
    assert schema.get("additionalProperties") is False


@pytest.mark.parametrize(("model_name", "fields"), sorted(REQUEST_SCHEMAS.items()))
def test_request_models_require_only_current_fields(harness, model_name, fields):
    schema = harness.app.openapi()["components"]["schemas"][model_name]
    assert set(schema["properties"]) == fields
    assert set(schema["required"]) == fields
    assert schema.get("additionalProperties") is False


def test_draft_and_submit_do_not_reintroduce_legacy_ticket_fields(harness):
    schemas = harness.app.openapi()["components"]["schemas"]
    legacy_fields = {
        "fault_id",
        "diagnosis",
        "priority",
        "works",
        "parts",
        "source_pages",
    }
    for model_name in ("TicketDraftView", "CreateDraftRequest", "SubmitRequest"):
        assert legacy_fields.isdisjoint(schemas[model_name]["properties"])


@pytest.mark.parametrize(
    ("method", "path", "kwargs", "status_code", "code"),
    [
        ("get", "/api/conversations/unknown", {}, 404, "SESSION_NOT_FOUND"),
        (
            "post",
            "/api/conversations",
            {"content": b"{not-json", "headers": {"content-type": "application/json"}},
            400,
            "VALIDATION_ERROR",
        ),
        (
            "post",
            "/api/conversations/unknown/messages",
            {"json": {"text": "   ", "expected_revision": 0}},
            400,
            "VALIDATION_ERROR",
        ),
    ],
)
def test_errors_have_uniform_safe_envelope(
    harness,
    method,
    path,
    kwargs,
    status_code,
    code,
):
    with TestClient(harness.app) as client:
        response = getattr(client, method)(path, **kwargs)
    assert response.status_code == status_code
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "retryable", "details"}
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str)
    assert isinstance(body["error"]["retryable"], bool)
    serialized = response.text.lower()
    assert "traceback" not in serialized
    assert "api_key" not in serialized
    assert "authorization" not in serialized
