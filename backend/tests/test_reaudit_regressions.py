import pytest

from agent.models import AgentResult, EvidenceItem
from backend.adapters import MockRetrievalService
from backend.errors import AppError
from backend.evidence import EvidenceValidator, InsufficientApplicability
from backend.numeric import numeric_requirements
from backend.tests.conftest import build_harness
from backend.tests.factories import (
    make_applicable_result,
    make_diagnostic,
    make_hit,
    make_retrieval,
)
from backend.tests.test_api_flow import create_conversation
from backend.tests.test_applicability import StaticAgent
from backend.tests.test_chief_audit_regressions import valve_chat_fixtures
from backend.tests.test_conflicts import chat_result, source


def test_f04_cannot_use_fuel_procedure_and_oil_pressure_quote_through_api():
    hit = make_hit(text="Проверьте давление масла контрольным манометром.")
    result = make_applicable_result(hit)
    agent = StaticAgent(result)
    harness = build_harness(
        diagnostics=(
            make_diagnostic(
                anomaly_type="F04",
                anomaly_title="Ремённый привод агрегатов",
                description="Свист ремённого привода",
            ),
        ),
        retrieval=MockRetrievalService(hits=(hit,)),
        agent=agent,
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )
        draft = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": 1},
        )

    assert response.status_code == 200
    assert response.json()["state"] == "EVIDENCE_MISSING"
    assert response.json()["can_create_draft"] is False
    assert draft.status_code == 409
    assert harness.tickets.submissions == []


def test_short_generic_work_is_allowed_when_its_chunk_matches_the_anomaly():
    hit = make_hit(
        text=(
            "Регулировка натяжения ремня. Ослабить болты крепления кронштейна "
            "и отрегулировать натяжение."
        )
    )
    original = make_applicable_result(hit)
    work = "Ослабить болты крепления кронштейна."
    result = original.model_copy(
        update={
            "works": (work,),
            "evidence": tuple(
                EvidenceItem(
                    kind="work",
                    subject=work,
                    sources=original.sources,
                )
                if item.kind == "work"
                else item
                for item in original.evidence
            ),
        }
    )

    assert EvidenceValidator().validate_diagnostic(
        result,
        make_retrieval(hits=(hit,)),
        "ЯМЗ-236М2",
        anomaly_type="F04",
    )


@pytest.mark.parametrize("verdict", ["unrelated", "not_found"])
def test_chat_rejects_technical_instruction_without_source_for_any_verdict(verdict):
    result = AgentResult(
        outcome="answer",
        verdict=verdict,
        answer="Проверьте и при необходимости замените ремень привода.",
        sources=(),
    )

    with pytest.raises(AppError, match="явным отказом"):
        EvidenceValidator().validate_chat(
            result,
            make_retrieval(),
            "ЯМЗ-236М2",
            "Что делать с ремнём?",
        )


@pytest.mark.parametrize("verdict", ["unrelated", "not_found", "uncertain"])
def test_explicit_refusal_without_sources_remains_valid(verdict):
    result = AgentResult(
        outcome="insufficient_evidence",
        verdict=verdict,
        answer="Ответ не найден в доступном индексе для выбранного двигателя.",
        sources=(),
    )

    EvidenceValidator().validate_chat(
        result,
        make_retrieval(),
        "ЯМЗ-236М2",
        "Есть ли такая процедура?",
    )


@pytest.mark.parametrize("minus", ["–", "−", "-"])
def test_numeric_parser_preserves_every_supported_negative_sign(minus):
    assert numeric_requirements(f"Температура {minus}45 °С") == {"-45 °С"}


def temperature_result(temperature: str):
    hit = make_hit(text="Система охлаждения: нижняя температура воздуха –45 °С.")
    original = make_applicable_result(hit)
    conclusion = "Возможное переохлаждение; требуется проверка системы охлаждения."
    procedure = "Проверить температурный режим системы охлаждения."
    work = f"Эксплуатация при {temperature}."
    numeric = numeric_requirements(temperature)
    return original.model_copy(
        update={
            "answer": f"Допустима эксплуатация при {temperature}.",
            "conclusion": conclusion,
            "procedure": procedure,
            "works": (work,),
            "applicability": original.applicability.model_copy(
                update={"node": "Система охлаждения", "action": procedure}
            ),
            "evidence": (
                EvidenceItem(kind="conclusion", subject=conclusion, sources=original.sources),
                EvidenceItem(kind="procedure", subject=procedure, sources=original.sources),
                EvidenceItem(kind="work", subject=work, sources=original.sources),
                *(
                    EvidenceItem(kind="numeric", subject=value, sources=original.sources)
                    for value in numeric
                ),
            ),
        }
    )


def test_positive_temperature_cannot_be_supported_by_negative_typographic_value():
    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_diagnostic(
            temperature_result("45 °С"),
            make_retrieval(
                hits=(make_hit(text="Система охлаждения: нижняя температура воздуха –45 °С."),)
            ),
            "ЯМЗ-236М2",
            anomaly_type="F03",
        )

    assert error.value.details["missing_numeric"] == ["45 °С"]


def test_negative_typographic_temperature_with_matching_evidence_is_accepted():
    hit = make_hit(text="Система охлаждения: нижняя температура воздуха –45 °С.")

    assert EvidenceValidator().validate_diagnostic(
        temperature_result("–45 °С"),
        make_retrieval(hits=(hit,)),
        "ЯМЗ-236М2",
        anomaly_type="F03",
    )


def test_valve_chat_rejects_exact_warm_work_recommendation_from_reaudit():
    operation, repair = valve_chat_fixtures()
    result = chat_result(
        "РЭ указывает менее чем через 15 минут, РК — не ранее чем через 15 минут. "
        "Допуски 0,20–0,35 мм и 0,20–0,40 мм относятся к проверкам после "
        "проворачивания. Порядок цилиндров 1-4-2-5-3-6. "
        "Регулировать зазоры следует на холодном двигателе или менее чем через "
        "15 минут после его остановки. При сомнении обратитесь к производителю.",
        (source(operation), source(repair)),
    )

    with pytest.raises(AppError, match="только на холодном"):
        EvidenceValidator().validate_chat(
            result,
            make_retrieval(hits=(operation, repair)),
            "ЯМЗ-236М2",
            "Как проверить и отрегулировать зазоры клапанов?",
        )


def test_categorical_defect_conclusion_is_not_accepted_as_acoustic_hypothesis():
    hit = make_hit()
    original = make_applicable_result(hit)
    conclusion = "Нарушение подачи топлива."
    result = original.model_copy(
        update={
            "conclusion": conclusion,
            "evidence": tuple(
                EvidenceItem(kind="conclusion", subject=conclusion, sources=original.sources)
                if item.kind == "conclusion"
                else item
                for item in original.evidence
            ),
        }
    )

    with pytest.raises(InsufficientApplicability) as error:
        EvidenceValidator().validate_diagnostic(
            result,
            make_retrieval(hits=(hit,)),
            "ЯМЗ-236М2",
            anomaly_type="F08",
        )

    assert str(error.value) == "conclusion_requires_engineering_caution"
