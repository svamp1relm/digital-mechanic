import pytest

from agent.models import AgentResult, EvidenceItem, SourceRef
from backend.errors import AppError
from backend.evidence import (
    EvidenceValidator,
    normalize_numeric_subject,
    normalize_quote,
    numeric_requirements,
    numeric_subject_covered,
    repair_quote,
)
from backend.tests.factories import (
    make_applicable_result,
    make_hit,
    make_retrieval,
)


def test_valid_evidence_produces_references():
    result = make_applicable_result()
    references = EvidenceValidator().validate_diagnostic(
        result, make_retrieval(), "ЯМЗ-236М2"
    )
    assert references
    assert all(source.quote for source in references)


def test_quote_repair_uses_ordered_bounded_ocr_recovery():
    text = "Отрегулировать тепловые\nзазоры в клапанном механизме."
    quote = "Отрегулировать тепловые зазоры в клапанном механизмъ."

    repaired = repair_quote(text, quote)

    assert repaired == normalize_quote(text)
    assert repair_quote(text, "Совершенно другой текст") is None


def test_quote_repair_rejects_reordered_actions_and_negation():
    text = "Затянуть болты. Не откручивать гайки."

    assert repair_quote(text, "Не откручивать болты. Затянуть гайки.") is None
    assert repair_quote(
        "Затянуть болты. Проверить гайки.",
        "Проверить болты. Затянуть гайки.",
    ) is None


def test_quote_repair_preserves_whitespace_normalization():
    assert repair_quote(
        "Проверьте узел. Давление 0,5 МПа.",
        "Проверьте\u00a0  узел. Давление 0,5 МПа.",
    ) == "Проверьте узел. Давление 0,5 МПа."


def test_foreign_engine_hit_is_rejected_before_agent():
    retrieval = make_retrieval(hits=(make_hit(engine_models=("ЯМЗ-536",)),))
    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_retrieval(retrieval, "ЯМЗ-236М2")
    assert error.value.code == "RAG_UNAVAILABLE"


def test_quote_from_another_chunk_is_rejected():
    hit = make_hit()
    result = make_applicable_result(hit)
    bad_source = result.evidence[0].sources[0].model_copy(
        update={"quote": "Текст из другого чанка"}
    )
    first = result.evidence[0].model_copy(update={"sources": (bad_source,)})
    result = result.model_copy(update={"evidence": (first, *result.evidence[1:])})

    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_diagnostic(
            result, make_retrieval(hits=(hit,)), "ЯМЗ-236М2"
        )
    assert error.value.code == "LLM_BAD_RESPONSE"


def test_invalid_sources_are_rejected_instead_of_silently_removed():
    hit = make_hit()
    original = make_applicable_result(hit)
    good_source = original.sources[0]
    bad_source = good_source.model_copy(update={"quote": "Не точная цитата"})
    result = original.model_copy(
        update={
            "sources": (bad_source, good_source),
            "evidence": tuple(
                item.model_copy(update={"sources": (bad_source, *item.sources)})
                for item in original.evidence
            ),
        }
    )

    with pytest.raises(AppError) as error:
        EvidenceValidator().sanitize_diagnostic(
            result, make_retrieval(hits=(hit,)), "ЯМЗ-236М2"
        )

    assert error.value.code == "LLM_BAD_RESPONSE"


def test_saved_draft_revalidation_uses_evidence_invalid():
    hit = make_hit()
    result = make_applicable_result(hit)
    bad_source = result.sources[0].model_copy(update={"quote": "Неверная цитата"})
    result = result.model_copy(update={"sources": (bad_source,)})

    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_diagnostic(
            result,
            make_retrieval(hits=(hit,)),
            "ЯМЗ-236М2",
            saved_draft=True,
        )
    assert error.value.status_code == 422
    assert error.value.code == "EVIDENCE_INVALID"


def test_every_work_requires_evidence():
    result = make_applicable_result()
    evidence = tuple(item for item in result.evidence if item.kind != "work")
    result = result.model_copy(update={"evidence": evidence})
    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_diagnostic(
            result, make_retrieval(), "ЯМЗ-236М2"
        )
    assert "работа" in error.value.message


def test_part_requires_own_evidence():
    original = make_applicable_result()
    result = original.model_copy(update={"parts": ("Форсунка",)})
    with pytest.raises(AppError):
        EvidenceValidator().validate_diagnostic(
            result, make_retrieval(), "ЯМЗ-236М2"
        )

    source = original.sources[0]
    part_evidence = EvidenceItem(kind="part", subject="Форсунка", sources=(source,))
    result = result.model_copy(update={"evidence": (*original.evidence, part_evidence)})
    references = EvidenceValidator().validate_diagnostic(
        result, make_retrieval(), "ЯМЗ-236М2"
    )
    assert references


def test_quote_normalization_only_changes_whitespace():
    hit = make_hit(text="Проверьте узел. Давление 0,5 МПа.")
    result = make_applicable_result(hit)
    source = SourceRef(
        document=hit.document,
        page=hit.page,
        chunk_id=hit.chunk_id,
        quote="Проверьте\u00a0  узел. Давление 0,5 МПа.",
    )
    evidence = tuple(
        item.model_copy(update={"sources": (source,)}) for item in result.evidence
    )
    result = result.model_copy(
        update={
            "sources": (source,),
            "evidence": evidence,
            "applicability": result.applicability.model_copy(
                update={"sources": (source,)}
            ),
        }
    )
    references = EvidenceValidator().validate_diagnostic(
        result, make_retrieval(hits=(hit,)), "ЯМЗ-236М2"
    )
    assert references == (source,)


def test_diagnostic_sources_require_exact_quote():
    hit = make_hit()
    original = make_applicable_result(hit)
    source = original.sources[0].model_copy(update={"quote": None})
    result = original.model_copy(update={"sources": (source,)})
    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_diagnostic(
            result, make_retrieval(hits=(hit,)), "ЯМЗ-236М2"
        )
    assert "точная цитата" in error.value.message


def make_numeric_result(hit, work, numeric_subjects, answer=None):
    original = make_applicable_result(hit)
    source = original.sources[0]
    evidence = tuple(
        item for item in original.evidence if item.kind != "work"
    ) + (
        EvidenceItem(kind="work", subject=work, sources=(source,)),
        *(
            EvidenceItem(kind="numeric", subject=subject, sources=(source,))
            for subject in numeric_subjects
        ),
    )
    return original.model_copy(
        update={
            "answer": answer or original.answer,
            "works": (work,),
            "evidence": evidence,
        }
    )


def test_numeric_norm_requires_and_accepts_own_evidence():
    hit = make_hit(text="Затянуть болты моментом 25 Н·м.")
    work = "Затянуть болты моментом 25 Н·м."
    retrieval = make_retrieval(hits=(hit,))
    result = make_numeric_result(hit, work, ())
    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_diagnostic(result, retrieval, "ЯМЗ-236М2")
    assert "число" in error.value.message

    result = make_numeric_result(hit, work, ("25 Н·м",))
    references = EvidenceValidator().validate_diagnostic(
        result, retrieval, "ЯМЗ-236М2"
    )
    assert references == (result.sources[0],)


def test_numeric_value_must_also_occur_in_supporting_quote():
    hit = make_hit(text="Затянуть болты моментом 25 Н·м.")
    result = make_numeric_result(
        hit,
        "Затянуть болты моментом 999 Н·м.",
        ("999 Н·м",),
    )

    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_diagnostic(
            result, make_retrieval(hits=(hit,)), "ЯМЗ-236М2"
        )

    assert error.value.code == "LLM_BAD_RESPONSE"
    assert error.value.details == {"missing_numeric": ["999 Н·м"]}


def test_numeric_range_requires_both_bounds_in_quote():
    hit = make_hit(text="Затянуть болты моментом 15 Н·м.")
    result = make_numeric_result(
        hit,
        "Затянуть болты моментом 12–15 Н·м.",
        ("12–15 Н·м",),
    )

    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_diagnostic(
            result, make_retrieval(hits=(hit,)), "ЯМЗ-236М2"
        )

    assert error.value.details == {"missing_numeric": ["12 Н·м"]}


def test_numeric_range_with_both_bounds_in_quote_is_accepted():
    hit = make_hit(text="Затянуть болты моментом 12 - 15 Н·м.")
    result = make_numeric_result(
        hit,
        "Затянуть болты моментом 12–15 Н·м.",
        ("12–15 Н·м",),
    )

    references = EvidenceValidator().validate_diagnostic(
        result, make_retrieval(hits=(hit,)), "ЯМЗ-236М2"
    )

    assert references == (result.sources[0],)


def test_numeric_requirement_in_answer_requires_evidence():
    hit = make_hit(text="Проверить топливную аппаратуру.")
    result = make_numeric_result(
        hit,
        "Выполнить проверку по руководству.",
        (),
        answer="Выждать 15 минут перед проверкой.",
    )

    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_diagnostic(
            result, make_retrieval(hits=(hit,)), "ЯМЗ-236М2"
        )

    assert error.value.details == {"missing_numeric": ["15 мин"]}


def test_ml_and_service_numbers_do_not_require_manual_evidence():
    hit = make_hit()
    result = make_numeric_result(
        hit,
        "Выполнить проверку по руководству.",
        (),
        answer="confidence=0.82, anomaly_score=0.67, F01, PDF 270, revision 2.",
    )

    assert EvidenceValidator().validate_diagnostic(
        result, make_retrieval(hits=(hit,)), "ЯМЗ-236М2"
    )


def test_numeric_subject_normalization_preserves_values():
    assert normalize_numeric_subject("120–150 Н·м") == "120-150 Н·м"
    assert normalize_numeric_subject("0,25 - 0,30 мм") == "0,25-0,30 мм"
    assert normalize_numeric_subject("15 минут") == "15 мин"
    assert numeric_subject_covered("0,30 мм", {"0,25-0,30 мм"})
    assert numeric_subject_covered("150 Н·м", {"120-150 Н·м"})
    assert not numeric_subject_covered("0,31 мм", {"0,25-0,30 мм"})
    assert not numeric_subject_covered("150 Н·м", {"120-150 кгс·м"})
    assert numeric_requirements("12 - 15 кгс·м") == {"12 кгс·м", "15 кгс·м"}
    assert numeric_requirements("0,25–0,30 мм") == {"0,25 мм", "0,30 мм"}


def test_numeric_requirement_preserves_full_unit():
    assert numeric_requirements("Выждать 25 мин и затянуть 25 Н·м.") == {
        "25 мин",
        "25 Н·м",
    }


def test_ml_percent_context_and_regular_words_are_not_numeric_norms():
    assert numeric_requirements(
        "confidence=82%; уверенность модели 90%; anomaly_score=67%"
    ) == set()
    assert numeric_requirements("Для 2 модификаций и 2 месяцев") == set()
    assert numeric_requirements("Допустимый износ 25%") == {"25 %"}
    assert numeric_requirements("Давление 0,25–0,30 МПа") == {
        "0,25 МПа",
        "0,30 МПа",
    }


def test_contradictory_retrieval_outcome_is_rejected():
    retrieval = make_retrieval(hits=(), outcome="candidates")
    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_retrieval(retrieval, "ЯМЗ-236М2")
    assert error.value.code == "RAG_UNAVAILABLE"


def test_chat_source_must_come_from_same_retrieval():
    retrieval = make_retrieval()
    result = AgentResult(
        outcome="answer",
        verdict="general_only",
        answer="Ответ",
        sources=(
            SourceRef(
                document="236.01.01 РК",
                page=10,
                chunk_id="unknown-chunk",
            ),
        ),
    )
    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_chat(result, retrieval, "ЯМЗ-236М2")
    assert error.value.code == "LLM_BAD_RESPONSE"



def test_force_range_requires_both_bounds_in_quote():
    hit = make_hit(text="Проверить ремень, нажав с усилием 39,2–41,2 Н.")
    work = "Нажать на ремень с усилием 39,2–41,2 Н."
    result = make_numeric_result(hit, work, ("39,2 Н", "41,2 Н"))

    assert numeric_requirements(work) == {"39,2 Н", "41,2 Н"}
    assert EvidenceValidator().validate_diagnostic(
        result,
        make_retrieval(hits=(hit,)),
        "ЯМЗ-236М2",
        anomaly_type="F04",
    )


def test_f04_unsupported_force_is_rejected():
    hit = make_hit(text="Нажать с усилием 41,2 Н.")
    result = make_numeric_result(
        hit,
        "Нажать с усилием 39,2–41,2 Н.",
        ("39,2 Н", "41,2 Н"),
    )

    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_diagnostic(
            result,
            make_retrieval(hits=(hit,)),
            "ЯМЗ-236М2",
            anomaly_type="F04",
        )

    assert error.value.code == "LLM_BAD_RESPONSE"
    assert error.value.details == {"missing_numeric": ["39,2 Н"]}


def test_newton_metre_alias_does_not_accept_force_unit():
    hit = make_hit(text="Затянуть болты моментом 25 Н.")
    result = make_numeric_result(hit, "Затянуть болты моментом 25 Нм.", ("25 Нм",))

    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_diagnostic(
            result, make_retrieval(hits=(hit,)), "ЯМЗ-236М2"
        )

    assert error.value.code == "LLM_BAD_RESPONSE"
    assert error.value.details == {"missing_numeric": ["25 Н·м"]}


def test_kgf_range_is_validated_as_technical_unit():
    hit = make_hit(text="Нажать с усилием 40–45 кгс.")
    result = make_numeric_result(
        hit,
        "Нажать с усилием 40–45 кгс.",
        ("40 кгс", "45 кгс"),
    )

    assert EvidenceValidator().validate_diagnostic(
        result, make_retrieval(hits=(hit,)), "ЯМЗ-236М2"
    )



def test_valve_chat_requires_order_and_both_conflict_sources():
    operation_hit = make_hit(
        chunk_id="operation",
        document="236-3902150-Б РЭ",
        page=31,
        text="Регулировать менее чем через 15 минут на холодном двигателе. Диапазон 0,20-0,35 мм.",
    )
    repair_hit = make_hit(
        chunk_id="repair",
        document="236.01.01 РК",
        page=271,
        text="Не ранее чем через 15 минут. Порядок 1-4-2-5-3-6. Диапазон 0,20-0,40 мм.",
    )
    sources = tuple(
        SourceRef(
            document=hit.document,
            page=hit.page,
            chunk_id=hit.chunk_id,
            quote=hit.text,
        )
        for hit in (operation_hit, repair_hit)
    )
    result = AgentResult(
        outcome="answer",
        verdict="general_only",
        answer=(
            "Клапанов регулировать на холодном двигателе: менее чем через 15 минут "
            "или не ранее чем через 15 минут. Диапазоны 0,20-0,40 и 0,20-0,35. "
            "Порядок 1–4–2–5–3–6."
        ),
        sources=sources,
    )

    assert EvidenceValidator().validate_chat(
        result,
        make_retrieval(hits=(operation_hit, repair_hit)),
        "ЯМЗ-236М2",
    ) is None


def test_valve_chat_rejects_missing_cylinder_order_source():
    hit = make_hit(
        text="Не ранее чем через 15 минут. Порядок регулировки клапанов.",
    )
    source = SourceRef(
        document=hit.document,
        page=hit.page,
        chunk_id=hit.chunk_id,
        quote=hit.text,
    )
    result = AgentResult(
        outcome="answer",
        verdict="general_only",
        answer="Клапанов регулировать в порядке 1–4–2–5–3–6.",
        sources=(source,),
    )

    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_chat(
            result, make_retrieval(hits=(hit,)), "ЯМЗ-236М2"
        )

    assert error.value.details == {"missing_claims": ["cylinder_order"]}



def test_valve_chat_rejects_gap_ranges_from_same_chunk():
    hit = make_hit(text="Диапазоны 0,20-0,35 мм и 0,20-0,40 мм.")
    source = SourceRef(
        document=hit.document,
        page=hit.page,
        chunk_id=hit.chunk_id,
        quote=hit.text,
    )
    result = AgentResult(
        outcome="answer",
        verdict="general_only",
        answer="Диапазоны 0,20-0,35 и 0,20-0,40 конфликтуют.",
        sources=(source, source),
    )

    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_chat(
            result, make_retrieval(hits=(hit,)), "ЯМЗ-236М2"
        )

    assert error.value.details == {"missing_claims": ["gap_conflict_sources"]}
