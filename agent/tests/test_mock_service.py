import pytest
from pydantic import ValidationError

from agent.models import DiagnosticInput, RetrievalHit, RetrievalResponse
from agent.service import MockAgentService


def hit() -> RetrievalHit:
    return RetrievalHit(
        chunk_id="chunk-1",
        text="Проверьте узел по руководству.",
        document="236.01.01 РК",
        page=10,
        engine_models=("ЯМЗ-236М2",),
        score=0.9,
        extraction_method="text",
    )


def retrieval(hits) -> RetrievalResponse:
    return RetrievalResponse(
        index_build_id="mock-index-v1",
        engine_model="ЯМЗ-236М2",
        hits=hits,
        outcome="candidates" if hits else "no_candidates",
        search_config_id="mock-search-v1",
    )


def diagnostic() -> DiagnosticInput:
    return DiagnosticInput(
        anomaly_type="F08",
        anomaly_title="Дизельная топливоподача",
        description="Резкий стук",
    )


@pytest.mark.anyio
async def test_diagnostic_mock_returns_complete_traceable_content():
    service = MockAgentService()
    result = await service.diagnose(diagnostic(), retrieval((hit(),)))
    assert result.outcome == "answer"
    assert result.verdict == "applicable"
    assert result.conclusion
    assert result.works
    assert result.sources[0].chunk_id == "chunk-1"
    assert result.sources[0].quote == hit().text
    subjects = {(item.kind, item.subject) for item in result.evidence}
    assert ("conclusion", result.conclusion) in subjects
    assert ("procedure", result.procedure) in subjects
    assert ("work", result.works[0]) in subjects


@pytest.mark.anyio
async def test_empty_context_is_explicit_insufficient_evidence():
    service = MockAgentService()
    diagnosis = await service.diagnose(diagnostic(), retrieval(()))
    answer = await service.answer("Вопрос", retrieval(()))
    assert diagnosis.outcome == "insufficient_evidence"
    assert diagnosis.verdict == "not_found"
    assert not diagnosis.evidence
    assert answer.outcome == "insufficient_evidence"
    assert "не найден" in answer.answer
    assert answer.sources == ()


@pytest.mark.anyio
async def test_chat_uses_only_retrieval_candidates():
    service = MockAgentService()
    candidate = hit()
    result = await service.answer("Что проверить?", retrieval((candidate,)))
    assert candidate.text in result.answer
    assert result.sources[0].chunk_id == candidate.chunk_id
    assert result.sources[0].document == candidate.document
    assert result.sources[0].page == candidate.page


def test_agent_schema_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        RetrievalResponse(
            index_build_id="mock-index-v1",
            engine_model="ЯМЗ-236М2",
            hits=(),
            outcome="no_candidates",
            search_config_id="mock-search-v1",
            invented_field="value",
        )
