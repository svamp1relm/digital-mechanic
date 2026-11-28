import pytest

from agent.models import AgentResult, SourceRef
from backend.errors import AppError
from backend.evidence import EvidenceValidator
from backend.tests.factories import make_hit, make_retrieval


def source(hit, quote=None):
    return SourceRef(
        document=hit.document,
        page=hit.page,
        chunk_id=hit.chunk_id,
        quote=hit.text if quote is None else quote,
    )


def chat_result(answer, sources):
    return AgentResult(
        outcome="answer",
        verdict="general_only",
        answer=answer,
        sources=sources,
    )


def pressure_fixtures():
    wide = make_hit(
        chunk_id="pressure-wide",
        page=12,
        text="Общая таблица: давление в масляной системе, кПа при номинальных оборотах 400-730 (4-7,3).",
    )
    safe = make_hit(
        chunk_id="pressure-safe",
        page=267,
        text="Давление масла 400-700 кПа (4-7 кгс/см2) при номинальной частоте.",
    )
    operation = make_hit(
        chunk_id="pressure-operation",
        document="236-3902150-Б РЭ",
        page=19,
        text="На прогретом двигателе давление масла 400-700 кПа (4-7 кгс/см2) при 2100 об/мин.",
    )
    return wide, safe, operation


def test_pressure_conflict_requires_both_values_and_independent_sources():
    wide, safe, operation = pressure_fixtures()
    retrieval = make_retrieval(hits=(wide, safe, operation))
    result = chat_result(
        "В общей таблице указано 400–730 кПа; при номинальной частоте и на "
        "прогретом двигателе — 400–700 кПа. Безопасное правило 400–700 кПа; "
        "400 кПа — только нижняя граница этих диапазонов.",
        (source(wide), source(safe), source(operation)),
    )

    EvidenceValidator().validate_chat(
        result, retrieval, "ЯМЗ-236М2", "Какое давление масла нормально?"
    )

    incomplete = result.model_copy(update={"answer": "Безопасно ориентироваться на широкий предел."})
    with pytest.raises(AppError, match="Оба диапазона давления") as error:
        EvidenceValidator().validate_chat(
            incomplete, retrieval, "ЯМЗ-236М2", "Какое давление масла нормально?"
        )
    assert error.value.details["missing_claims"] == ["oil_pressure_conflict_sources"]

    outdated = result.model_copy(
        update={"answer": result.answer + " Вариант 400–730 кПа устаревший."}
    )
    with pytest.raises(AppError, match="Оба диапазона давления"):
        EvidenceValidator().validate_chat(
            outdated, retrieval, "ЯМЗ-236М2", "Какое давление масла нормально?"
        )


def test_pressure_conflict_rejects_single_chunk_for_both_ranges():
    wide, safe, operation = pressure_fixtures()
    combined = make_hit(
        chunk_id="combined",
        text="Давление 400-700 кПа и 400-730 кПа.",
    )
    retrieval = make_retrieval(hits=(wide, safe, operation, combined))
    result = chat_result(
        "400–700 кПа и 400–730 кПа; минимум 400 кПа, безопасно 400–700 кПа.",
        (source(combined),),
    )

    with pytest.raises(AppError, match="Оба диапазона давления"):
        EvidenceValidator().validate_chat(
            result, retrieval, "ЯМЗ-236М2", "Какое давление масла нормально?"
        )


def torque_fixtures():
    two = make_hit(
        chunk_id="torque-two",
        page=41,
        text="Затяжку производить с моментом 421-461 Н*м (43-47 кгс*м) последовательно в два приема.",
    )
    three = make_hit(
        chunk_id="torque-three",
        page=248,
        text="Затянуть не менее, чем в три приема, моментом от 421 до 461 Нм (от 42 до 46 кгс·м).",
    )
    rounded = make_hit(
        chunk_id="torque-rounded",
        page=68,
        document="236-3902150-Б РЭ",
        text="Момент затяжки Н·м (кгс·м) Вертикальные болты 430-470 (43-47).",
    )
    return two, three, rounded


def test_main_bearing_conflict_requires_torques_steps_and_team_rationale():
    two, three, rounded = torque_fixtures()
    retrieval = make_retrieval(hits=(two, three, rounded))
    result = chat_result(
        "РК 41: 421–461 Н·м (43–47 кгс·м), два приёма и ссылка на сборку; "
        "РК 248: 421–461 Н·м и несогласованные 42–46 кгс·м, не менее трёх приёмов; "
        "РЭ 68: 430–470 Н·м. Приоритет сборки — обоснование команды, не дословная "
        "норма заказчика. Консервативно: предварительная, промежуточная и окончательная затяжка.",
        (source(two), source(three), source(rounded)),
    )

    EvidenceValidator().validate_chat(
        result, retrieval, "ЯМЗ-236М2", "Как затягивать болты коренных подшипников?"
    )

    generic = result.model_copy(
        update={"answer": "Выбрать значения по руководству, ничего не смешивать."}
    )
    with pytest.raises(AppError, match="Момент, приёмы затяжки") as error:
        EvidenceValidator().validate_chat(
            generic, retrieval, "ЯМЗ-236М2", "Как затягивать болты коренных подшипников?"
        )
    assert error.value.details["missing_claims"] == ["main_bearing_conflict_sources"]

    refusal = AgentResult(
        outcome="insufficient_evidence",
        verdict="uncertain",
        answer="Не удалось полностью подтвердить нормативы и приёмы затяжки.",
        sources=(),
    )
    EvidenceValidator().validate_chat(
        refusal, retrieval, "ЯМЗ-236М2", "Как затягивать болты коренных подшипников?"
    )

    unsupported_refusal = refusal.model_copy(
        update={"answer": "Не удалось подтвердить момент 430–470 Н·м."}
    )
    with pytest.raises(AppError):
        EvidenceValidator().validate_chat(
            unsupported_refusal,
            retrieval,
            "ЯМЗ-236М2",
            "Как затягивать болты коренных подшипников?",
        )


def test_pressure_recovery_expands_exact_table_quote_to_unit_header():
    wide, safe, operation = pressure_fixtures()
    retrieval = make_retrieval(hits=(wide, safe, operation))
    result = chat_result(
        "В общей таблице указано 400–730 кПа; при номинальной частоте и на "
        "прогретом двигателе — 400–700 кПа. Безопасное правило 400–700 кПа; "
        "400 кПа — только нижняя граница этих диапазонов.",
        (
            source(wide, "при номинальных оборотах 400-730 (4-7,3)"),
            source(safe),
            source(operation),
        ),
    )
    validator = EvidenceValidator()

    recovered = validator.sanitize_diagnostic(result, retrieval, "ЯМЗ-236М2")

    assert recovered.sources[0].quote.startswith("кПа")
    assert "400-730" in recovered.sources[0].quote
    validator.validate_chat(
        recovered, retrieval, "ЯМЗ-236М2", "Какое давление масла нормально?"
    )


def test_torque_recovery_expands_exact_table_quote_to_unit_header():
    two, three, rounded = torque_fixtures()
    retrieval = make_retrieval(hits=(two, three, rounded))
    result = chat_result(
        "РК 41: 421–461 Н·м (43–47 кгс·м), два приёма и ссылка на сборку; "
        "РК 248: 421–461 Н·м и несогласованные 42–46 кгс·м, не менее трёх приёмов; "
        "РЭ 68: 430–470 Н·м. Приоритет сборки — обоснование команды. "
        "Консервативно: предварительная, промежуточная и окончательная затяжка.",
        (source(two), source(three), source(rounded, "430-470 (43-47)")),
    )
    validator = EvidenceValidator()

    recovered = validator.sanitize_diagnostic(result, retrieval, "ЯМЗ-236М2")

    assert "Н·м" in recovered.sources[-1].quote
    assert "430-470" in recovered.sources[-1].quote
    validator.validate_chat(
        recovered, retrieval, "ЯМЗ-236М2", "Как затягивать болты коренных подшипников?"
    )
