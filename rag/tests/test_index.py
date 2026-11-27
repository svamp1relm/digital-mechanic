from dataclasses import replace

from rag.build import BuildConfig, DocumentSpec, chunk_page_text, make_page_chunks
from rag.models import RetrievalRequest, SourceRef
from rag.service import CANDIDATE_THRESHOLD, IndexedRAGService
from rag.validation import SourceValidator

SPEC = DocumentSpec(
    doc_id="test-engine",
    document="TEST РК",
    title="Тестовое руководство",
    engine_models=("TEST-1",),
    source_file="data/manuals/test.pdf",
    page_count=3,
)
FOREIGN_SPEC = replace(
    SPEC,
    doc_id="foreign-engine",
    engine_models=("TEST-2",),
)
SOURCE_SHA256 = "a" * 64


def make_service() -> IndexedRAGService:
    chunks = (
        *make_page_chunks(
            SPEC,
            source_sha256=SOURCE_SHA256,
            page=1,
            extraction_method="text",
            text="Момент затяжки болтов крепления головки 25 Н·м.",
        ),
        *make_page_chunks(
            SPEC,
            source_sha256=SOURCE_SHA256,
            page=2,
            extraction_method="mixed",
            text="После затяжки проверить давление масла 400 кПа.",
        ),
        *make_page_chunks(
            FOREIGN_SPEC,
            source_sha256=SOURCE_SHA256,
            page=1,
            extraction_method="text",
            text="Момент затяжки болтов другого двигателя 50 Н·м.",
        ),
    )
    return IndexedRAGService(
        chunks,
        index_build_id="test-index",
        document_page_counts={"test-engine": 3, "foreign-engine": 3},
    )


def request(query: str = "момент затяжки", engine_model: str = "TEST-1"):
    return RetrievalRequest(
        query=query,
        engine_model=engine_model,
        vehicle_id="test-vehicle",
        limit=5,
    )


def test_real_search_filters_engine_and_applies_candidate_threshold():
    service = make_service()

    response = service.retrieve(request())
    empty = service.retrieve(request("отсутствующийтермин"))

    assert response.hits
    assert all("TEST-1" in hit.engine_models for hit in response.hits)
    assert all(hit.score >= CANDIDATE_THRESHOLD for hit in response.hits)
    assert all(hit.document == "TEST РК" for hit in response.hits)
    assert response.search_config_id.endswith("t0.50")
    assert response.warnings
    assert "не confidence" in response.warnings[0]
    assert empty.outcome == "no_candidates"
    assert "не доказывает отсутствие" in empty.warnings[-1]


def test_real_search_is_deterministic_and_does_not_fall_back():
    service = make_service()

    first = service.retrieve(request("момент давление"))
    second = service.retrieve(request("момент давление"))
    foreign = service.retrieve(request("момент", "TEST-2"))

    assert first == second
    assert list(first.hits) == sorted(
        first.hits,
        key=lambda hit: (-hit.score, hit.chunk_id),
    )
    assert len(foreign.hits) == 1
    assert foreign.hits[0].engine_models == ("TEST-2",)


def test_neighbors_cross_page_and_are_explicit_context_hits():
    service = make_service()
    response = service.retrieve(request())
    first = response.hits[0]

    neighbors = service.get_neighbors(
        first.chunk_id,
        engine_model="TEST-1",
        after=1,
    )
    expanded = service.retrieve_with_neighbors(request(), after=1)

    assert len(neighbors) == 1
    assert neighbors[0].page == 2
    assert neighbors[0].context_for == first.chunk_id
    context = [hit for hit in expanded.hits if hit.context_for]
    assert [hit.chunk_id for hit in context] == [neighbors[0].chunk_id]
    assert context[0].score == 0.0
    assert context[0].to_dict()["context_for"] == first.chunk_id
    assert expanded.limit == 5


def test_neighbor_quote_is_valid_only_for_its_own_chunk():
    service = make_service()
    response = service.retrieve_with_neighbors(request(), after=1)
    neighbor = next(hit for hit in response.hits if hit.context_for)
    source = SourceRef(
        document=neighbor.document,
        page=neighbor.page,
        chunk_id=neighbor.chunk_id,
        quote="проверить давление масла 400 кПа",
    )

    result = SourceValidator(service).validate_evidence_reference(
        source,
        response,
        engine_model="TEST-1",
    )

    assert result.valid


def test_chunking_is_deterministic_bounded_and_content_sensitive():
    text = "Первый абзац процедуры. " * 80 + "\n\n" + "Второй абзац. " * 80
    config = BuildConfig(max_chunk_chars=300, chunk_overlap_chars=40)

    first = make_page_chunks(
        SPEC,
        source_sha256=SOURCE_SHA256,
        page=3,
        extraction_method="ocr",
        text=text,
        config=config,
    )
    second = make_page_chunks(
        SPEC,
        source_sha256=SOURCE_SHA256,
        page=3,
        extraction_method="ocr",
        text=text,
        config=config,
    )
    changed = make_page_chunks(
        SPEC,
        source_sha256=SOURCE_SHA256,
        page=3,
        extraction_method="ocr",
        text=text + " Изменение.",
        config=config,
    )

    assert len(first) > 2
    assert first == second
    assert all(len(chunk.text) <= 300 for chunk in first)
    assert all(chunk.page == 3 for chunk in first)
    assert [chunk.chunk_index for chunk in first] == list(range(len(first)))
    assert first[0].chunk_id == changed[0].chunk_id
    assert first[-1].chunk_id != changed[-1].chunk_id
    assert len(chunk_page_text("", max_chars=300, overlap_chars=40)) == 0
