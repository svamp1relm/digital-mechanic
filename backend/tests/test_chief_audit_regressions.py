import pytest

from agent.models import AgentResult, EvidenceItem
from backend.adapters import MockRetrievalService
from backend.errors import AppError
from backend.evidence import EvidenceValidator, InsufficientApplicability
from backend.tests.conftest import build_harness
from backend.tests.factories import make_applicable_result, make_hit, make_retrieval
from backend.tests.test_api_flow import create_conversation
from backend.tests.test_applicability import StaticAgent
from backend.tests.test_conflicts import chat_result, source


def test_f01_on_zmz_does_not_require_yamz_specific_conflicts():
    hit = make_hit(
        document="Двигатели ЗМЗ-5234.10 со сцеплением. Руководство по ремонту",
        engine_models=("ЗМЗ-5234.10",),
        text="Проверьте и отрегулируйте зазор между коромыслом и стержнем клапана.",
    )
    result = make_applicable_result(hit)

    references = EvidenceValidator().validate_diagnostic(
        result,
        make_retrieval(hits=(hit,), engine_model="ЗМЗ-5234.10"),
        "ЗМЗ-5234.10",
        anomaly_type="F01",
    )

    assert references


def test_direct_procedure_false_cannot_bypass_numeric_validation_or_retry():
    hit = make_hit()
    original = make_applicable_result(hit)
    result = original.model_copy(
        update={
            "answer": "Процедура отсутствует, но норма 999 кПа.",
            "sources": (),
            "applicability": original.applicability.model_copy(
                update={"direct_procedure": False}
            ),
        }
    )
    agent = StaticAgent(result)
    harness = build_harness(
        retrieval=MockRetrievalService(hits=(hit,)),
        agent=agent,
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )
        snapshot = client.get(f"/api/conversations/{conversation_id}").json()

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "LLM_BAD_RESPONSE"
    assert agent.diagnostic_calls == 2
    assert snapshot["state"] == "NO_CHECK"
    assert snapshot["revision"] == 0
    assert harness.tickets.submissions == []


def test_manual_chat_answer_requires_a_source():
    hit = make_hit()
    result = chat_result("Проверьте и при необходимости замените ремень.", ())

    with pytest.raises(AppError, match="источник"):
        EvidenceValidator().validate_chat(
            result,
            make_retrieval(hits=(hit,)),
            "ЯМЗ-236М2",
            "Что делать с ремнём?",
        )


def test_ellipsis_range_with_only_upper_numeric_item_is_rejected_by_api():
    hit = make_hit(text="Проверка зазора 0,20…0,40 мм.")
    original = make_applicable_result(hit)
    work = "Проверить зазор 0,20…0,40 мм."
    evidence = tuple(item for item in original.evidence if item.kind != "work") + (
        EvidenceItem(kind="work", subject=work, sources=original.sources),
        EvidenceItem(kind="numeric", subject="0,40 мм", sources=original.sources),
    )
    result = original.model_copy(update={"works": (work,), "evidence": evidence})
    agent = StaticAgent(result)
    harness = build_harness(
        retrieval=MockRetrievalService(hits=(hit,)),
        agent=agent,
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )

    assert response.status_code == 502
    assert response.json()["error"]["details"]["missing_numeric"] == ["0,20 мм"]
    assert agent.diagnostic_calls == 2


def test_ellipsis_range_with_both_numeric_items_is_accepted():
    hit = make_hit(text="Проверка зазора 0,20...0,40 мм.")
    original = make_applicable_result(hit)
    work = "Проверить зазор 0,20...0,40 мм."
    evidence = tuple(item for item in original.evidence if item.kind != "work") + (
        EvidenceItem(kind="work", subject=work, sources=original.sources),
        EvidenceItem(kind="numeric", subject="0,20 мм", sources=original.sources),
        EvidenceItem(kind="numeric", subject="0,40 мм", sources=original.sources),
    )
    result = original.model_copy(update={"works": (work,), "evidence": evidence})

    assert EvidenceValidator().validate_diagnostic(
        result,
        make_retrieval(hits=(hit,)),
        "ЯМЗ-236М2",
    )


def idle_pressure_fixture():
    return make_hit(
        chunk_id="pressure-operation",
        document="236-3902150-Б РЭ",
        page=19,
        text=(
            "Давление масла на прогретом двигателе при 2100 об/мин должно быть "
            "400-700 кПа, а при минимальной частоте вращения холостого хода — "
            "не менее 100 кПа."
        ),
    )


def test_idle_pressure_question_uses_idle_norm_not_nominal_lower_boundary():
    operation = idle_pressure_fixture()
    retrieval = make_retrieval(hits=(operation,))
    valid = chat_result(
        "На минимальной частоте холостого хода требуется не менее 100 кПа.",
        (source(operation),),
    )
    EvidenceValidator().validate_chat(
        valid,
        retrieval,
        "ЯМЗ-236М2",
        "Какое давление масла допустимо на холостом ходу?",
    )

    invalid = chat_result(
        "Минимальное давление на холостом ходу — не менее 400 кПа.",
        (source(operation),),
    )
    with pytest.raises(AppError, match="холост"):
        EvidenceValidator().validate_chat(
            invalid,
            retrieval,
            "ЯМЗ-236М2",
            "Какое давление масла допустимо на холостом ходу?",
        )


def test_general_pressure_answer_cannot_call_400_universal_minimum():
    operation = idle_pressure_fixture()
    result = chat_result(
        "Общий минимум давления масла — 400 кПа для любого режима.",
        (source(operation),),
    )

    with pytest.raises(AppError, match="400 кПа"):
        EvidenceValidator().validate_chat(
            result,
            make_retrieval(hits=(operation,)),
            "ЯМЗ-236М2",
            "Какое давление масла нормально?",
        )


def valve_chat_fixtures():
    operation = make_hit(
        chunk_id="valve-operation",
        document="236-3902150-Б РЭ",
        page=31,
        text=(
            "РЭ: менее чем через 15 минут. Допуск после проворачивания "
            "0,20…0,35 мм. Порядок цилиндров 1-4-2-5-3-6."
        ),
    )
    repair = make_hit(
        chunk_id="valve-repair",
        page=276,
        text=(
            "РК: не ранее чем через 15 минут. Допуск после последующей "
            "прокрутке 0,20…0,40 мм."
        ),
    )
    return operation, repair


def test_valve_chat_cannot_omit_available_required_claims_and_quotes():
    operation, repair = valve_chat_fixtures()
    result = chat_result(
        "Проверьте клапанный механизм по руководству.",
        (source(operation, None),),
    )

    with pytest.raises(AppError):
        EvidenceValidator().validate_chat(
            result,
            make_retrieval(hits=(operation, repair)),
            "ЯМЗ-236М2",
            "Как проверить и отрегулировать зазоры клапанов?",
        )


def test_complete_valve_chat_with_contexts_and_quotes_is_accepted():
    operation, repair = valve_chat_fixtures()
    result = chat_result(
        "РЭ допускает менее чем через 15 минут, РК — не ранее чем через 15 минут; "
        "это конфликт условий. Допуски 0,20–0,35 мм и 0,20–0,40 мм относятся к "
        "проверкам после проворачивания в разных разделах, а не к одной норме "
        "регулировки. Порядок цилиндров 1-4-2-5-3-6. Работу выполнять только на "
        "холодном двигателе; при сомнении обратиться к производителю.",
        (source(operation), source(repair)),
    )

    EvidenceValidator().validate_chat(
        result,
        make_retrieval(hits=(operation, repair)),
        "ЯМЗ-236М2",
        "Как проверить и отрегулировать зазоры клапанов?",
    )


def test_valve_diagnostic_rejects_warm_work_as_selected_alternative():
    operation, repair = valve_chat_fixtures()
    original = make_applicable_result(operation)
    answer = (
        "РЭ разрешает менее чем через 15 минут, РК — не ранее чем через 15 минут. "
        "Допуски 0,20–0,35 мм и 0,20–0,40 мм относятся к проверкам после "
        "проворачивания. Работы выполнять только на холодном двигателе или менее "
        "чем через 15 минут. Обратитесь к производителю."
    )
    result = original.model_copy(
        update={
            "answer": answer,
            "evidence": (
                *original.evidence,
                EvidenceItem(kind="numeric", subject="15 мин", sources=(source(operation),)),
                EvidenceItem(kind="numeric", subject="0,20 мм", sources=(source(operation),)),
                EvidenceItem(kind="numeric", subject="0,35 мм", sources=(source(operation),)),
                EvidenceItem(kind="numeric", subject="0,40 мм", sources=(source(repair),)),
            ),
            "sources": (source(operation), source(repair)),
        }
    )

    with pytest.raises(InsufficientApplicability):
        EvidenceValidator().validate_diagnostic(
            result,
            make_retrieval(hits=(operation, repair)),
            "ЯМЗ-236М2",
            anomaly_type="F01",
        )


def test_f12_installation_quote_does_not_justify_spare_part():
    hit = make_hit(text="Установите свечу зажигания с шайбой и проверьте её состояние.")
    original = make_applicable_result(hit)
    part = "Свеча зажигания"
    result = original.model_copy(
        update={
            "parts": (part,),
            "evidence": (
                *original.evidence,
                EvidenceItem(kind="part", subject=part, sources=original.sources),
            ),
        }
    )

    with pytest.raises(InsufficientApplicability):
        EvidenceValidator().validate_diagnostic(
            result,
            make_retrieval(hits=(hit,)),
            "ЯМЗ-236М2",
            anomaly_type="F12",
        )


def test_refusal_does_not_claim_absolute_absence_in_full_manual():
    result = AgentResult(
        outcome="insufficient_evidence",
        verdict="not_found",
        answer="Руководство не содержит такого узла.",
        sources=(),
    )

    with pytest.raises(AppError, match="доступном индексе"):
        EvidenceValidator().validate_chat(
            result,
            make_retrieval(hits=()),
            "ЯМЗ-236М2",
            "Есть ли квантовый гиперпривод?",
        )


def test_unique_evidence_subjects_align_without_changing_sources():
    hit = make_hit()
    result = make_applicable_result(hit)
    conclusion = "Новая формулировка вывода."
    procedure = "Новая формулировка процедуры."
    work = "Новая формулировка работы."
    original_sources = tuple(
        (item.kind, item.sources) for item in result.evidence
    )
    changed = result.model_copy(
        update={
            "conclusion": conclusion,
            "procedure": procedure,
            "works": (work,),
            "applicability": result.applicability.model_copy(
                update={"action": procedure}
            ),
        }
    )
    validator = EvidenceValidator()

    sanitized = validator.sanitize_diagnostic(
        changed,
        make_retrieval(hits=(hit,)),
        "ЯМЗ-236М2",
    )

    assert tuple(item.subject for item in sanitized.evidence) == (
        conclusion,
        procedure,
        work,
    )
    assert tuple((item.kind, item.sources) for item in sanitized.evidence) == original_sources
    assert validator.validate_diagnostic(
        sanitized,
        make_retrieval(hits=(hit,)),
        "ЯМЗ-236М2",
    )
