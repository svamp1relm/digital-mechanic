import json
from collections import Counter

import httpx
import pytest

import backend.adapters
from backend.adapters import HttpMLAdapter
from backend.errors import AppError
from backend.models import Diagnostic
from backend.policy import DiagnosticPolicy, DiagnosticSearchPolicy
from backend.retrieval import IndexedRAGAdapter
from tests.support.doubles import FakeAgent
from tests.support.factories import ANOMALY_CHECK
from tests.support.harness import build_harness, create_conversation
from tests.support.real_services import (
    REAL_DATA_PATH,
    REAL_INDEX_PATH,
    install_real_stub_transport,
)


def install_ml_fault_transport(monkeypatch, fault: str) -> None:
    real_async_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        if fault == "timeout":
            raise httpx.ReadTimeout("injected timeout", request=request)
        if fault == "unavailable":
            raise httpx.ConnectError("injected outage", request=request)
        return httpx.Response(200, content=b"{not-json", request=request)

    transport = httpx.MockTransport(handler)

    def client_factory(*args, **kwargs):
        if kwargs.get("transport") is None:
            kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(backend.adapters.httpx, "AsyncClient", client_factory)


@pytest.mark.anyio
async def test_all_195_real_stub_checks_match_data_and_diagnostic_policy(monkeypatch):
    install_real_stub_transport(monkeypatch)
    adapter = HttpMLAdapter("http://mock-ml.test")
    policy = DiagnosticPolicy(confidence_low_threshold=0.50)
    data = json.loads(REAL_DATA_PATH.read_text(encoding="utf-8"))
    states = Counter()
    check_count = 0

    assert len(data["vehicles"]) == 50
    for vehicle in data["vehicles"]:
        assert 3 <= len(vehicle["sessions"]) <= 5
        for session in vehicle["sessions"]:
            diagnostic = await adapter.diagnose(
                vehicle["vehicle_id"],
                session["session_id"],
            )
            expected = {
                field: session[field] for field in Diagnostic.model_fields
            }
            assert diagnostic.model_dump() == expected
            decision = policy.evaluate(diagnostic)
            states[decision.state] += 1
            if diagnostic.signal_quality == "bad" or diagnostic.status == "check_failed":
                assert decision.state == "RETRY_REQUIRED"
            elif diagnostic.status == "normal":
                assert decision.state == "NORMAL"
            elif diagnostic.confidence is None or diagnostic.confidence < 0.50:
                assert decision.state == "ANOMALY_UNCONFIRMED"
            else:
                assert decision.state == "EVIDENCE_MISSING"
                assert decision.requires_evidence
            check_count += 1

    assert check_count == 195
    assert sum(states.values()) == 195
    assert states["NORMAL"] == 111
    assert states["RETRY_REQUIRED"] == 15


@pytest.mark.anyio
async def test_real_yamz_valve_anomaly_finds_available_valve_procedure(monkeypatch):
    if not (REAL_INDEX_PATH / "manifest.json").is_file():
        pytest.skip("Для проверки реального отклонения нужен собранный rag/.index")
    install_real_stub_transport(monkeypatch)
    diagnostic = await HttpMLAdapter("http://mock-ml.test").diagnose(
        "B418HK98",
        "S-0008",
    )
    retrieval = IndexedRAGAdapter(REAL_INDEX_PATH)
    responses = [
        await retrieval.search(
            query,
            "ЯМЗ-236М2",
            diagnostic.vehicle_id,
            diagnostic.session_id,
        )
        for query in DiagnosticSearchPolicy.queries(diagnostic, "ЯМЗ-236М2")
    ]

    assert diagnostic.anomaly_type == "F01"
    assert any(response.hits for response in responses), (
        "Все штатные запросы вернули no_candidates, хотя в разрешённых PDF "
        "есть процедуры регулировки клапанов на страницах 269–271"
    )


@pytest.mark.anyio
async def test_real_yamz_belt_anomaly_finds_available_belt_procedure(monkeypatch):
    if not (REAL_INDEX_PATH / "manifest.json").is_file():
        pytest.skip("Для проверки реального отклонения нужен собранный rag/.index")
    install_real_stub_transport(monkeypatch)
    diagnostic = await HttpMLAdapter("http://mock-ml.test").diagnose(
        "O710HH78",
        "S-0015",
    )
    retrieval = IndexedRAGAdapter(REAL_INDEX_PATH)
    responses = [
        await retrieval.search(
            query,
            "ЯМЗ-236М2",
            diagnostic.vehicle_id,
            diagnostic.session_id,
        )
        for query in DiagnosticSearchPolicy.queries(diagnostic, "ЯМЗ-236М2")
    ]

    assert diagnostic.anomaly_type == "F04"
    returned_pages = {
        (hit.document, hit.page)
        for response in responses
        for hit in response.hits
    }
    expected_pages = {
        ("236-3902150-Б РЭ", 28),
        ("236-3902150-Б РЭ", 30),
        ("236-3902150-Б РЭ", 140),
        ("236-3902150-Б РЭ", 156),
        ("236.01.01 РК", 259),
        ("236.01.01 РК", 260),
    }
    assert returned_pages & expected_pages, (
        f"Нет страниц с процедурами ремённого привода: {sorted(returned_pages)}"
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("fault", "status_code", "code"),
    [
        ("timeout", 504, "ML_TIMEOUT"),
        ("unavailable", 503, "ML_UNAVAILABLE"),
        ("bad_json", 502, "ML_BAD_RESPONSE"),
    ],
)
async def test_ml_fault_injection_leaves_http_session_without_diagnosis(
    monkeypatch,
    fault,
    status_code,
    code,
):
    install_ml_fault_transport(monkeypatch, fault)
    harness = build_harness(ml=HttpMLAdapter("http://mock-ml.test"))
    async with harness.http_client() as client:
        conversation = await create_conversation(client)
        response = await client.post(
            f"/api/conversations/{conversation['conversation_id']}/diagnostics",
            json={"session_id": ANOMALY_CHECK, "expected_revision": 0},
        )

        assert response.status_code == status_code
        assert response.json()["error"]["code"] == code
        snapshot_response = await client.get(
            f"/api/conversations/{conversation['conversation_id']}"
        )
        snapshot = snapshot_response.json()
        assert snapshot["state"] == "NO_CHECK"
        assert snapshot["revision"] == 0
        assert snapshot["session_id"] is None
        assert snapshot["diagnostic"] is None
        assert snapshot["sources"] == []
        assert snapshot["can_create_draft"] is False

    assert harness.retrieval.calls == []
    assert harness.agent.diagnostic_calls == []
    assert harness.tickets.submissions == []


class FailingRetrieval:
    index_build_id = "fault-index"

    def __init__(self) -> None:
        self.calls = 0

    async def search(self, *args, **kwargs):
        self.calls += 1
        raise AppError(
            503,
            "RAG_UNAVAILABLE",
            "Инжектированный отказ индекса.",
            retryable=True,
        )


class FailingAgent(FakeAgent):
    async def diagnose(self, diagnostic, retrieval):
        self.diagnostic_calls.append(diagnostic)
        raise AppError(504, "LLM_TIMEOUT", "Инжектированный таймаут.", retryable=True)


@pytest.mark.anyio
async def test_rag_fault_injection_does_not_call_agent_or_change_session():
    retrieval = FailingRetrieval()
    harness = build_harness(retrieval=retrieval)
    async with harness.http_client() as client:
        conversation = await create_conversation(client)
        response = await client.post(
            f"/api/conversations/{conversation['conversation_id']}/diagnostics",
            json={"session_id": ANOMALY_CHECK, "expected_revision": 0},
        )

        assert response.status_code == 503
        assert response.json()["error"]["code"] == "RAG_UNAVAILABLE"
        snapshot = (
            await client.get(f"/api/conversations/{conversation['conversation_id']}")
        ).json()
        assert snapshot["state"] == "NO_CHECK"
        assert snapshot["diagnostic"] is None
        assert snapshot["revision"] == 0

    assert retrieval.calls == 1
    assert harness.agent.diagnostic_calls == []
    assert harness.tickets.submissions == []


@pytest.mark.anyio
async def test_agent_fault_injection_does_not_commit_real_ml_result():
    agent = FailingAgent()
    harness = build_harness(agent=agent)
    async with harness.http_client() as client:
        conversation = await create_conversation(client)
        response = await client.post(
            f"/api/conversations/{conversation['conversation_id']}/diagnostics",
            json={"session_id": ANOMALY_CHECK, "expected_revision": 0},
        )

        assert response.status_code == 504
        assert response.json()["error"]["code"] == "LLM_TIMEOUT"
        snapshot = (
            await client.get(f"/api/conversations/{conversation['conversation_id']}")
        ).json()
        assert snapshot["state"] == "NO_CHECK"
        assert snapshot["diagnostic"] is None
        assert snapshot["revision"] == 0
        assert snapshot["active_draft"] is None

    assert len(agent.diagnostic_calls) == 1
    assert harness.tickets.submissions == []
