import pytest

from agent.models import AgentResult, EvidenceItem, SourceRef
from backend.errors import AppError
from backend.evidence import EvidenceValidator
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
    result = result.model_copy(update={"sources": (source,), "evidence": evidence})
    references = EvidenceValidator().validate_diagnostic(
        result, make_retrieval(hits=(hit,)), "ЯМЗ-236М2"
    )
    assert references == (source,)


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
