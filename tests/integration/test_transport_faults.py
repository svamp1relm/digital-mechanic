import json

import httpx
import pytest

import backend.adapters
from backend.adapters import HttpMLAdapter, HttpTicketGateway
from backend.errors import AppError
from tests.support.doubles import FakeTickets
from tests.support.factories import (
    ANOMALY_CHECK,
    VEHICLE_ID,
    make_diagnostic,
)
from tests.support.harness import build_harness, prepare_draft


def install_transport(monkeypatch, handler) -> None:
    real_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handler)

    def client_factory(*args, **kwargs):
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(backend.adapters.httpx, "AsyncClient", client_factory)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("fault", "status_code", "code"),
    [
        ("timeout", 504, "ML_TIMEOUT"),
        ("unavailable", 503, "ML_UNAVAILABLE"),
        ("bad_json", 502, "ML_BAD_RESPONSE"),
    ],
)
async def test_ml_transport_faults_have_stable_errors(
    monkeypatch,
    fault,
    status_code,
    code,
):
    def handler(request: httpx.Request) -> httpx.Response:
        if fault == "timeout":
            raise httpx.ReadTimeout("injected timeout", request=request)
        if fault == "unavailable":
            raise httpx.ConnectError("injected outage", request=request)
        return httpx.Response(200, content=b"{not-json", request=request)

    install_transport(monkeypatch, handler)
    adapter = HttpMLAdapter("http://mock-ml.test")
    with pytest.raises(AppError) as error:
        await adapter.diagnose(VEHICLE_ID, ANOMALY_CHECK)
    assert error.value.status_code == status_code
    assert error.value.code == code


@pytest.mark.anyio
async def test_ml_transport_receives_only_external_identifiers(monkeypatch):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            json=make_diagnostic().model_dump(mode="json"),
            request=request,
        )

    install_transport(monkeypatch, handler)
    result = await HttpMLAdapter("http://mock-ml.test").diagnose(
        VEHICLE_ID,
        ANOMALY_CHECK,
    )
    assert result == make_diagnostic()
    assert requests == [
        {"vehicle_id": VEHICLE_ID, "session_id": ANOMALY_CHECK}
    ]
    assert "audio" not in requests[0]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("fault", "status_code", "code"),
    [
        ("timeout", 504, "TOIR_TIMEOUT"),
        ("unavailable", 503, "TOIR_UNAVAILABLE"),
        ("bad_json", 502, "TOIR_BAD_RESPONSE"),
    ],
)
async def test_toir_transport_faults_do_not_create_ticket_number(
    monkeypatch,
    fault,
    status_code,
    code,
):
    def handler(request: httpx.Request) -> httpx.Response:
        if fault == "timeout":
            raise httpx.ReadTimeout("injected timeout", request=request)
        if fault == "unavailable":
            raise httpx.ConnectError("injected outage", request=request)
        return httpx.Response(201, content=b"not-json", request=request)

    install_transport(monkeypatch, handler)
    gateway = HttpTicketGateway("http://mock-toir.test")
    with pytest.raises(AppError) as error:
        await gateway.submit({"vehicle_id": VEHICLE_ID})
    assert error.value.status_code == status_code
    assert error.value.code == code


@pytest.mark.anyio
@pytest.mark.parametrize("status_code", [400, 404])
async def test_toir_explicit_rejection_is_not_an_unknown_outcome(monkeypatch, status_code):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json={"detail": "rejected"}, request=request)

    install_transport(monkeypatch, handler)
    gateway = HttpTicketGateway("http://mock-toir.test")

    with pytest.raises(AppError) as error:
        await gateway.submit({"vehicle_id": VEHICLE_ID})

    assert error.value.status_code == 422
    assert error.value.code == "TOIR_REJECTED"
    assert error.value.retryable is False


@pytest.mark.anyio
async def test_toir_transport_accepts_only_confirmed_creation(monkeypatch):
    payloads = []

    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return httpx.Response(
            201,
            json={"ticket_id": "TKT-0042", "status": "created"},
            request=request,
        )

    install_transport(monkeypatch, handler)
    result = await HttpTicketGateway("http://mock-toir.test").submit(
        {"vehicle_id": VEHICLE_ID, "spare_parts": []}
    )
    assert result.ticket_id == "TKT-0042"
    assert result.status == "created"
    assert payloads == [{"vehicle_id": VEHICLE_ID, "spare_parts": []}]


@pytest.mark.anyio
async def test_unknown_submit_outcome_requires_snapshot_and_has_no_auto_retry():
    tickets = FakeTickets(
        error=AppError(
            504,
            "TOIR_TIMEOUT",
            "Исход отправки неизвестен.",
            retryable=True,
        )
    )
    harness = build_harness(tickets=tickets)
    async with harness.http_client() as client:
        conversation_id, _, draft_response = await prepare_draft(client)
        draft = draft_response["draft"]
        response = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/{draft['draft_id']}/submit",
            json={"revision": draft["revision"], "confirmed": True},
        )
        assert response.status_code == 504
        assert response.json()["error"]["code"] == "TOIR_TIMEOUT"

        snapshot_response = await client.get(f"/api/conversations/{conversation_id}")
        assert snapshot_response.status_code == 200
        snapshot = snapshot_response.json()
        assert snapshot["state"] == "DRAFT_READY"
        assert snapshot["revision"] == draft["revision"]
        assert snapshot["active_draft"] == draft
        assert snapshot["ticket_number"] is None
        assert len(tickets.submissions) == 1
