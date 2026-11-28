import pytest

from agent.models import (
    AgentResult,
    ApplicabilityAssessment,
    EvidenceItem,
    SourceRef,
)
from backend.adapters import MockRetrievalService
from backend.errors import AppError
from backend.evidence import EvidenceValidator, InsufficientApplicability
from backend.tests.conftest import build_harness
from backend.tests.factories import make_diagnostic, make_hit, make_retrieval
from backend.tests.test_api_flow import create_conversation
from backend.tests.test_applicability import StaticAgent
from backend.tests.test_chief_audit_regressions import valve_chat_fixtures
from backend.tests.test_conflicts import chat_result, source


MIXED_CASES = (
    (
        "F04",
        "Ремень привода: проверить натяжение.",
        "Давление масла проверить контрольным манометром.",
        "Ремённый привод",
        "Возможное отклонение ремённого привода; требуется проверка.",
        "Проверить натяжение ремня.",
        "Проверить давление масла контрольным манометром.",
    ),
    (
        "F02",
        "Давление масла проверить контрольным манометром.",
        "Проверить и отрегулировать клапанный механизм.",
        "Система смазки",
        "Возможно низкое давление масла; требуется проверка.",
        "Проверить давление масла контрольным манометром.",
        "Проверить и отрегулировать клапанный механизм.",
    ),
    (
        "F01",
        "Проверить зазор клапанов.",
        "Затянуть болты коренных подшипников.",
        "Клапанный механизм",
        "Возможное нарушение зазора клапанов; требуется проверка.",
        "Проверить зазор клапанов.",
        "Затянуть болты коренных подшипников.",
    ),
    (
        "F12",
        "Проверить свечи зажигания.",
        "Проверить топливную аппаратуру.",
        "Система зажигания",
        "Возможны перебои зажигания; требуется проверка свечей.",
        "Проверить свечи зажигания.",
        "Проверить топливную аппаратуру.",
    ),
    (
        "F08",
        "Проверить дизельную топливную аппаратуру.",
        "Проверить свечи и систему зажигания.",
        "Дизельная топливная аппаратура",
        "Возможно нарушение топливоподачи; требуется проверка.",
        "Проверить дизельную топливную аппаратуру.",
        "Проверить свечи и систему зажигания.",
    ),
    (
        "F06",
        "Проверить привод сцепления.",
        "Проверить первичный вал коробки передач.",
        "Сцепление",
        "Возможное отклонение сцепления; требуется проверка.",
        "Проверить привод сцепления.",
        "Проверить первичный вал коробки передач.",
    ),
    (
        "F07",
        "Проверить первичный вал коробки передач.",
        "Проверить привод сцепления.",
        "Коробка передач",
        "Возможное отклонение коробки передач; требуется проверка.",
        "Проверить первичный вал коробки передач.",
        "Проверить привод сцепления.",
    ),
    (
        "F14",
        "Проверить натяжение цепи ГРМ.",
        "Проверить натяжение ремня агрегатов.",
        "Цепь ГРМ",
        "Возможное отклонение цепи ГРМ; требуется проверка.",
        "Проверить натяжение цепи ГРМ.",
        "Проверить натяжение ремня агрегатов.",
    ),
)


def mixed_result(case, *, correct=False, short_work=False):
    code, first, second, node, conclusion, procedure, wrong_work = case
    hit = make_hit(text=f"{first} {second}")
    procedure_source = SourceRef(
        document=hit.document,
        page=hit.page,
        chunk_id=hit.chunk_id,
        quote=first,
    )
    work = procedure if correct else wrong_work
    work_quote = first if correct else second
    if short_work:
        work = "Ослабить болты крепления."
        work_quote = work
    work_source = SourceRef(
        document=hit.document,
        page=hit.page,
        chunk_id=hit.chunk_id,
        quote=work_quote,
    )
    return hit, AgentResult(
        outcome="answer",
        verdict="applicable",
        answer="Найдена применимая процедура; окончательная причина требует проверки.",
        applicability=ApplicabilityAssessment(
            node=node,
            symptom="Отклонение по данным акустической проверки",
            action=procedure,
            engine_model="ЯМЗ-236М2",
            direct_procedure=True,
            sources=(procedure_source,),
        ),
        conclusion=conclusion,
        procedure=procedure,
        works=(work,),
        evidence=(
            EvidenceItem(kind="conclusion", subject=conclusion, sources=(procedure_source,)),
            EvidenceItem(kind="procedure", subject=procedure, sources=(procedure_source,)),
            EvidenceItem(kind="work", subject=work, sources=(work_source,)),
        ),
        sources=(procedure_source, work_source),
    )


@pytest.mark.parametrize("case", MIXED_CASES, ids=lambda case: case[0])
def test_mixed_chunk_does_not_legitimize_work_for_another_node(case):
    hit, result = mixed_result(case)

    with pytest.raises(InsufficientApplicability) as error:
        EvidenceValidator().validate_diagnostic(
            result,
            make_retrieval(hits=(hit,)),
            "ЯМЗ-236М2",
            anomaly_type=case[0],
        )

    assert str(error.value) == "anomaly_content_mismatch"


def test_mixed_f04_work_cannot_create_draft_through_public_api():
    case = MIXED_CASES[0]
    hit, result = mixed_result(case)
    harness = build_harness(
        diagnostics=(
            make_diagnostic(
                anomaly_type="F04",
                anomaly_title="Ремённый привод агрегатов",
                description="Свист ремённого привода",
            ),
        ),
        retrieval=MockRetrievalService(hits=(hit,)),
        agent=StaticAgent(result),
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        diagnostic = client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )
        draft = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": 1},
        )

    assert diagnostic.status_code == 200
    assert diagnostic.json()["state"] == "EVIDENCE_MISSING"
    assert draft.status_code == 409
    assert harness.tickets.submissions == []


def test_correct_work_and_quote_in_mixed_chunk_are_accepted():
    case = MIXED_CASES[0]
    hit, result = mixed_result(case, correct=True)

    assert EvidenceValidator().validate_diagnostic(
        result,
        make_retrieval(hits=(hit,)),
        "ЯМЗ-236М2",
        anomaly_type="F04",
    )


def test_short_work_uses_local_belt_context_not_foreign_chunk_text():
    base = MIXED_CASES[0]
    case = (
        base[0],
        "Ремень привода: проверить натяжение. Ослабить болты крепления.",
        *base[2:],
    )
    hit, result = mixed_result(case, short_work=True)

    assert EvidenceValidator().validate_diagnostic(
        result,
        make_retrieval(hits=(hit,)),
        "ЯМЗ-236М2",
        anomaly_type="F04",
    )


@pytest.mark.parametrize("verdict", ["unrelated", "not_found", "uncertain"])
@pytest.mark.parametrize(
    "answer",
    [
        "Ответ не найден в доступном индексе, но проверьте и замените ремень привода.",
        "Данных недостаточно, поэтому выполните замену ремня привода.",
        "Ответ не найден в доступном индексе. Затяните болты крепления.",
        "Ответ не найден в доступном индексе. Рекомендуется проверить ремень.",
    ],
)
def test_refusal_phrase_does_not_mask_instruction_without_sources(verdict, answer):
    result = AgentResult(
        outcome="insufficient_evidence",
        verdict=verdict,
        answer=answer,
        sources=(),
    )

    with pytest.raises(AppError, match="явным отказом"):
        EvidenceValidator().validate_chat(
            result,
            make_retrieval(),
            "ЯМЗ-236М2",
            "Что делать с ремнём?",
        )


def test_sourced_technical_answer_remains_valid():
    hit = make_hit(text="Проверьте натяжение ремня.")
    result = chat_result(
        "Проверьте натяжение ремня по руководству.",
        (source(hit, None),),
    )

    EvidenceValidator().validate_chat(
        result,
        make_retrieval(hits=(hit,)),
        "ЯМЗ-236М2",
        "Что делать с ремнём?",
    )


def test_valve_order_quote_is_recovered_from_model_selected_chunk():
    operation, repair = valve_chat_fixtures()
    retrieval = make_retrieval(hits=(operation, repair))
    result = chat_result(
        "РЭ допускает менее чем через 15 минут, РК — не ранее чем через 15 минут; "
        "это конфликт условий. Допуски 0,20–0,35 мм и 0,20–0,40 мм относятся к "
        "проверкам после проворачивания. Порядок цилиндров 1-4-2-5-3-6. "
        "Работу выполнять только на холодном двигателе; обратиться к производителю.",
        (source(operation), source(operation, None), source(repair)),
    )
    validator = EvidenceValidator()

    sanitized = validator.sanitize_diagnostic(result, retrieval, "ЯМЗ-236М2")

    assert any(
        "1-4-2-5-3-6" in (item.quote or "") for item in sanitized.sources
    )
    validator.validate_chat(
        sanitized,
        retrieval,
        "ЯМЗ-236М2",
        "Как проверить и отрегулировать зазоры клапанов?",
    )
