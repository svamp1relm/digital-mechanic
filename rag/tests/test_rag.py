from dataclasses import replace

import pytest

from rag import (
    ENGINE_MODEL,
    FOREIGN_ENGINE_MODEL,
    INDEX_BUILD_ID,
    MOCK_DIAGNOSTIC_CONTEXT,
    VEHICLE_ID,
    DeclarativeToolSelector,
    MockRAGService,
    RetrievalRequest,
    SourceRef,
    SourceValidator,
    ToolContext,
    build_diagnostic_requests,
    continuation_source_ref,
    foreign_source_ref,
    make_chunk_id,
    mock_retrieval_response,
    mock_ticket_content,
    quote_from_other_chunk_ref,
    unrelated_source_ref,
    valid_source_ref,
)
from rag.mock_data import (
    COMPRESSOR_CHUNK,
    CONTINUATION_CHUNK,
    FOREIGN_CHUNK,
    MOCK_CHUNKS,
)


def compressor_response(**kwargs):
    return mock_retrieval_response(**kwargs)


def test_retrieval_filters_engine_before_returning_hits():
    response = compressor_response()

    assert response.outcome == "candidates"
    assert response.hits
    assert response.index_build_id == INDEX_BUILD_ID
    assert response.engine_model == ENGINE_MODEL
    assert all(ENGINE_MODEL in hit.engine_models for hit in response.hits)
    assert FOREIGN_CHUNK.chunk_id not in {hit.chunk_id for hit in response.hits}


def test_foreign_engine_never_falls_back_to_whole_index():
    service = MockRAGService()

    foreign = service.search(
        "компрессор давление",
        engine_model=FOREIGN_ENGINE_MODEL,
        vehicle_id="foreign-vehicle",
    )
    empty = service.search(
        "отсутствующийтермин",
        engine_model=ENGINE_MODEL,
        vehicle_id=VEHICLE_ID,
    )

    assert [hit.chunk_id for hit in foreign.hits] == [FOREIGN_CHUNK.chunk_id]
    assert all(FOREIGN_ENGINE_MODEL in hit.engine_models for hit in foreign.hits)
    assert empty.outcome == "no_candidates"
    assert empty.hits == ()


def test_hits_are_stably_sorted_and_limit_is_preserved():
    response = compressor_response(limit=1)

    assert response.limit == 1
    assert len(response.hits) == 1
    full_response = compressor_response()
    assert full_response.hits == tuple(
        sorted(full_response.hits, key=lambda hit: (-hit.score, hit.chunk_id))
    )
    assert response.search_config_id == "mock-token-overlap-v1"
    assert MockRAGService().search_config.score_direction == "higher_is_better"
    assert MockRAGService().search_config.score_minimum == 0.0
    assert MockRAGService().search_config.score_maximum == 1.0


@pytest.mark.parametrize("limit", [0, -1, 21, True])
def test_invalid_limit_is_rejected(limit):
    with pytest.raises(ValueError):
        RetrievalRequest(
            query="компрессор",
            engine_model=ENGINE_MODEL,
            vehicle_id=VEHICLE_ID,
            limit=limit,
        )


def test_chunk_id_is_deterministic_and_content_sensitive():
    repeated = make_chunk_id(
        doc_id="yamz536-repair",
        source_sha256="0" * 64,
        page=42,
        chunk_index=0,
        text=COMPRESSOR_CHUNK.text,
    )
    changed = make_chunk_id(
        doc_id="yamz536-repair",
        source_sha256="0" * 64,
        page=42,
        chunk_index=0,
        text=COMPRESSOR_CHUNK.text + " ",
    )

    assert repeated == make_chunk_id(
        doc_id="yamz536-repair",
        source_sha256="0" * 64,
        page=42,
        chunk_index=0,
        text=COMPRESSOR_CHUNK.text,
    )
    assert repeated != changed
    assert len({chunk.chunk_id for chunk in MOCK_CHUNKS}) == len(MOCK_CHUNKS)


def test_valid_evidence_source_passes():
    result = SourceValidator(MockRAGService()).validate_evidence_reference(
        valid_source_ref(),
        compressor_response(),
        engine_model=ENGINE_MODEL,
    )

    assert result.valid
    assert result.metadata_valid
    assert result.quote_valid
    assert result.issues == ()


def test_foreign_source_is_rejected_even_with_real_metadata_and_quote():
    result = SourceValidator(MockRAGService()).validate_evidence_reference(
        foreign_source_ref(),
        compressor_response(),
        engine_model=ENGINE_MODEL,
    )

    assert not result.valid
    assert not result.metadata_valid
    assert result.quote_valid
    assert "ENGINE_MISMATCH" in result.issue_codes
    assert "CHUNK_NOT_RETURNED" in result.issue_codes


def test_quote_from_another_chunk_is_rejected_but_metadata_stays_valid():
    result = SourceValidator(MockRAGService()).validate_evidence_reference(
        quote_from_other_chunk_ref(),
        compressor_response(),
        engine_model=ENGINE_MODEL,
    )

    assert not result.valid
    assert result.metadata_valid
    assert not result.quote_valid
    assert result.issue_codes == {"QUOTE_MISMATCH"}


def test_quote_normalization_only_changes_whitespace():
    validator = SourceValidator(MockRAGService())
    spaced = replace(
        valid_source_ref(),
        quote="Осмотрите\u00a0кронштейн   компрессора,\nзатяните болты крепления моментом 25 Н·м.",
    )
    changed_case = replace(valid_source_ref(), quote="осмотрите кронштейн компрессора")

    assert validator.validate_evidence_reference(
        spaced, compressor_response(), engine_model=ENGINE_MODEL
    ).valid
    normalized_case_result = validator.validate_evidence_reference(
        changed_case, compressor_response(), engine_model=ENGINE_MODEL
    )
    assert not normalized_case_result.valid
    assert normalized_case_result.metadata_valid
    assert normalized_case_result.issue_codes == {"QUOTE_MISMATCH"}


@pytest.mark.parametrize(
    ("changes", "expected_code"),
    [
        ({"document": "236.01.01 РК"}, "DOCUMENT_MISMATCH"),
        ({"page": COMPRESSOR_CHUNK.page + 1}, "PAGE_MISMATCH"),
        ({"chunk_id": "0" * 64}, "UNKNOWN_CHUNK"),
    ],
)
def test_source_metadata_tampering_is_rejected(changes, expected_code):
    result = SourceValidator(MockRAGService()).validate_evidence_reference(
        replace(valid_source_ref(), **changes),
        compressor_response(),
        engine_model=ENGINE_MODEL,
    )

    assert not result.valid
    assert expected_code in result.issue_codes


def test_chat_quote_is_optional_but_evidence_quote_is_required():
    source = replace(valid_source_ref(), quote=None)
    validator = SourceValidator(MockRAGService())

    chat_result = validator.validate_chat_reference(
        source, compressor_response(), engine_model=ENGINE_MODEL
    )
    evidence_result = validator.validate_evidence_reference(
        source, compressor_response(), engine_model=ENGINE_MODEL
    )

    assert chat_result.valid
    assert not evidence_result.valid
    assert evidence_result.issue_codes == {"QUOTE_REQUIRED"}


def test_cross_page_quote_cannot_be_attached_to_one_chunk():
    joined_quote = f"{COMPRESSOR_CHUNK.text} {CONTINUATION_CHUNK.text}"
    source = replace(valid_source_ref(), quote=joined_quote)

    result = SourceValidator(MockRAGService()).validate_evidence_reference(
        source, compressor_response(), engine_model=ENGINE_MODEL
    )

    assert not result.valid
    assert result.metadata_valid
    assert result.issue_codes == {"QUOTE_MISMATCH"}
    assert valid_source_ref().page != continuation_source_ref().page


def test_high_score_and_valid_unrelated_quote_do_not_select_prepare_ticket():
    response = MockRAGService().search(
        "форсунка давление",
        engine_model=ENGINE_MODEL,
        vehicle_id=VEHICLE_ID,
    )
    result = SourceValidator(MockRAGService()).validate_evidence_reference(
        unrelated_source_ref(), response, engine_model=ENGINE_MODEL
    )
    decision = DeclarativeToolSelector().select(
        ToolContext(
            intent="prepare_ticket",
            state="EVIDENCE_READY",
            evidence={
                "high_score",
                "references_valid",
                "operations_complete",
                "revision_current",
            },
        )
    )

    assert response.hits[0].score > 0
    assert result.valid
    assert not decision.allowed
    assert decision.candidate_tool is None


def test_diagnostic_requests_keep_session_filter_and_fixed_limit():
    requests = build_diagnostic_requests(
        MOCK_DIAGNOSTIC_CONTEXT,
        vehicle_id=VEHICLE_ID,
        engine_model=ENGINE_MODEL,
    )

    assert len(requests) == 2
    assert requests[0].query == MOCK_DIAGNOSTIC_CONTEXT.anomaly_title
    assert MOCK_DIAGNOSTIC_CONTEXT.description in requests[1].query
    assert all(request.session_id == "S-0054" for request in requests)
    assert all(request.engine_model == ENGINE_MODEL for request in requests)
    assert all(request.vehicle_id == VEHICLE_ID for request in requests)
    assert all(
        MOCK_DIAGNOSTIC_CONTEXT.anomaly_type not in request.query
        for request in requests
    )


def test_declarative_tool_selection_uses_intent_state_and_evidence():
    selector = DeclarativeToolSelector()
    base = {
        "intent": "diagnose",
        "state": "NO_CHECK",
        "evidence": {"vehicle_selected", "check_selected", "revision_current"},
        "anomaly_type": "F10",
    }

    first = selector.select(ToolContext(**base))
    other_fault = selector.select(ToolContext(**{**base, "anomaly_type": "F01"}))
    blocked = selector.select(
        ToolContext(
            **{**base, "evidence": {*base["evidence"], "operation_in_progress"}}
        )
    )

    assert first.candidate_tool == "diagnose"
    assert other_fault.candidate_tool == first.candidate_tool
    assert first.rule_id == "diagnose-selected-check"
    assert not blocked.allowed


def test_question_selects_retrieval_before_answer_and_answer_after_hits():
    selector = DeclarativeToolSelector()

    retrieval = selector.select(
        ToolContext(
            intent="question",
            state="DRAFT_READY",
            evidence={"engine_filter_ready", "revision_current"},
        )
    )
    answer = selector.select(
        ToolContext(
            intent="question",
            state="DRAFT_READY",
            evidence={"retrieval_hits", "revision_current"},
        )
    )

    assert retrieval.candidate_tool == "retrieve_manual"
    assert answer.candidate_tool == "answer_question"


def test_submit_requires_current_confirmation_and_draft():
    selector = DeclarativeToolSelector()
    evidence = {
        "applicable",
        "references_valid",
        "draft_current",
        "revision_current",
        "confirmed",
    }

    allowed = selector.select(
        ToolContext(intent="submit_ticket", state="DRAFT_READY", evidence=evidence)
    )
    stale = selector.select(
        ToolContext(
            intent="submit_ticket",
            state="DRAFT_READY",
            evidence=evidence - {"revision_current"},
        )
    )

    assert allowed.candidate_tool == "submit_ticket"
    assert not stale.allowed


def test_ticket_mock_uses_current_contract_field_names():
    content = mock_ticket_content()

    assert set(content) == {
        "session_id",
        "anomaly_type",
        "anomaly_title",
        "conclusion",
        "urgency",
        "operations",
        "spare_parts",
        "references",
    }
    assert content["session_id"] == "S-0054"
    assert content["anomaly_type"] == "F10"
    assert content["anomaly_title"] == "Компрессор пневмотормозов, насос ГУР"
    assert MOCK_DIAGNOSTIC_CONTEXT.signal_quality == "good"
    assert content["operations"]
    assert content["spare_parts"] == []
    assert content["references"]
    assert not {
        "fault_id",
        "diagnosis",
        "priority",
        "works",
        "parts",
        "source_pages",
    } & set(content)


def test_response_serializes_contract_fields_and_source_ref_null_quote():
    response = compressor_response().to_dict()
    source = SourceRef(
        document=COMPRESSOR_CHUNK.document,
        page=COMPRESSOR_CHUNK.page,
        chunk_id=COMPRESSOR_CHUNK.chunk_id,
    ).to_dict()

    assert set(response) == {
        "index_build_id",
        "engine_model",
        "hits",
        "outcome",
        "search_config_id",
        "limit",
    }
    assert isinstance(response["hits"], list)
    assert isinstance(response["hits"][0]["engine_models"], list)
    assert source["quote"] is None
