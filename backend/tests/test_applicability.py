import pytest

from agent.models import ApplicabilityAssessment, EvidenceItem, SourceRef
from backend.adapters import MockRetrievalService
from backend.errors import AppError
from backend.evidence import EvidenceValidator, InsufficientApplicability
from backend.tests.conftest import build_harness
from backend.tests.factories import (
    make_applicable_result,
    make_diagnostic,
    make_hit,
    make_retrieval,
)
from backend.tests.test_api_flow import create_conversation


class StaticAgent:
    def __init__(self, result) -> None:
        self.result = result
        self.diagnostic_calls = 0
        self.answer_calls = 0

    async def diagnose(self, diagnostic, retrieval):
        self.diagnostic_calls += 1
        return self.result

    async def answer(self, question, retrieval):
        self.answer_calls += 1
        raise AssertionError("chat is not used in this test")


def diagnostic_for(anomaly_type: str):
    titles = {
        "F01": "Клапанный механизм",
        "F02": "Низкое давление масла",
        "F05": "Генератор",
        "F07": "Коробка передач",
    }
    return make_diagnostic(
        anomaly_type=anomaly_type,
        anomaly_title=titles[anomaly_type],
        description="Описанный в проверке шум узла",
    )


def diagnose(client, conversation_id):
    return client.post(
        f"/api/conversations/{conversation_id}/diagnostics",
        json={"session_id": "S-ANOMALY", "expected_revision": 0},
    )


def test_f02_without_manometer_and_norm_is_evidence_missing():
    hit = make_hit(text="Проверьте уровень масла и состояние фильтра.")
    result = make_applicable_result(hit)
    agent = StaticAgent(result)
    harness = build_harness(
        diagnostics=(diagnostic_for("F02"),),
        retrieval=MockRetrievalService(hits=(hit,)),
        agent=agent,
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = diagnose(client, conversation_id)
        draft = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": 1},
        )

    assert response.status_code == 200
    assert response.json()["state"] == "EVIDENCE_MISSING"
    assert response.json()["revision"] == 1
    assert response.json()["active_draft"] is None
    assert draft.status_code == 409
    assert agent.diagnostic_calls == 1
    assert harness.tickets.submissions == []


def test_f02_with_manometer_and_numeric_norm_allows_draft_without_second_llm():
    hit = make_hit(
        text=(
            "Измерьте давление масла контрольным манометром. "
            "Норма давления 0,25–0,30 МПа."
        )
    )
    original = make_applicable_result(hit)
    source = original.sources[0]
    procedure = "Измерьте давление масла контрольным манометром по руководству."
    work = "Проверьте давление контрольным манометром: норма 0,25–0,30 МПа."
    evidence = tuple(
        item for item in original.evidence if item.kind not in {"procedure", "work"}
    ) + (
        EvidenceItem(kind="procedure", subject=procedure, sources=(source,)),
        EvidenceItem(kind="work", subject=work, sources=(source,)),
        EvidenceItem(kind="numeric", subject="0,25 МПа", sources=(source,)),
        EvidenceItem(kind="numeric", subject="0,30 МПа", sources=(source,)),
    )
    result = original.model_copy(
        update={
            "procedure": procedure,
            "works": (work,),
            "evidence": evidence,
            "applicability": original.applicability.model_copy(
                update={"action": procedure}
            ),
        }
    )
    agent = StaticAgent(result)
    harness = build_harness(
        diagnostics=(diagnostic_for("F02"),),
        retrieval=MockRetrievalService(hits=(hit,)),
        agent=agent,
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        diagnostic = diagnose(client, conversation_id)
        draft = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": diagnostic.json()["revision"]},
        )

    assert diagnostic.status_code == 200
    assert diagnostic.json()["state"] == "EVIDENCE_READY"
    assert draft.status_code == 201
    assert draft.json()["draft"]["revision"] == 2
    assert draft.json()["session"]["revision"] == 2
    assert agent.diagnostic_calls == 1
    assert harness.tickets.submissions == []


def test_f07_generic_operations_without_direct_procedure_are_evidence_missing():
    hit = make_hit(
        text=(
            "Регулировка свободного хода педали сцепления. "
            "Проверка уровня масла в коробке передач."
        )
    )
    original = make_applicable_result(hit)
    result = original.model_copy(
        update={
            "applicability": original.applicability.model_copy(
                update={"direct_procedure": False}
            )
        }
    )
    agent = StaticAgent(result)
    harness = build_harness(
        diagnostics=(diagnostic_for("F07"),),
        retrieval=MockRetrievalService(hits=(hit,)),
        agent=agent,
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = diagnose(client, conversation_id)

    assert response.status_code == 200
    assert response.json()["state"] == "EVIDENCE_MISSING"
    assert response.json()["active_draft"] is None
    assert agent.diagnostic_calls == 1
    assert harness.tickets.submissions == []


def test_applicability_sources_must_be_linked_to_procedure_evidence():
    procedure_hit = make_hit(chunk_id="procedure")
    other_hit = make_hit(chunk_id="other", page=11, text="Другая страница руководства.")
    result = make_applicable_result(procedure_hit)
    other_source = SourceRef(
        document=other_hit.document,
        page=other_hit.page,
        chunk_id=other_hit.chunk_id,
        quote=other_hit.text,
    )
    result = result.model_copy(
        update={
            "applicability": result.applicability.model_copy(
                update={"sources": (other_source,)}
            )
        }
    )

    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_diagnostic(
            result,
            make_retrieval(hits=(procedure_hit, other_hit)),
            "ЯМЗ-236М2",
        )

    assert error.value.code == "LLM_BAD_RESPONSE"
    assert "Обоснование применимости" in error.value.message


def test_applicability_engine_must_match_selected_vehicle():
    hit = make_hit()
    result = make_applicable_result(hit)
    result = result.model_copy(
        update={
            "applicability": result.applicability.model_copy(
                update={"engine_model": "ЯМЗ-536"}
            )
        }
    )

    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_diagnostic(
            result, make_retrieval(hits=(hit,)), "ЯМЗ-236М2"
        )

    assert error.value.code == "LLM_BAD_RESPONSE"


def test_applicability_assessment_requires_traceable_fields():
    with pytest.raises(ValueError):
        ApplicabilityAssessment(
            node="",
            symptom="Шум",
            action="Проверить",
            engine_model="ЯМЗ-236М2",
            direct_procedure=True,
        )



def test_applicability_may_use_short_quote_from_same_procedure_chunk():
    hit = make_hit()
    result = make_applicable_result(hit)
    short_source = result.sources[0].model_copy(
        update={"quote": "Проверьте топливную аппаратуру"}
    )
    result = result.model_copy(
        update={
            "applicability": result.applicability.model_copy(
                update={"sources": (short_source,)}
            )
        }
    )

    assert EvidenceValidator().validate_diagnostic(
        result, make_retrieval(hits=(hit,)), "ЯМЗ-236М2"
    )



def test_f01_incomplete_conflict_explanation_is_evidence_missing():
    hit = make_hit()
    result = make_applicable_result(hit)
    agent = StaticAgent(result)
    harness = build_harness(
        diagnostics=(diagnostic_for("F01"),),
        retrieval=MockRetrievalService(hits=(hit,)),
        agent=agent,
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = diagnose(client, conversation_id)
        draft = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": 1},
        )

    assert response.status_code == 200
    assert response.json()["state"] == "EVIDENCE_MISSING"
    assert response.json()["active_draft"] is None
    assert draft.status_code == 409
    assert harness.tickets.submissions == []



def test_f01_complete_conflict_explanation_is_accepted():
    operation_hit = make_hit(
        chunk_id="operation",
        document="236-3902150-Б РЭ",
        page=31,
        text="РЭ: менее чем через 15 минут. Зазор клапанов 0,20-0,35 мм. Холодный двигатель.",
    )
    repair_hit = make_hit(
        chunk_id="repair",
        document="236.01.01 РК",
        page=43,
        text="РК: не ранее чем через 15 минут. Зазор клапанов 0,20-0,40 мм. Холодный двигатель.",
    )
    original = make_applicable_result(operation_hit)
    operation_source = original.sources[0]
    repair_source = SourceRef(
        document=repair_hit.document,
        page=repair_hit.page,
        chunk_id=repair_hit.chunk_id,
        quote=repair_hit.text,
    )
    answer = (
        "РЭ разрешает менее чем через 15 минут, РК — не ранее чем через 15 минут. "
        "Диапазоны 0,20-0,40 и 0,20-0,35 относятся к проверкам после проворачивания "
        "в разных разделах, а не к одной норме регулировки; обратитесь к производителю. "
        "Работа только на холодном двигателе."
    )
    result = original.model_copy(
        update={
            "answer": answer,
            "evidence": (
                *original.evidence,
                EvidenceItem(kind="numeric", subject="15 минут", sources=(operation_source,)),
                EvidenceItem(kind="numeric", subject="0,20 мм", sources=(operation_source,)),
                EvidenceItem(kind="numeric", subject="0,35 мм", sources=(operation_source,)),
                EvidenceItem(kind="numeric", subject="0,40 мм", sources=(repair_source,)),
            ),
        }
    )

    assert EvidenceValidator().validate_diagnostic(
        result,
        make_retrieval(hits=(operation_hit, repair_hit)),
        "ЯМЗ-236М2",
        anomaly_type="F01",
    )



def test_diagnostic_sources_are_built_from_verified_references_without_second_llm():
    hit = make_hit()
    original = make_applicable_result(hit)
    result = original.model_copy(update={"sources": ()})
    agent = StaticAgent(result)
    harness = build_harness(
        retrieval=MockRetrievalService(hits=(hit,)), agent=agent
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        diagnostic = diagnose(client, conversation_id)
        draft = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": diagnostic.json()["revision"]},
        )

    assert diagnostic.status_code == 200
    assert diagnostic.json()["state"] == "EVIDENCE_READY"
    assert diagnostic.json()["sources"] == draft.json()["draft"]["references"]
    assert diagnostic.json()["sources"][0]["chunk_id"] == hit.chunk_id
    assert agent.diagnostic_calls == 1



def make_generator_result(hit, procedure, work, answer=None):
    original = make_applicable_result(hit)
    source = original.sources[0]
    evidence = tuple(
        item for item in original.evidence if item.kind not in {"procedure", "work"}
    ) + (
        EvidenceItem(kind="procedure", subject=procedure, sources=(source,)),
        EvidenceItem(kind="work", subject=work, sources=(source,)),
    )
    return original.model_copy(
        update={
            "answer": answer or original.answer,
            "procedure": procedure,
            "works": (work,),
            "evidence": evidence,
            "applicability": original.applicability.model_copy(
                update={"action": procedure}
            ),
        }
    )


def test_f05_replacement_only_without_inspection_is_evidence_missing():
    hit = make_hit(text="Заменить подшипник генератора.")
    result = make_generator_result(
        hit,
        "Заменить подшипник генератора.",
        "Заменить подшипник генератора.",
        answer="Прямой проверки подшипника нет, только метод устранения.",
    )
    agent = StaticAgent(result)
    harness = build_harness(
        diagnostics=(diagnostic_for("F05"),),
        retrieval=MockRetrievalService(hits=(hit,)),
        agent=agent,
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = diagnose(client, conversation_id)
        draft = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": 1},
        )

    assert response.status_code == 200
    assert response.json()["state"] == "EVIDENCE_MISSING"
    assert response.json()["active_draft"] is None
    assert draft.status_code == 409
    assert harness.tickets.submissions == []


def test_f05_confirmed_generator_inspection_allows_draft():
    hit = make_hit(text="Проверьте подшипник генератора и крепление кронштейна.")
    result = make_generator_result(
        hit,
        "Проверьте подшипник генератора и крепление кронштейна.",
        "Проверьте подшипник генератора и крепление кронштейна.",
    )
    agent = StaticAgent(result)
    harness = build_harness(
        diagnostics=(diagnostic_for("F05"),),
        retrieval=MockRetrievalService(hits=(hit,)),
        agent=agent,
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        diagnostic = diagnose(client, conversation_id)
        draft = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": diagnostic.json()["revision"]},
        )

    assert diagnostic.status_code == 200
    assert diagnostic.json()["state"] == "EVIDENCE_READY"
    assert draft.status_code == 201
    assert agent.diagnostic_calls == 1



def test_f01_conflict_ranges_from_same_chunk_are_rejected():
    hit = make_hit(
        text=(
            "РЭ: менее чем через 15 минут. РК: не ранее чем через 15 минут. "
            "Зазоры клапанов 0,20-0,40 мм и 0,20-0,35 мм. Холодный двигатель."
        )
    )
    original = make_applicable_result(hit)
    source = original.sources[0]
    answer = (
        "РЭ разрешает менее чем через 15 минут, РК — не ранее чем через 15 минут. "
        "Диапазоны 0,20-0,40 и 0,20-0,35 относятся к проверкам после проворачивания; "
        "обратитесь к производителю. "
        "Работа только на холодном двигателе."
    )
    result = original.model_copy(
        update={
            "answer": answer,
            "evidence": (
                *original.evidence,
                EvidenceItem(kind="numeric", subject="15 минут", sources=(source,)),
                EvidenceItem(kind="numeric", subject="0,20 мм", sources=(source,)),
                EvidenceItem(kind="numeric", subject="0,35 мм", sources=(source,)),
                EvidenceItem(kind="numeric", subject="0,40 мм", sources=(source,)),
            ),
        }
    )

    with pytest.raises(InsufficientApplicability) as error:
        EvidenceValidator().validate_diagnostic(
            result,
            make_retrieval(hits=(hit,)),
            "ЯМЗ-236М2",
            anomaly_type="F01",
        )

    assert str(error.value) == "missing_independent_conflict_source"


def test_insufficient_applicability_preserves_validated_evidence_sources():
    hit = make_hit()
    original = make_applicable_result(hit)
    result = original.model_copy(
        update={
            "sources": (),
            "applicability": original.applicability.model_copy(
                update={"direct_procedure": False}
            ),
        }
    )
    harness = build_harness(
        retrieval=MockRetrievalService(hits=(hit,)), agent=StaticAgent(result)
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = diagnose(client, conversation_id)

    assert response.status_code == 200
    assert response.json()["state"] == "EVIDENCE_MISSING"
    assert response.json()["sources"] == [
        source.model_dump(mode="json") for source in original.sources
    ]
