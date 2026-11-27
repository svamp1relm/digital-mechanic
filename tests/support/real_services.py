from collections.abc import Callable
from pathlib import Path

import httpx

import backend.adapters
from agent.models import AgentResult, DiagnosticInput, RetrievalResponse, SourceRef
from stubs.mock_ml.app import app as real_ml_app
from stubs.mock_toir.app import app as real_toir_app
from tests.support.factories import make_applicable_result

ROOT = Path(__file__).resolve().parents[2]
REAL_INDEX_PATH = ROOT / "rag" / ".index"
REAL_DATA_PATH = ROOT / "data" / "vehicles.json"


class RealStubTransport(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self._ml = httpx.ASGITransport(app=real_ml_app)
        self._toir = httpx.ASGITransport(app=real_toir_app)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "mock-ml.test":
            return await self._ml.handle_async_request(request)
        if request.url.host == "mock-toir.test":
            return await self._toir.handle_async_request(request)
        raise httpx.ConnectError(f"Unexpected test host: {request.url.host}", request=request)


def install_real_stub_transport(monkeypatch) -> None:
    real_async_client = httpx.AsyncClient
    transport = RealStubTransport()

    def client_factory(*args, **kwargs):
        if kwargs.get("transport") is None:
            kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(backend.adapters.httpx, "AsyncClient", client_factory)


ResultMutation = Callable[[AgentResult, RetrievalResponse], AgentResult]


class DeterministicAgent:
    def __init__(self, *, mutate_diagnosis: ResultMutation | None = None) -> None:
        self._mutate_diagnosis = mutate_diagnosis
        self.last_retrieval: RetrievalResponse | None = None
        self.diagnostic_calls: list[DiagnosticInput] = []
        self.answer_calls: list[str] = []

    async def diagnose(
        self,
        diagnostic: DiagnosticInput,
        retrieval: RetrievalResponse,
    ) -> AgentResult:
        self.diagnostic_calls.append(diagnostic)
        self.last_retrieval = retrieval
        if not retrieval.hits:
            return AgentResult(
                outcome="insufficient_evidence",
                verdict="not_found",
                answer="Применимая инструкция не найдена в доступном индексе.",
            )
        result = make_applicable_result(retrieval.hits[0])
        if self._mutate_diagnosis is not None:
            result = self._mutate_diagnosis(result, retrieval)
        return result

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
