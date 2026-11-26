from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from .models import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    SCORE_DIRECTION,
    SCORE_RANGE,
    SEARCH_CONFIG_ID,
    Chunk,
    DiagnosticContext,
    RetrievalRequest,
    RetrievalResponse,
)


@dataclass(frozen=True, slots=True)
class SearchConfig:
    search_config_id: str = SEARCH_CONFIG_ID
    default_limit: int = DEFAULT_LIMIT
    maximum_limit: int = MAX_LIMIT
    score_direction: str = SCORE_DIRECTION
    score_minimum: float = SCORE_RANGE[0]
    score_maximum: float = SCORE_RANGE[1]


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
