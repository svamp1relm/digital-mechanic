import itertools

import httpx
import pytest

from agent.models import (
    AgentResult,
    ApplicabilityAssessment,
    DiagnosticInput,
    EvidenceItem,
    RetrievalResponse,
    SourceRef,
)
from backend.adapters import HttpMLAdapter, HttpTicketGateway, JsonVehicleRepository
from backend.api import create_app
from backend.application import ApplicationService
from backend.retrieval import IndexedRAGAdapter
from stubs.mock_toir import app as real_toir_app
from tests.support.real_services import (
    REAL_DATA_PATH,
    REAL_INDEX_PATH,
    install_real_stub_transport,
)

VEHICLE_ID = "M333YK47"
SESSION_ID = "S-0005"
ENGINE_MODEL = "ЯМЗ-236М2"


def source(hit, quote: str) -> SourceRef:
    return SourceRef(
        document=hit.document,
        page=hit.page,
        chunk_id=hit.chunk_id,
        quote=quote,
    )


def applicable_result(
    *,
    node: str,
    conclusion: str,
    procedure: str,
    work: str,
    procedure_source: SourceRef,
    work_source: SourceRef,
) -> AgentResult:
    return AgentResult(
        outcome="answer",
        verdict="applicable",
        answer="Отклонение топливоподачи требует проверки по применимому руководству.",
        applicability=ApplicabilityAssessment(
            node=node,
            symptom="Жёсткая работа с резким стуком и дымным выхлопом",
            action=procedure,
            engine_model=ENGINE_MODEL,
            direct_procedure=True,
            sources=(procedure_source, work_source),
        ),
        conclusion=conclusion,
        procedure=procedure,
        works=(work,),
        parts=(),
        evidence=(
            EvidenceItem(
                kind="conclusion",
                subject=conclusion,
                sources=(procedure_source,),
            ),
            EvidenceItem(
                kind="procedure",
                subject=procedure,
                sources=(procedure_source,),
            ),
            EvidenceItem(kind="work", subject=work, sources=(work_source,)),
        ),
        sources=(procedure_source, work_source),
    )


class TimingMarkAgent:
    def __init__(self) -> None:
        self.last_retrieval: RetrievalResponse | None = None

    async def diagnose(
        self,
        diagnostic: DiagnosticInput,
        retrieval: RetrievalResponse,
    ) -> AgentResult:
        self.last_retrieval = retrieval
        primary = next(
            (
                hit
                for hit in retrieval.hits
                if hit.context_for is None
                and hit.document == "236.01.01 РК"
                and "5.12.1" in hit.text
                and "регулировка угла" in hit.text
            ),
            None,
        )
        if primary is None:
            return AgentResult(
                outcome="insufficient_evidence",
                verdict="not_found",
                answer="Процедура регулировки угла по установочным меткам не найдена.",
            )
        procedure_source = source(
            primary,
            "5.12.1 Установка топливного насоса на двигатель и регулировка угла",
        )
        work_source = source(
            primary,
            "метка Е на муфте\nдолжна находиться в зоне указателя начала подачи топлива",
        )
        conclusion = (
            "Возможно нарушение установки угла опережения впрыска; "
            "требуется проверка по установочным меткам."
        )
        procedure = "Проверить и отрегулировать угол опережения впрыска по установочным меткам."
        work = "Проверить положение метки Е на муфте относительно указателя начала подачи топлива."
        return applicable_result(
            node="Угол опережения впрыска и установочные метки топливного насоса",
            conclusion=conclusion,
            procedure=procedure,
            work=work,
            procedure_source=procedure_source,
            work_source=work_source,
        )


class OtherFuelProcedureAgent:
    async def diagnose(
        self,
        diagnostic: DiagnosticInput,
        retrieval: RetrievalResponse,
    ) -> AgentResult:
        hit = next(
            hit
            for hit in retrieval.hits
            if "Перед установкой форсунок в стаканы головок цилиндров" in hit.text
        )
        procedure_source = source(
            hit,
            "Перед установкой форсунок в стаканы головок цилиндров",
        )
        work_source = source(
            hit,
            "на каждый корпус распылителя должно быть установлено по одной уплотнительной\nшайбе",
        )
        conclusion = "Возможно нарушение работы форсунок; требуется проверка по руководству."
        procedure = "Проверить форсунки перед установкой по руководству."
        work = "Проверить уплотнительные шайбы корпусов распылителей форсунок."
        return applicable_result(
            node="Топливные форсунки",
            conclusion=conclusion,
            procedure=procedure,
            work=work,
            procedure_source=procedure_source,
            work_source=work_source,
        )


@pytest.fixture
def real_service(monkeypatch):
    if not (REAL_INDEX_PATH / "manifest.json").is_file():
        pytest.skip("Для сквозной проверки нужен собранный rag/.index")
    install_real_stub_transport(monkeypatch)
    monkeypatch.setattr(real_toir_app, "TICKETS", [])
    monkeypatch.setattr(real_toir_app, "_counter", itertools.count(1))

    def build(agent) -> ApplicationService:
        return ApplicationService(
            vehicles=JsonVehicleRepository(REAL_DATA_PATH),
            ml=HttpMLAdapter("http://mock-ml.test"),
            retrieval=IndexedRAGAdapter(REAL_INDEX_PATH),
            agent=agent,
            tickets=HttpTicketGateway("http://mock-toir.test"),
        )

    return build


async def diagnosed_session(client) -> tuple[str, dict]:
    created = await client.post("/api/conversations", json={"vehicle_id": VEHICLE_ID})
    assert created.status_code == 201, created.text
    conversation_id = created.json()["conversation_id"]
    response = await client.post(
        f"/api/conversations/{conversation_id}/diagnostics",
        json={"session_id": SESSION_ID, "expected_revision": 0},
    )
    assert response.status_code == 200, response.text
    snapshot = response.json()
    assert snapshot["vehicle"]["engine_model"] == ENGINE_MODEL
    assert snapshot["session_id"] == SESSION_ID
    assert snapshot["diagnostic"]["status"] == "anomaly"
    assert snapshot["diagnostic"]["anomaly_type"] == "F08"
    assert snapshot["state"] == "EVIDENCE_READY", snapshot["decision_reasons"]
    return conversation_id, snapshot


@pytest.mark.anyio
async def test_real_mismatch_creates_and_submits_timing_mark_ticket_once(
    real_service,
):
    agent = TimingMarkAgent()
    service = real_service(agent)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service)),
        base_url="http://backend.test",
    ) as client:
        conversation_id, diagnosis = await diagnosed_session(client)
        assert agent.last_retrieval is not None
        assert any(
            hit.document == "236.01.01 РК"
            and hit.page == 255
            and hit.context_for is None
            and "5.12.1" in hit.text
            for hit in agent.last_retrieval.hits
        )

        inspected = await client.post(
            f"/api/conversations/{conversation_id}/inspection-result",
            json={"result": "mismatch", "expected_revision": diagnosis["revision"]},
        )
        assert inspected.status_code == 200, inspected.text
        assert inspected.json()["inspection_result"] == "mismatch"
        assert inspected.json()["revision"] == diagnosis["revision"]
        restored = await client.get(f"/api/conversations/{conversation_id}")
        assert restored.json()["inspection_result"] == "mismatch"
        assert restored.json()["diagnostic"]["status"] == "anomaly"
        assert restored.json()["diagnostic"]["anomaly_type"] == "F08"
        assert real_toir_app.TICKETS == []

        drafted = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": diagnosis["revision"]},
        )
        assert drafted.status_code == 201, drafted.text
        draft = drafted.json()["draft"]
        assert draft["session_id"] == SESSION_ID
        assert draft["anomaly_type"] == "F08"
        assert any("метк" in operation.casefold() for operation in draft["operations"])
        assert "опережен" in draft["conclusion"].casefold()
        references = {
            (reference["document"], reference["page"])
            for reference in draft["references"]
        }
        assert references == {("236.01.01 РК", 255)}
        primary_quote = next(
            reference["quote"]
            for reference in draft["references"]
            if reference["page"] == 255
        )
        assert "5.12.1" in primary_quote
        assert real_toir_app.TICKETS == []

        unconfirmed = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/{draft['draft_id']}/submit",
            json={"revision": draft["revision"], "confirmed": False},
        )
        assert unconfirmed.status_code == 400
        assert unconfirmed.json()["error"]["code"] == "CONFIRMATION_REQUIRED"
        assert real_toir_app.TICKETS == []

        submitted = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/{draft['draft_id']}/submit",
            json={"revision": draft["revision"], "confirmed": True},
        )
        assert submitted.status_code == 200, submitted.text
        assert submitted.json()["session"]["inspection_result"] == "mismatch"
        assert len(real_toir_app.TICKETS) == 1
        external = real_toir_app.TICKETS[0]
        assert external["vehicle_id"] == VEHICLE_ID
        assert external["session_id"] == SESSION_ID
        assert external["operations"] == draft["operations"]
        assert {
            (reference["manual"], reference["pdf_page"])
            for reference in external["references"]
        } == references

        repeated = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/{draft['draft_id']}/submit",
            json={"revision": draft["revision"], "confirmed": True},
        )
        assert repeated.status_code == 409
        assert repeated.json()["error"]["code"] == "TICKET_ALREADY_SUBMITTED"
        assert len(real_toir_app.TICKETS) == 1


@pytest.mark.anyio
async def test_real_matches_blocks_only_timing_mark_ticket(real_service):
    service = real_service(TimingMarkAgent())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service)),
        base_url="http://backend.test",
    ) as client:
        conversation_id, diagnosis = await diagnosed_session(client)
        inspected = await client.post(
            f"/api/conversations/{conversation_id}/inspection-result",
            json={"result": "matches", "expected_revision": diagnosis["revision"]},
        )
        assert inspected.status_code == 200, inspected.text
        snapshot = inspected.json()
        assert snapshot["inspection_result"] == "matches"
        assert snapshot["state"] == "EVIDENCE_READY", snapshot
        assert snapshot["state"] != "NORMAL"
        assert snapshot["diagnostic"]["status"] == "anomaly"
        assert snapshot["diagnostic"]["anomaly_type"] == "F08"
        assert snapshot["can_create_draft"] is False
        restored = await client.get(f"/api/conversations/{conversation_id}")
        assert restored.json()["inspection_result"] == "matches"
        assert restored.json()["can_create_draft"] is False

        drafted = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": diagnosis["revision"]},
        )
        assert drafted.status_code == 409
        assert drafted.json()["error"]["code"] == "INVALID_STATE"
        assert real_toir_app.TICKETS == []

    other_service = real_service(OtherFuelProcedureAgent())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(other_service)),
        base_url="http://backend.test",
    ) as client:
        conversation_id, diagnosis = await diagnosed_session(client)
        inspected = await client.post(
            f"/api/conversations/{conversation_id}/inspection-result",
            json={"result": "matches", "expected_revision": diagnosis["revision"]},
        )
        assert inspected.status_code == 200, inspected.text
        assert inspected.json()["can_create_draft"] is True
        drafted = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": diagnosis["revision"]},
        )
        assert drafted.status_code == 201, drafted.text
        assert drafted.json()["draft"]["operations"] == [
            "Проверить уплотнительные шайбы корпусов распылителей форсунок."
        ]
        assert real_toir_app.TICKETS == []
