import pytest

from agent.models import AgentResult
from backend.adapters import MockRetrievalService
from backend.errors import AppError
from backend.evidence import (
    EvidenceValidator,
    _has_unsafe_valve_work_choice,
    _valve_conflict_explanation_reasons,
    expand_numeric_context,
)
from backend.numeric import numeric_requirements
from backend.tests.conftest import build_harness
from backend.tests.factories import make_hit, make_retrieval
from backend.tests.test_agent_retry import ChatSequenceAgent
from backend.tests.test_api_flow import create_conversation
from backend.tests.test_chief_audit_regressions import valve_chat_fixtures
from backend.tests.test_conflicts import chat_result, source


@pytest.mark.parametrize(
    "range_text",
    [
        "0,25–0,30 мм",
        "0,25-0,30 мм",
        "0,25…0,30 мм",
        "0,25...0,30 мм",
        "от 0,25 до 0,30 мм",
    ],
)
def test_numeric_recovery_supports_all_regulation_range_spellings(range_text):
    text = f"Проверка зазоров клапанов. Установить {range_text} по щупу."

    expanded = expand_numeric_context(
        text,
        "Проверка зазоров клапанов.",
        {"0,25 мм", "0,30 мм"},
    )

    assert expanded in text
    assert {"0,25 мм", "0,30 мм"} <= numeric_requirements(expanded)


def valve_chat_results():
    operation, repair = valve_chat_fixtures()
    regulation = make_hit(
        chunk_id="valve-regulation",
        document="236.01.01 РК",
        page=270,
        text="Установить норму регулировки клапанов 0,25–0,30 мм по щупу.",
    )
    answer = (
        "Норма регулировки клапанов 0,25–0,30 мм. "
        "РЭ указывает менее чем через 15 минут, РК — не ранее чем через 15 минут; "
        "это конфликт условий. Допуски 0,20–0,35 мм и 0,20–0,40 мм относятся к "
        "проверкам после проворачивания. Порядок цилиндров 1-4-2-5-3-6. "
        "Выбранная работа — только на холодном двигателе; обратиться к производителю."
    )
    valid = chat_result(
        answer,
        (source(operation), source(repair), source(regulation)),
    )
    invalid = chat_result(answer, (source(operation), source(repair)))
    retrieval = make_retrieval(hits=(operation, repair, regulation))
    return retrieval, invalid, valid


def test_valve_primary_missing_numeric_retry_succeeds_without_second_rag():
    retrieval, invalid, valid = valve_chat_results()
    agent = ChatSequenceAgent((invalid, valid))
    harness = build_harness(
        retrieval=MockRetrievalService(hits=retrieval.hits),
        agent=agent,
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={
                "text": "Как проверить и отрегулировать зазоры клапанов?",
                "expected_revision": 0,
            },
        )
        snapshot = client.get(f"/api/conversations/{conversation_id}").json()

    assert response.status_code == 200
    assert response.json()["session"]["revision"] == 0
    assert snapshot["revision"] == 0
    assert agent.answer_calls == 2
    assert len(harness.retrieval.requests) == 2


def test_valve_two_attempts_without_numeric_bounds_return_502_without_commit():
    retrieval, invalid, _ = valve_chat_results()
    agent = ChatSequenceAgent((invalid, invalid))
    harness = build_harness(
        retrieval=MockRetrievalService(hits=retrieval.hits),
        agent=agent,
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={
                "text": "Как проверить и отрегулировать зазоры клапанов?",
                "expected_revision": 0,
            },
        )
        snapshot = client.get(f"/api/conversations/{conversation_id}").json()

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "LLM_BAD_RESPONSE"
    assert snapshot["revision"] == 0
    assert agent.answer_calls == 2
    assert len(harness.retrieval.requests) == 2


def test_valve_regulation_range_is_mandatory_when_available():
    retrieval, _, valid = valve_chat_results()
    EvidenceValidator().validate_chat(
        valid,
        retrieval,
        "ЯМЗ-236М2",
        "Как проверить и отрегулировать зазоры клапанов?",
    )
    without_regulation = valid.model_copy(
        update={
            "answer": valid.answer.replace("Норма регулировки клапанов 0,25–0,30 мм. ", ""),
            "sources": valid.sources[:2],
        }
    )

    with pytest.raises(AppError, match="0,25"):
        EvidenceValidator().validate_chat(
            without_regulation,
            retrieval,
            "ЯМЗ-236М2",
            "Как проверить и отрегулировать зазоры клапанов?",
        )


def test_source_time_wording_is_not_selected_warm_work():
    answer = (
        "В РЭ указано регулировать на холодном двигателе или менее чем через "
        "15 минут после остановки; выбранная работа — только на холодном двигателе."
    )

    assert not _has_unsafe_valve_work_choice(answer)
    assert _has_unsafe_valve_work_choice(
        "Регулировать зазоры следует на холодном двигателе или менее чем через "
        "15 минут после его остановки."
    )


def test_f01_conflict_reasons_are_specific_and_do_not_flag_complete_answer():
    complete = (
        "РЭ указывает менее чем через 15 минут, РК — не ранее чем через 15 минут. "
        "Допуски 0,20–0,40 мм и 0,20–0,35 мм применяются после проворачивания. "
        "Выбранная работа только на холодном двигателе; обратиться к производителю."
    )

    assert _valve_conflict_explanation_reasons(complete) == ()
    assert "missing_not_earlier_15min" in _valve_conflict_explanation_reasons(
        complete.replace("не ранее чем через 15 минут", "")
    )
    assert "missing_manufacturer" in _valve_conflict_explanation_reasons(
        complete.replace("обратиться к производителю", "")
    )
    assert "unsafe_selected_warm_work" in _valve_conflict_explanation_reasons(
        complete
        + " Регулировать зазоры следует менее чем через 15 минут после остановки."
    )
