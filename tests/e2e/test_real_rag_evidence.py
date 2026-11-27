import httpx
import pytest

from agent.models import AgentResult, ApplicabilityAssessment, EvidenceItem, SourceRef
from backend.adapters import (
    HttpMLAdapter,
    HttpTicketGateway,
    JsonVehicleRepository,
)
from backend.api import create_app
from backend.application import ApplicationService
from backend.errors import AppError
from backend.evidence import EvidenceValidator
from backend.retrieval import IndexedRAGAdapter
from rag.golden import load_golden_set
from rag.models import normalize_quote
from rag.service import IndexedRAGService
from tests.support.doubles import FakeTickets
from tests.support.real_services import (
    REAL_DATA_PATH,
    REAL_INDEX_PATH,
    DeterministicAgent,
    install_real_stub_transport,
)

VEHICLE_ID = "M333YK47"
SESSION_ID = "S-0005"


@pytest.fixture(scope="module")
def real_index_path():
    if not (REAL_INDEX_PATH / "manifest.json").is_file():
        pytest.skip("Для сквозной проверки нужен собранный rag/.index")
    return REAL_INDEX_PATH


def build_real_service(index_path, agent, tickets) -> ApplicationService:
    return ApplicationService(
        vehicles=JsonVehicleRepository(REAL_DATA_PATH),
        ml=HttpMLAdapter("http://mock-ml.test"),
        retrieval=IndexedRAGAdapter(index_path),
        agent=agent,
        tickets=tickets,
    )


async def create_real_conversation(client) -> str:
    response = await client.post(
        "/api/conversations",
        json={"vehicle_id": VEHICLE_ID},
    )
    assert response.status_code == 201, response.text
    return response.json()["conversation_id"]


async def request_real_diagnosis(client, conversation_id: str):
    return await client.post(
        f"/api/conversations/{conversation_id}/diagnostics",
        json={"session_id": SESSION_ID, "expected_revision": 0},
    )


@pytest.mark.anyio
async def test_real_ml_pdf_rag_and_toir_flow_uses_deterministic_agent(
    monkeypatch,
    real_index_path,
):
    install_real_stub_transport(monkeypatch)
    agent = DeterministicAgent()
    service = build_real_service(
        real_index_path,
        agent,
        HttpTicketGateway("http://mock-toir.test"),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service)),
        base_url="http://backend.test",
    ) as client:
        conversation_id = await create_real_conversation(client)
        diagnosis_response = await request_real_diagnosis(client, conversation_id)
        assert diagnosis_response.status_code == 200, diagnosis_response.text
        diagnosis = diagnosis_response.json()
        assert diagnosis["state"] == "EVIDENCE_READY"
        assert diagnosis["session_id"] == SESSION_ID
        assert diagnosis["diagnostic"]["anomaly_type"] == "F08"
        assert diagnosis["diagnostic"]["anomaly_title"] == "Дизельная топливоподача"
        assert diagnosis["diagnostic"]["signal_quality"] == "good"
        assert diagnosis["diagnostic"]["confidence"] == 0.73
        assert diagnosis["sources"]
        assert all(source["quote"] for source in diagnosis["sources"])

        draft_response = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": diagnosis["revision"]},
        )
        assert draft_response.status_code == 201, draft_response.text
        draft = draft_response.json()["draft"]
        assert draft["session_id"] == SESSION_ID
        assert draft["anomaly_type"] == "F08"
        assert draft["anomaly_title"] == "Дизельная топливоподача"
        assert draft["conclusion"]
        assert draft["urgency"] in {"low", "medium", "high"}
        assert draft["operations"]
        assert draft["spare_parts"] == []
        assert draft["references"] == diagnosis["sources"]
        assert len(agent.diagnostic_calls) == 1

        submit_response = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/{draft['draft_id']}/submit",
            json={"revision": draft["revision"], "confirmed": True},
        )
        assert submit_response.status_code == 200, submit_response.text
        assert submit_response.json()["ticket_number"] == "TKT-0001"
        assert len(agent.diagnostic_calls) == 1


@pytest.mark.anyio
async def test_real_candidate_score_warning_is_visible_in_diagnostic_response(
    monkeypatch,
    real_index_path,
):
    install_real_stub_transport(monkeypatch)
    service = build_real_service(
        real_index_path,
        DeterministicAgent(),
        FakeTickets(),
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service)),
        base_url="http://backend.test",
    ) as client:
        conversation_id = await create_real_conversation(client)
        response = await request_real_diagnosis(client, conversation_id)

        assert response.status_code == 200, response.text
        diagnosis = response.json()
        assert any(
            "0.50" in warning and "не confidence" in warning
            for warning in diagnosis.get("warnings", ())
        )


def mutate_all_sources(result: AgentResult, source: SourceRef) -> AgentResult:
    return result.model_copy(
        update={
            "sources": (source,),
            "evidence": tuple(
                item.model_copy(update={"sources": (source,)})
                for item in result.evidence
            ),
        }
    )


def spoof_result(attack: str):
    def mutate(result: AgentResult, retrieval):
        original = result.sources[0]
        changes = {}
        if attack == "unknown_chunk":
            changes["chunk_id"] = "0" * 64
        elif attack == "document":
            changes["document"] = "536.3902150 РЭ"
        elif attack == "page":
            changes["page"] = original.page + 1
        elif attack == "quote_from_other_chunk":
            other = next(
                hit for hit in retrieval.hits if hit.chunk_id != original.chunk_id
            )
            changes["quote"] = other.text
        else:
            raise AssertionError(attack)
        return mutate_all_sources(result, original.model_copy(update=changes))

    return mutate


@pytest.mark.anyio
@pytest.mark.parametrize(
    "attack",
    ["unknown_chunk", "document", "page", "quote_from_other_chunk"],
)
async def test_spoofed_real_chunk_references_are_rejected_before_ticket(
    monkeypatch,
    real_index_path,
    attack,
):
    install_real_stub_transport(monkeypatch)
    agent = DeterministicAgent(mutate_diagnosis=spoof_result(attack))
    tickets = FakeTickets()
    service = build_real_service(real_index_path, agent, tickets)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service)),
        base_url="http://backend.test",
    ) as client:
        conversation_id = await create_real_conversation(client)
        response = await request_real_diagnosis(client, conversation_id)

        assert response.status_code == 502, response.text
        assert response.json()["error"]["code"] == "LLM_BAD_RESPONSE"
        snapshot = (
            await client.get(f"/api/conversations/{conversation_id}")
        ).json()
        assert snapshot["state"] == "NO_CHECK"
        assert snapshot["diagnostic"] is None
        assert snapshot["active_draft"] is None
        assert snapshot["revision"] == 0

    assert tickets.submissions == []


def non_applicable_result(verdict: str):
    def mutate(result: AgentResult, retrieval):
        return result.model_copy(
            update={
                "verdict": verdict,
                "conclusion": None,
                "procedure": None,
                "works": (),
                "parts": (),
                "evidence": (),
            }
        )

    return mutate


@pytest.mark.anyio
@pytest.mark.parametrize("verdict", ["general_only", "unrelated", "uncertain"])
async def test_high_scoring_real_hit_cannot_override_non_applicable_verdict(
    monkeypatch,
    real_index_path,
    verdict,
):
    install_real_stub_transport(monkeypatch)
    agent = DeterministicAgent(mutate_diagnosis=non_applicable_result(verdict))
    tickets = FakeTickets()
    service = build_real_service(real_index_path, agent, tickets)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service)),
        base_url="http://backend.test",
    ) as client:
        conversation_id = await create_real_conversation(client)
        response = await request_real_diagnosis(client, conversation_id)
        assert response.status_code == 200, response.text
        diagnosis = response.json()
        assert agent.last_retrieval is not None
        assert agent.last_retrieval.hits[0].score >= 0.50
        assert diagnosis["state"] == "EVIDENCE_MISSING"
        assert f"verdict_{verdict}" in diagnosis["decision_reasons"]
        assert diagnosis["can_create_draft"] is False

        draft_response = await client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": diagnosis["revision"]},
        )
        assert draft_response.status_code == 409
        assert draft_response.json()["error"]["code"] == "INVALID_STATE"

    assert tickets.submissions == []


@pytest.mark.anyio
async def test_backend_accepts_ordered_multipage_evidence_but_not_glued_quote(
    real_index_path,
):
    case = next(
        case
        for case in load_golden_set()["cases"]
        if case["case_type"] == "multi_page"
    )
    adapter = IndexedRAGAdapter(real_index_path)
    retrieval = await adapter.search(
        case["query"],
        case["engine_model"],
        "backend-multipage",
        None,
        limit=case["top_k"],
    )
    service = IndexedRAGService.from_directory(real_index_path)
    documents = {
        document["doc_id"]: document["document"]
        for document in service.manifest["documents"]
    }
    references = []
    for evidence in case["evidence"]:
        hit = next(
            hit
            for hit in retrieval.hits
            if hit.document == documents[evidence["doc_id"]]
            and hit.page == evidence["page"]
            and normalize_quote(evidence["quote"]) in normalize_quote(hit.text)
        )
        references.append(
            SourceRef(
                document=hit.document,
                page=hit.page,
                chunk_id=hit.chunk_id,
                quote=evidence["quote"],
            )
        )

    conclusion = "Требуется регулировка клапанного механизма."
    procedure = "Выполнить последовательную регулировку и последующую проверку."
    work = "Выполнить операции по трём последовательным страницам руководства."
    result = AgentResult(
        outcome="answer",
        verdict="applicable",
        answer="Многостраничная процедура подтверждена отдельными цитатами.",
        applicability=ApplicabilityAssessment(
            node="Клапанный механизм",
            symptom="Требуется регулировка зазоров",
            action=procedure,
            engine_model=case["engine_model"],
            direct_procedure=True,
            sources=tuple(references),
        ),
        conclusion=conclusion,
        procedure=procedure,
        works=(work,),
        evidence=(
            EvidenceItem(
                kind="conclusion",
                subject=conclusion,
                sources=(references[0],),
            ),
            EvidenceItem(
                kind="procedure",
                subject=procedure,
                sources=tuple(references),
            ),
            EvidenceItem(
                kind="work",
                subject=work,
                sources=tuple(references[1:]),
            ),
        ),
        sources=tuple(references),
    )
    validator = EvidenceValidator()

    validated = validator.validate_diagnostic(
        result,
        retrieval,
        case["engine_model"],
    )

    assert [source.page for source in validated] == [269, 270, 271]
    combined_quote = " ".join(evidence["quote"] for evidence in case["evidence"])
    forged = references[0].model_copy(update={"quote": combined_quote})
    forged_item = result.evidence[0].model_copy(update={"sources": (forged,)})
    forged_result = result.model_copy(
        update={"evidence": (forged_item, *result.evidence[1:])}
    )
    with pytest.raises(AppError) as error:
        validator.validate_diagnostic(
            forged_result,
            retrieval,
            case["engine_model"],
        )
    assert error.value.code == "LLM_BAD_RESPONSE"
