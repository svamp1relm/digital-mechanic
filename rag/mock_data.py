from __future__ import annotations

import hashlib
from typing import Any

from .models import (
    Chunk,
    DiagnosticContext,
    RetrievalResponse,
    SourceRef,
    make_chunk_id,
)

INDEX_BUILD_ID = "mock-g1-no-pdf-v1"
MOCK_SOURCE_SHA256 = hashlib.sha256(b"rag-g1-synthetic-chunks-no-pdf").hexdigest()
VEHICLE_ID = "E609YT178"
ENGINE_MODEL = "ЯМЗ-536"
FOREIGN_ENGINE_MODEL = "ЯМЗ-236М2"

DOCUMENT_PAGE_COUNTS = {
    "yamz536-repair": 603,
    "yamz236-repair": 287,
}


def _chunk(
    *,
    doc_id: str,
    document: str,
    doc_title: str,
    page: int,
    chunk_index: int,
    engine_models: tuple[str, ...],
    text: str,
) -> Chunk:
    return Chunk(
        chunk_id=make_chunk_id(
            doc_id=doc_id,
            source_sha256=MOCK_SOURCE_SHA256,
            page=page,
            chunk_index=chunk_index,
            text=text,
        ),
        text=text,
        doc_id=doc_id,
        document=document,
        doc_title=doc_title,
        page=page,
        engine_models=engine_models,
        extraction_method="text",
        chunk_index=chunk_index,
        section_path=("G1 synthetic fixture",),
    )


COMPRESSOR_CHUNK = _chunk(
    doc_id="yamz536-repair",
    document="536.01.02 РК",
    doc_title="Руководство по ремонту ЯМЗ-536 — синтетический G1 fixture",
    page=42,
    chunk_index=0,
    engine_models=(ENGINE_MODEL,),
    text=(
        "Проверьте компрессор пневмотормозов и привод агрегатов. "
        "Осмотрите кронштейн компрессора, затяните болты крепления моментом 25 Н·м."
    ),
)

CONTINUATION_CHUNK = _chunk(
    doc_id="yamz536-repair",
    document="536.01.02 РК",
    doc_title="Руководство по ремонту ЯМЗ-536 — синтетический G1 fixture",
    page=43,
    chunk_index=0,
    engine_models=(ENGINE_MODEL,),
    text=(
        "После затяжки болтов проверьте давление в пневмосистеме. "
        "При повторном стуке компрессора остановите двигатель и выполните дефектовку привода."
    ),
)

GENERAL_INSPECTION_CHUNK = _chunk(
    doc_id="yamz536-repair",
    document="536.01.02 РК",
    doc_title="Руководство по ремонту ЯМЗ-536 — синтетический G1 fixture",
    page=44,
    chunk_index=0,
    engine_models=(ENGINE_MODEL,),
    text="Выполните общий осмотр двигателя и проверьте отсутствие внешних повреждений.",
)

UNRELATED_CHUNK = _chunk(
    doc_id="yamz536-repair",
    document="536.01.02 РК",
    doc_title="Руководство по ремонту ЯМЗ-536 — синтетический G1 fixture",
    page=90,
    chunk_index=0,
    engine_models=(ENGINE_MODEL,),
    text="Проверьте форсунку и давление топлива в синтетическом сценарии другого узла.",
)

FOREIGN_CHUNK = _chunk(
    doc_id="yamz236-repair",
    document="236.01.01 РК",
    doc_title="Руководство по ремонту ЯМЗ-236 — синтетический G1 fixture",
    page=77,
    chunk_index=0,
    engine_models=(FOREIGN_ENGINE_MODEL,),
    text=(
        "Проверьте компрессор и давление в пневмосистеме по процедуре, "
        "относящейся только к ЯМЗ-236М2."
    ),
)

MOCK_CHUNKS = (
    FOREIGN_CHUNK,
    UNRELATED_CHUNK,
    CONTINUATION_CHUNK,
    COMPRESSOR_CHUNK,
    GENERAL_INSPECTION_CHUNK,
)

MOCK_DIAGNOSTIC_CONTEXT = DiagnosticContext(
    session_id="S-0054",
    anomaly_type="F10",
    anomaly_title="Компрессор пневмотормозов, насос ГУР",
    signal_quality="good",
    description=(
        "Стук с частотой вращения компрессора в зоне привода агрегатов, "
        "давление в пневмосистеме не растёт, усилие на рулевом колесе выросло"
    ),
)


def valid_source_ref() -> SourceRef:
    return SourceRef(
        document=COMPRESSOR_CHUNK.document,
        page=COMPRESSOR_CHUNK.page,
        chunk_id=COMPRESSOR_CHUNK.chunk_id,
        quote="Осмотрите кронштейн компрессора, затяните болты крепления моментом 25 Н·м.",
    )


def continuation_source_ref() -> SourceRef:
    return SourceRef(
        document=CONTINUATION_CHUNK.document,
        page=CONTINUATION_CHUNK.page,
        chunk_id=CONTINUATION_CHUNK.chunk_id,
        quote="После затяжки болтов проверьте давление в пневмосистеме.",
    )


def foreign_source_ref() -> SourceRef:
    return SourceRef(
        document=FOREIGN_CHUNK.document,
        page=FOREIGN_CHUNK.page,
        chunk_id=FOREIGN_CHUNK.chunk_id,
        quote="Проверьте компрессор и давление в пневмосистеме",
    )


def quote_from_other_chunk_ref() -> SourceRef:
    return SourceRef(
        document=COMPRESSOR_CHUNK.document,
        page=COMPRESSOR_CHUNK.page,
        chunk_id=COMPRESSOR_CHUNK.chunk_id,
        quote="После затяжки болтов проверьте давление в пневмосистеме.",
    )


def unrelated_source_ref() -> SourceRef:
    return SourceRef(
        document=UNRELATED_CHUNK.document,
        page=UNRELATED_CHUNK.page,
        chunk_id=UNRELATED_CHUNK.chunk_id,
        quote="Проверьте форсунку и давление топлива",
    )


def mock_retrieval_response(
    query: str = "компрессор стук давление",
    *,
    limit: int = 5,
) -> RetrievalResponse:
    from .service import MockRAGService

    return MockRAGService().search(
        query,
        engine_model=ENGINE_MODEL,
        vehicle_id=VEHICLE_ID,
        session_id=MOCK_DIAGNOSTIC_CONTEXT.session_id,
        limit=limit,
    )


def mock_ticket_content() -> dict[str, Any]:
    return {
        "session_id": MOCK_DIAGNOSTIC_CONTEXT.session_id,
        "anomaly_type": MOCK_DIAGNOSTIC_CONTEXT.anomaly_type,
        "anomaly_title": MOCK_DIAGNOSTIC_CONTEXT.anomaly_title,
        "conclusion": "Синтетический G1: требуется проверка компрессора и привода агрегатов.",
        "urgency": "medium",
        "operations": [
            "Осмотреть кронштейн компрессора и проверить крепление.",
            "Проверить давление в пневмосистеме после затяжки.",
        ],
        "spare_parts": [],
        "references": [
            valid_source_ref().to_dict(),
            continuation_source_ref().to_dict(),
        ],
    }
