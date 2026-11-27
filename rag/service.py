from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .models import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    SCORE_DIRECTION,
    SCORE_RANGE,
    SEARCH_CONFIG_ID,
    Chunk,
    DiagnosticContext,
    RetrievalHit,
    RetrievalRequest,
    RetrievalResponse,
    make_chunk_id,
)

REAL_SEARCH_CONFIG_ID = "lexical-idf-coverage-v1-l5-m20-t0.50"
CANDIDATE_THRESHOLD = 0.50
SCORE_WARNING = (
    "Score — взвешенное лексическое покрытие запроса в диапазоне [0, 1], "
    "а не confidence или вероятность правильности; "
    "порог 0.50 только отбирает кандидатов."
)
NO_CANDIDATES_WARNING = (
    "no_candidates не доказывает отсутствие инструкции; проверьте OCR и выполните "
    "фиксированные повторные запросы с тем же фильтром двигателя."
)


@dataclass(frozen=True, slots=True)
class SearchConfig:
    search_config_id: str = SEARCH_CONFIG_ID
    default_limit: int = DEFAULT_LIMIT
    maximum_limit: int = MAX_LIMIT
    score_direction: str = SCORE_DIRECTION
    score_minimum: float = SCORE_RANGE[0]
    score_maximum: float = SCORE_RANGE[1]
    candidate_threshold: float = 0.0


class MockRAGService:
    def __init__(
        self,
        chunks: Iterable[Chunk] | None = None,
        *,
        index_build_id: str | None = None,
        document_page_counts: dict[str, int] | None = None,
    ) -> None:
        if chunks is None:
            from .mock_data import (
                DOCUMENT_PAGE_COUNTS,
                INDEX_BUILD_ID,
                MOCK_CHUNKS,
            )

            chunks = MOCK_CHUNKS
            index_build_id = INDEX_BUILD_ID
            document_page_counts = DOCUMENT_PAGE_COUNTS
        self._chunks = tuple(chunks)
        self._by_id = {chunk.chunk_id: chunk for chunk in self._chunks}
        if len(self._by_id) != len(self._chunks):
            raise ValueError("chunk_id values must be unique")
        if not index_build_id or not index_build_id.strip():
            raise ValueError("index_build_id must be non-empty")
        self.index_build_id = index_build_id
        self.document_page_counts = dict(document_page_counts or {})
        self.search_config = SearchConfig()

    @staticmethod
    def _tokens(value: str) -> frozenset[str]:
        return frozenset(re.findall(r"[^\W_]+", value.casefold(), flags=re.UNICODE))

    def retrieve(self, request: RetrievalRequest) -> RetrievalResponse:
        query_tokens = self._tokens(request.query)
        if not query_tokens:
            raise ValueError("query must contain searchable characters")

        filtered = (
            chunk
            for chunk in self._chunks
            if request.engine_model in chunk.engine_models
        )
        scored: list[tuple[float, Chunk]] = []
        for chunk in filtered:
            chunk_tokens = self._tokens(chunk.text)
            matched = len(query_tokens & chunk_tokens)
            if matched:
                scored.append((round(matched / len(query_tokens), 6), chunk))

        scored.sort(key=lambda item: (-item[0], item[1].chunk_id))
        hits = tuple(chunk.to_hit(score) for score, chunk in scored[: request.limit])
        return RetrievalResponse(
            index_build_id=self.index_build_id,
            engine_model=request.engine_model,
            hits=hits,
            outcome="candidates" if hits else "no_candidates",
            search_config_id=self.search_config.search_config_id,
            limit=request.limit,
        )

    def search(
        self,
        query: str,
        *,
        engine_model: str,
        vehicle_id: str,
        session_id: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> RetrievalResponse:
        return self.retrieve(
            RetrievalRequest(
                query=query,
                engine_model=engine_model,
                vehicle_id=vehicle_id,
                session_id=session_id,
                limit=limit,
            )
        )

    def get_chunk(self, chunk_id: str) -> Chunk | None:
        return self._by_id.get(chunk_id)


class IndexedRAGService:
    def __init__(
        self,
        chunks: Iterable[Chunk],
        *,
        index_build_id: str,
        document_page_counts: dict[str, int],
        manifest: dict[str, Any] | None = None,
    ) -> None:
        self._chunks = tuple(chunks)
        self._by_id = {chunk.chunk_id: chunk for chunk in self._chunks}
        if len(self._by_id) != len(self._chunks):
            raise ValueError("chunk_id values must be unique")
        if not index_build_id or not index_build_id.strip():
            raise ValueError("index_build_id must be non-empty")
        self.index_build_id = index_build_id
        self.document_page_counts = dict(document_page_counts)
        self.manifest = dict(manifest or {})
        self.search_config = SearchConfig(
            search_config_id=REAL_SEARCH_CONFIG_ID,
            candidate_threshold=CANDIDATE_THRESHOLD,
        )
        self._document_chunks: dict[str, tuple[Chunk, ...]] = {}
        for doc_id in {chunk.doc_id for chunk in self._chunks}:
            self._document_chunks[doc_id] = tuple(
                sorted(
                    (chunk for chunk in self._chunks if chunk.doc_id == doc_id),
                    key=lambda chunk: (chunk.page, chunk.chunk_index, chunk.chunk_id),
                )
            )
        document_frequency: Counter[str] = Counter()
        for chunk in self._chunks:
            document_frequency.update(self._tokens(chunk.text))
        chunk_count = len(self._chunks)
        self._idf = {
            token: math.log((chunk_count + 1) / (frequency + 1)) + 1.0
            for token, frequency in document_frequency.items()
        }

    @classmethod
    def from_directory(cls, path: str | Path) -> IndexedRAGService:
        index_path = Path(path)
        manifest = json.loads(
            (index_path / "manifest.json").read_text(encoding="utf-8")
        )
        documents = {document["doc_id"]: document for document in manifest["documents"]}
        chunks: list[Chunk] = []
        with (index_path / "chunks.jsonl").open(encoding="utf-8") as source:
            for line in source:
                if not line.strip():
                    continue
                item = json.loads(line)
                chunk = Chunk(
                    chunk_id=item["chunk_id"],
                    text=item["text"],
                    doc_id=item["doc_id"],
                    document=item["document"],
                    doc_title=item["doc_title"],
                    page=item["page"],
                    engine_models=tuple(item["engine_models"]),
                    extraction_method=item["extraction_method"],
                    chunk_index=item["chunk_index"],
                    section_path=tuple(item.get("section_path", ())),
                )
                document = documents.get(chunk.doc_id)
                if document is None:
                    raise ValueError(f"unknown doc_id in chunks: {chunk.doc_id}")
                if not 1 <= chunk.page <= document["page_count"]:
                    raise ValueError(f"page outside source document: {chunk.chunk_id}")
                expected_id = make_chunk_id(
                    doc_id=chunk.doc_id,
                    source_sha256=document["source_sha256"],
                    page=chunk.page,
                    chunk_index=chunk.chunk_index,
                    text=chunk.text,
                )
                if chunk.chunk_id != expected_id:
                    raise ValueError(
                        f"invalid deterministic chunk_id: {chunk.chunk_id}"
                    )
                chunks.append(chunk)
        if len(chunks) != manifest["chunk_count"]:
            raise ValueError("chunk_count differs from chunks.jsonl")
        return cls(
            chunks,
            index_build_id=manifest["index_build_id"],
            document_page_counts={
                doc_id: document["page_count"] for doc_id, document in documents.items()
            },
            manifest=manifest,
        )

    @staticmethod
    def _tokens(value: str) -> frozenset[str]:
        tokens = re.findall(r"[^\W_]+", value.casefold(), flags=re.UNICODE)
        return frozenset(
            stem
            for token in tokens
            if token not in _STOP_WORDS and len(token) > 1
            if (stem := _stem(token)) not in _STOP_WORDS
        )

    def retrieve(self, request: RetrievalRequest) -> RetrievalResponse:
        query_tokens = self._tokens(request.query)
        if not query_tokens:
            raise ValueError("query must contain searchable characters")
        weights = {token: self._idf.get(token, 1.0) for token in query_tokens}
        total_weight = sum(weights.values())
        filtered = (
            chunk
            for chunk in self._chunks
            if request.engine_model in chunk.engine_models
        )
        scored: list[tuple[float, Chunk]] = []
        for chunk in filtered:
            chunk_tokens = self._tokens(chunk.text)
            matched_weight = sum(
                weight for token, weight in weights.items() if token in chunk_tokens
            )
            if not matched_weight:
                continue
            score = round(matched_weight / total_weight, 6)
            if score >= self.search_config.candidate_threshold:
                scored.append((score, chunk))
        scored.sort(key=lambda item: (-item[0], item[1].chunk_id))
        hits = tuple(chunk.to_hit(score) for score, chunk in scored[: request.limit])
        warnings = [SCORE_WARNING]
        if not hits:
            warnings.append(NO_CANDIDATES_WARNING)
        return RetrievalResponse(
            index_build_id=self.index_build_id,
            engine_model=request.engine_model,
            hits=hits,
            outcome="candidates" if hits else "no_candidates",
            search_config_id=self.search_config.search_config_id,
            limit=request.limit,
            warnings=tuple(warnings),
        )

    def search(
        self,
        query: str,
        *,
        engine_model: str,
        vehicle_id: str,
        session_id: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> RetrievalResponse:
        return self.retrieve(
            RetrievalRequest(
                query=query,
                engine_model=engine_model,
                vehicle_id=vehicle_id,
                session_id=session_id,
                limit=limit,
            )
        )

    def get_chunk(self, chunk_id: str) -> Chunk | None:
        return self._by_id.get(chunk_id)

    def get_neighbors(
        self,
        chunk_id: str,
        *,
        engine_model: str,
        before: int = 1,
        after: int = 1,
    ) -> tuple[RetrievalHit, ...]:
        chunk = self._by_id.get(chunk_id)
        if chunk is None:
            raise KeyError(chunk_id)
        if engine_model not in chunk.engine_models:
            raise ValueError("chunk does not belong to the requested engine")
        if (
            isinstance(before, bool)
            or isinstance(after, bool)
            or not isinstance(before, int)
            or not isinstance(after, int)
            or before < 0
            or after < 0
        ):
            raise ValueError("before and after must be non-negative integers")
        sequence = self._document_chunks[chunk.doc_id]
        position = sequence.index(chunk)
        start = max(0, position - before)
        stop = min(len(sequence), position + after + 1)
        return tuple(
            replace(
                neighbor.to_hit(0.0),
                context_for=chunk_id,
            )
            for neighbor in sequence[start:stop]
            if neighbor.chunk_id != chunk_id and engine_model in neighbor.engine_models
        )

    def retrieve_with_neighbors(
        self,
        request: RetrievalRequest,
        *,
        before: int = 1,
        after: int = 1,
    ) -> RetrievalResponse:
        response = self.retrieve(request)
        candidate_ids = {hit.chunk_id for hit in response.hits}
        context: dict[str, RetrievalHit] = {}
        for hit in response.hits:
            for neighbor in self.get_neighbors(
                hit.chunk_id,
                engine_model=request.engine_model,
                before=before,
                after=after,
            ):
                if neighbor.chunk_id not in candidate_ids:
                    context[neighbor.chunk_id] = neighbor
        context_hits = tuple(sorted(context.values(), key=lambda hit: hit.chunk_id))
        warnings = response.warnings
        if context_hits:
            warnings += (
                "Хиты с context_for и score=0 — соседний контекст, "
                "а не найденные кандидаты.",
            )
        return replace(response, hits=response.hits + context_hits, warnings=warnings)


_STOP_WORDS = frozenset(
    {
        "а",
        "без",
        "более",
        "быть",
        "в",
        "во",
        "для",
        "до",
        "его",
        "если",
        "за",
        "и",
        "из",
        "или",
        "как",
        "какая",
        "какие",
        "какой",
        "каком",
        "какую",
        "к",
        "между",
        "на",
        "надо",
        "не",
        "нужно",
        "о",
        "об",
        "от",
        "по",
        "после",
        "при",
        "с",
        "со",
        "у",
        "что",
        "чтобы",
        "это",
        "этот",
    }
)

_SUFFIXES = (
    "иями",
    "ями",
    "ами",
    "ового",
    "евого",
    "ения",
    "ение",
    "ости",
    "ость",
    "ного",
    "его",
    "ого",
    "ных",
    "ых",
    "их",
    "ов",
    "ев",
    "ам",
    "ям",
    "ах",
    "ях",
    "ой",
    "ей",
    "ию",
    "ия",
    "ие",
    "ья",
    "ье",
    "ла",
    "ли",
    "ло",
    "ны",
    "на",
    "но",
    "ты",
    "та",
    "то",
    "ы",
    "и",
    "а",
    "я",
    "о",
    "е",
    "у",
    "ю",
    "ь",
)


_TOKEN_SYNONYMS = {
    "отрегулировать": "регулировк",
    "регулировать": "регулировк",
    "проверить": "проверк",
    "проверяйте": "проверк",
}


def _stem(token: str) -> str:
    if token in _TOKEN_SYNONYMS:
        return _TOKEN_SYNONYMS[token]
    if len(token) < 5 or any(character.isdigit() for character in token):
        return token
    for suffix in _SUFFIXES:
        if token.endswith(suffix) and len(token) - len(suffix) >= 4:
            return token[: -len(suffix)]
    return token


def build_diagnostic_requests(
    context: DiagnosticContext,
    *,
    vehicle_id: str,
    engine_model: str,
    limit: int = DEFAULT_LIMIT,
) -> tuple[RetrievalRequest, ...]:
    queries = (context.anomaly_title, f"{context.anomaly_title} {context.description}")
    return tuple(
        RetrievalRequest(
            query=query,
            engine_model=engine_model,
            vehicle_id=vehicle_id,
            session_id=context.session_id,
            limit=limit,
        )
        for query in queries
    )
