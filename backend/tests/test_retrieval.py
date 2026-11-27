import json
from pathlib import Path

import pytest

from backend.errors import AppError
from backend.retrieval import IndexedRAGAdapter
from rag.models import Chunk, make_chunk_id
from rag.service import IndexedRAGService


def make_chunk(
    *,
    doc_id: str,
    document: str,
    page: int,
    text: str,
    engine_models: tuple[str, ...],
) -> Chunk:
    return Chunk(
        chunk_id=make_chunk_id(
            doc_id=doc_id,
            source_sha256=f"source-{doc_id}",
            page=page,
            chunk_index=0,
            text=text,
        ),
        text=text,
        doc_id=doc_id,
        document=document,
        doc_title=document,
        page=page,
        engine_models=engine_models,
        extraction_method="text",
        chunk_index=0,
    )


def make_service(chunks: tuple[Chunk, ...]) -> IndexedRAGService:
    return IndexedRAGService(
        chunks,
        index_build_id="real-index-test",
        document_page_counts={
            "yamz236-repair": 287,
            "yamz536-repair": 603,
        },
    )


@pytest.mark.anyio
async def test_real_adapter_preserves_engine_filter_quotes_and_neighbors(tmp_path):
    compressor = make_chunk(
        doc_id="yamz236-repair",
        document="236.01.01 РК",
        page=10,
        text="Проверьте компрессор. Затяните болты моментом 25 Н·м.",
        engine_models=("ЯМЗ-236М2",),
    )
    continuation = make_chunk(
        doc_id="yamz236-repair",
        document="236.01.01 РК",
        page=11,
        text="Проверьте давление после ремонта.",
        engine_models=("ЯМЗ-236М2",),
    )
    foreign = make_chunk(
        doc_id="yamz536-repair",
        document="536.01.02 РК",
        page=10,
        text="Проверьте компрессор другого двигателя.",
        engine_models=("ЯМЗ-536",),
    )
    adapter = IndexedRAGAdapter(
        tmp_path,
        service=make_service((compressor, continuation, foreign)),
    )

    response = await adapter.search(
        "компрессор", "ЯМЗ-236М2", "V-1", "S-1", limit=5
    )

    assert response.index_build_id == "real-index-test"
    assert response.outcome == "candidates"
    assert response.search_config_id.startswith("lexical-idf-coverage")
    assert all("ЯМЗ-236М2" in hit.engine_models for hit in response.hits)
    assert foreign.chunk_id not in {hit.chunk_id for hit in response.hits}
    assert continuation.chunk_id in {hit.chunk_id for hit in response.hits}
    hit = next(hit for hit in response.hits if hit.chunk_id == compressor.chunk_id)
    assert "25 Н·м" in hit.text
    assert hit.document == compressor.document
    assert hit.page == 10
    neighbor = next(hit for hit in response.hits if hit.chunk_id == continuation.chunk_id)
    assert neighbor.context_for == compressor.chunk_id
    assert any("не confidence" in warning for warning in response.warnings)


@pytest.mark.anyio
async def test_real_adapter_does_not_fallback_to_all_documents(tmp_path):
    chunk = make_chunk(
        doc_id="yamz236-repair",
        document="236.01.01 РК",
        page=10,
        text="Проверьте компрессор.",
        engine_models=("ЯМЗ-236М2",),
    )
    adapter = IndexedRAGAdapter(tmp_path, service=make_service((chunk,)))

    response = await adapter.search(
        "отсутствующийтермин", "ЯМЗ-236М2", "V-1", None
    )

    assert response.hits == ()
    assert response.outcome == "no_candidates"
    assert response.engine_model == "ЯМЗ-236М2"


@pytest.mark.anyio
async def test_real_adapter_loads_deterministic_index_from_directory(tmp_path):
    chunk = make_chunk(
        doc_id="yamz236-repair",
        document="236.01.01 РК",
        page=10,
        text="Проверьте компрессор.",
        engine_models=("ЯМЗ-236М2",),
    )
    manifest = {
        "index_build_id": "real-index-test",
        "chunk_count": 1,
        "documents": [
            {
                "doc_id": chunk.doc_id,
                "source_sha256": "source-yamz236-repair",
                "page_count": 287,
            }
        ],
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (tmp_path / "chunks.jsonl").write_text(
        json.dumps(chunk.to_dict(), ensure_ascii=False) + "\n", encoding="utf-8"
    )
    adapter = IndexedRAGAdapter(tmp_path)

    response = await adapter.search("компрессор", "ЯМЗ-236М2", "V-1", None)

    assert response.index_build_id == "real-index-test"
    assert response.hits[0].chunk_id == chunk.chunk_id


@pytest.mark.anyio
async def test_missing_real_index_is_rag_unavailable(tmp_path):
    adapter = IndexedRAGAdapter(tmp_path / "missing")
    with pytest.raises(AppError) as error:
        await adapter.search("компрессор", "ЯМЗ-236М2", "V-1", None)
    assert error.value.code == "RAG_UNAVAILABLE"
