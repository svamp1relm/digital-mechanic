import pytest

from agent.models import AgentResult
from backend.adapters import MockRetrievalService
from backend.errors import AppError
from backend.evidence import (
    EvidenceValidator,
    InsufficientApplicability,
    expand_numeric_context,
)
from backend.numeric import numeric_requirements
from backend.tests.conftest import build_harness
from backend.tests.factories import make_diagnostic, make_hit, make_retrieval
from backend.tests.test_api_flow import create_conversation
from backend.tests.test_applicability import StaticAgent
from backend.tests.test_chief_audit_regressions import valve_chat_fixtures
from backend.tests.test_conflicts import chat_result, source
from backend.tests.test_third_audit_regressions import MIXED_CASES, mixed_result


def unknown_node_case(work: str):
    base = MIXED_CASES[0]
    return (
        base[0],
        base[1],
        work,
        *base[3:6],
        work,
    )


@pytest.mark.parametrize(
    "work",
    [
        "Проверить воздушный фильтр.",
        "Проверить крепление радиатора.",
        "Проверить крепление термостата.",
    ],
)
def test_unknown_node_cannot_use_local_belt_context(work):
    hit, result = mixed_result(unknown_node_case(work))

    with pytest.raises(InsufficientApplicability, match="anomaly_content_mismatch"):
        EvidenceValidator().validate_diagnostic(
            result,
            make_retrieval(hits=(hit,)),
            "ЯМЗ-236М2",
            anomaly_type="F04",
        )


def test_unknown_node_cannot_create_draft_through_public_api():
    work = "Проверить воздушный фильтр."
    hit, result = mixed_result(unknown_node_case(work))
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
    assert "applicability_refusal:anomaly_content_mismatch" in diagnostic.json()[
        "decision_reasons"
    ]
    assert draft.status_code == 409
    assert harness.tickets.submissions == []


NOMINAL_INSTRUCTIONS = (
    "Ответ не найден в доступном индексе. Рекомендуется замена ремня привода.",
    "Данных недостаточно. Требуется проверка натяжения ремня.",
    "Ответ не найден в доступном индексе. Необходима замена ремня.",
    "Данных недостаточно. Необходима регулировка клапанов.",
    "Данных недостаточно. Требуется затяжка болтов.",
    "Данных недостаточно. Нужен осмотр генератора.",
    "Ответ не найден в доступном индексе. Проверка, замена, регулировка.",
    "Ответ не найден в доступном индексе. Рекомендована дефектовка ремённого привода.",
)


@pytest.mark.parametrize("verdict", ["unrelated", "not_found", "uncertain"])
@pytest.mark.parametrize("answer", NOMINAL_INSTRUCTIONS)
def test_nominal_instruction_without_sources_is_rejected(verdict, answer):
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
            "Что делать с узлом?",
        )


@pytest.mark.parametrize(
    "answer",
    [
        "Ответ не найден в доступном индексе для выбранного двигателя.",
        "Применимая процедура не подтверждена в доступном индексе.",
        "Процедура проверки ремня не найдена в доступном индексе.",
        "Ответ не найден в доступном индексе. Рекомендована дефектовка.",
        "Моменты и приёмы затяжки не удалось полностью подтвердить непрерывными цитатами.",
    ],
)
def test_genuine_source_free_refusal_remains_valid(answer):
    result = AgentResult(
        outcome="insufficient_evidence",
        verdict="uncertain",
        answer=answer,
        sources=(),
    )

    EvidenceValidator().validate_chat(
        result,
        make_retrieval(),
        "ЯМЗ-236М2",
        "Есть ли процедура?",
    )


def test_f04_refusal_cannot_choose_generator_after_saying_node_is_not_localized():
    result = AgentResult(
        outcome="insufficient_evidence",
        verdict="uncertain",
        answer=(
            "Конкретный агрегат не локализован, переносить процедуры нельзя. "
            "Проверьте натяжение ремней привода генератора и при необходимости "
            "отрегулируйте поворотом генератора."
        ),
        sources=(),
    )

    with pytest.raises(AppError, match="локализ"):
        EvidenceValidator().validate_diagnostic(
            result,
            make_retrieval(hits=(make_hit(text="Проверить натяжение ремня."),)),
            "ЯМЗ-236М2",
            anomaly_type="F04",
        )


def test_f04_refusal_recommends_localization_without_choosing_a_drive():
    result = AgentResult(
        outcome="insufficient_evidence",
        verdict="uncertain",
        answer=(
            "Конкретный агрегат не локализован. Сначала локализуйте источник свиста; "
            "после локализации используйте процедуру выбранного агрегата."
        ),
        sources=(),
    )

    EvidenceValidator().validate_diagnostic(
        result,
        make_retrieval(hits=(make_hit(text="Проверить натяжение ремня."),)),
        "ЯМЗ-236М2",
        anomaly_type="F04",
    )


def test_valve_generic_refusal_is_rejected_when_required_hits_are_available():
    operation, repair = valve_chat_fixtures()
    result = AgentResult(
        outcome="insufficient_evidence",
        verdict="uncertain",
        answer="Применимая процедура не подтверждена в доступном индексе для ЯМЗ-236М2.",
        sources=(),
    )

    with pytest.raises(AppError, match="Обязательные доказательства доступны"):
        EvidenceValidator().validate_chat(
            result,
            make_retrieval(hits=(operation, repair)),
            "ЯМЗ-236М2",
            "Как проверить и отрегулировать зазоры клапанов?",
        )


def test_valve_specific_quote_gap_remains_an_allowed_refusal():
    operation, repair = valve_chat_fixtures()
    result = AgentResult(
        outcome="insufficient_evidence",
        verdict="uncertain",
        answer="Непрерывная цитата порядка цилиндров не подтверждена в доступном индексе.",
        sources=(),
    )

    EvidenceValidator().validate_chat(
        result,
        make_retrieval(hits=(operation, repair)),
        "ЯМЗ-236М2",
        "Как проверить и отрегулировать зазоры клапанов?",
    )


def test_numeric_recovery_expands_continuous_quote_to_required_range():
    text = "Проверка зазоров клапанов. Установить пределы 0,25–0,30 мм по щупу."

    expanded = expand_numeric_context(
        text,
        "Проверка зазоров клапанов.",
        {"0,25 мм", "0,30 мм"},
    )

    assert expanded in text
    assert {"0,25 мм", "0,30 мм"} <= numeric_requirements(expanded)
    assert len(expanded) <= 240
