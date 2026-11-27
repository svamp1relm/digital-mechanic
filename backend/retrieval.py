from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path

from agent.models import RetrievalHit, RetrievalResponse
from backend.errors import AppError
from rag.models import RetrievalRequest
from rag.service import IndexedRAGService


def merge_diagnostic_responses(
    responses: tuple[RetrievalResponse, ...],
) -> RetrievalResponse:
    if not responses:
        raise ValueError("at least one retrieval response is required")
    context = {}
    selected = []
    selected_ids = set()
    warnings = []
    for response in responses:
        for warning in response.warnings:
            if warning not in warnings:
                warnings.append(warning)
        main_hits = sorted(
            (hit for hit in response.hits if hit.context_for is None),
            key=lambda hit: (-hit.score, hit.chunk_id),
        )
        candidates = main_hits[:2]
        if len(main_hits) > 2:
            first = main_hits[0]
            second = next(
                (
                    hit
                    for hit in main_hits[1:]
                    if (hit.document, hit.page) != (first.document, first.page)
                ),
                main_hits[1],
            )
            candidates = [first, second]
            for hit in main_hits:
                if (
                    (len(candidates) < 4 or abs(hit.score - second.score) <= 0.001)
                    and hit not in candidates
                    and all(
                        (hit.document, hit.page) != (chosen.document, chosen.page)
                        for chosen in candidates
                    )
                ):
                    candidates.append(hit)
        for hit in candidates[:4]:
            if hit.chunk_id not in selected_ids:
                selected.append(hit)
                selected_ids.add(hit.chunk_id)
        for hit in response.hits:
            if hit.context_for is not None:
                context[hit.chunk_id] = hit
    neighbors = sorted(
        (hit for hit in context.values() if hit.context_for in selected_ids),
        key=lambda hit: (hit.context_for or "", hit.page, hit.chunk_id),
    )
    first = responses[0]
    return RetrievalResponse(
        index_build_id=first.index_build_id,
        engine_model=first.engine_model,
        hits=(*selected, *neighbors),
        outcome="candidates" if selected else "no_candidates",
        search_config_id="merged-fixed-diagnostic-v3",
        warnings=tuple(warnings),
    )


def merge_chat_responses(
    responses: tuple[RetrievalResponse, ...],
) -> RetrievalResponse:
    merged = merge_diagnostic_responses(responses)
    main_hits = tuple(hit for hit in merged.hits if hit.context_for is None)
    neighbors = []
    seen_pages = set()
    pages_per_main: dict[str, int] = {}
    for hit in merged.hits:
        if hit.context_for is None:
            continue
        page_key = (hit.context_for, hit.document, hit.page)
        if page_key in seen_pages:
            continue
        if pages_per_main.get(hit.context_for, 0) >= 3:
            continue
        seen_pages.add(page_key)
        pages_per_main[hit.context_for] = pages_per_main.get(hit.context_for, 0) + 1
        neighbors.append(hit)
    return merged.model_copy(
        update={
            "hits": (*main_hits, *neighbors),
            "search_config_id": "merged-procedure-chat-v1",
        }
    )


class IndexedRAGAdapter:
    def __init__(
        self,
        index_path: Path,
        *,
        service: IndexedRAGService | None = None,
    ) -> None:
        self._index_path = index_path
        self._service = service
        self._index_build_id = (
            service.index_build_id if service is not None else self._read_build_id()
        )
        self._load_lock = threading.Lock()

    @property
    def index_build_id(self) -> str:
        return self._index_build_id

    async def search(
        self,
        query: str,
        engine_model: str,
        vehicle_id: str,
        session_id: str | None,
        limit: int = 5,
        after: int = 3,
    ) -> RetrievalResponse:
        try:
            return await asyncio.to_thread(
                self._search_sync,
                query,
                engine_model,
                vehicle_id,
                session_id,
                limit,
                after,
            )
        except AppError:
            raise
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            raise AppError(
                503,
                "RAG_UNAVAILABLE",
                "Поиск по реальному индексу руководств временно недоступен.",
                retryable=True,
            ) from exc

    def _search_sync(
        self,
        query: str,
        engine_model: str,
        vehicle_id: str,
        session_id: str | None,
        limit: int,
        after: int,
    ) -> RetrievalResponse:
        service = self._ensure_service()
        response = service.retrieve_with_neighbors(
            RetrievalRequest(
                query=query,
                engine_model=engine_model,
                vehicle_id=vehicle_id,
                session_id=session_id,
                limit=limit,
            ),
            after=after,
        )
        return RetrievalResponse(
            index_build_id=response.index_build_id,
            engine_model=response.engine_model,
            hits=tuple(
                RetrievalHit(
                    chunk_id=hit.chunk_id,
                    text=hit.text,
                    document=hit.document,
                    page=hit.page,
                    engine_models=hit.engine_models,
                    score=hit.score,
                    extraction_method=hit.extraction_method,
                    context_for=hit.context_for,
                )
                for hit in response.hits
            ),
            outcome=response.outcome,
            search_config_id=response.search_config_id,
            warnings=response.warnings,
        )

    def _ensure_service(self) -> IndexedRAGService:
        if self._service is not None:
            return self._service
        with self._load_lock:
            if self._service is None:
                try:
                    self._service = IndexedRAGService.from_directory(self._index_path)
                except (
                    OSError,
                    ValueError,
                    KeyError,
                    TypeError,
                    json.JSONDecodeError,
                ) as exc:
                    raise AppError(
                        503,
                        "RAG_UNAVAILABLE",
                        "Реальный RAG-индекс не найден или повреждён. "
                        "Выполните python -m rag.build.",
                        retryable=True,
                    ) from exc
                self._index_build_id = self._service.index_build_id
        return self._service

    def _read_build_id(self) -> str:
        try:
            manifest = json.loads(
                (self._index_path / "manifest.json").read_text(encoding="utf-8")
            )
            build_id = manifest["index_build_id"]
            return build_id if isinstance(build_id, str) and build_id else "invalid"
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            return "missing"
