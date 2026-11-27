import asyncio
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from agent.models import AgentResult, DiagnosticInput, RetrievalResponse, SourceRef
from backend.adapters import TicketResult
from backend.errors import AppError
from backend.models import Diagnostic
from tests.support.factories import (
    ANOMALY_TITLE,
    make_applicable_result,
    make_retrieval,
)


class FakeML:
    def __init__(
        self,
        diagnostics: tuple[Diagnostic, ...],
        *,
        block_on: str | None = None,
    ) -> None:
        self._diagnostics = {
            (item.vehicle_id, item.session_id): item for item in diagnostics
        }
        self.calls: list[tuple[str, str]] = []
        self.block_on = block_on
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def diagnose(self, vehicle_id: str, session_id: str) -> Diagnostic:
        self.calls.append((vehicle_id, session_id))
        if session_id == self.block_on:
            self.started.set()
            await self.release.wait()
        try:
            return self._diagnostics[(vehicle_id, session_id)]
        except KeyError as exc:
            raise AppError(404, "CHECK_NOT_FOUND", "Проверка не найдена.") from exc


@dataclass(frozen=True)
class RetrievalCall:
    query: str
    engine_model: str
    vehicle_id: str
    session_id: str | None
    limit: int


class FakeRetrieval:
    def __init__(
        self,
        responses: tuple[RetrievalResponse, ...] | None = None,
        *,
        block_on: str | None = None,
    ) -> None:
        self._responses = responses
        self.calls: list[RetrievalCall] = []
        self.block_on = block_on
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    @property
    def index_build_id(self) -> str:
        if self._responses:
            return self._responses[0].index_build_id
        return "mock-index-v1"

    async def search(
        self,
        query: str,
        engine_model: str,
        vehicle_id: str,
        session_id: str | None,
        limit: int = 5,
        after: int = 1,
    ) -> RetrievalResponse:
        self.calls.append(
            RetrievalCall(query, engine_model, vehicle_id, session_id, limit)
        )
        if session_id == self.block_on:
            self.started.set()
            await self.release.wait()
        if self._responses is None:
            return make_retrieval(engine_model=engine_model)
        response = self._responses[min(len(self.calls) - 1, len(self._responses) - 1)]
        return response.model_copy(
            update={
                "engine_model": engine_model,
                "hits": response.hits[:limit],
            }
        )


class FakeAgent:
    def __init__(self, *, block_on_anomaly_title: str | None = None) -> None:
        self.diagnostic_calls: list[DiagnosticInput] = []
        self.answer_calls: list[str] = []
        self.block_on_anomaly_title = block_on_anomaly_title
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def diagnose(
        self,
        diagnostic: DiagnosticInput,
        retrieval: RetrievalResponse,
    ) -> AgentResult:
        self.diagnostic_calls.append(diagnostic)
        if diagnostic.anomaly_title == self.block_on_anomaly_title:
            self.started.set()
            await self.release.wait()
        if not retrieval.hits:
            return AgentResult(
                outcome="insufficient_evidence",
                verdict="not_found",
                answer="Применимая инструкция не найдена в доступном индексе.",
            )
        return make_applicable_result(retrieval.hits[0])

    async def answer(
        self,
        question: str,
        retrieval: RetrievalResponse,
    ) -> AgentResult:
        self.answer_calls.append(question)
        if not retrieval.hits:
            return AgentResult(
                outcome="insufficient_evidence",
                verdict="not_found",
                answer="Ответ в доступных руководствах не найден.",
            )
        hit = retrieval.hits[0]
        return AgentResult(
            outcome="answer",
            verdict="general_only",
            answer=f"Ответ по документу {hit.document}, страница {hit.page}.",
            sources=(
                SourceRef(
                    document=hit.document,
                    page=hit.page,
                    chunk_id=hit.chunk_id,
                ),
            ),
        )


class FakeTickets:
    def __init__(self, *, block: bool = False, error: AppError | None = None) -> None:
        self.submissions: list[dict[str, Any]] = []
        self.block = block
        self.error = error
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def submit(self, payload: dict[str, Any]) -> TicketResult:
        self.submissions.append(deepcopy(payload))
        if self.block:
            self.started.set()
            await self.release.wait()
        if self.error is not None:
            raise self.error
        return TicketResult(f"TKT-{len(self.submissions):04d}", "created")
