from typing import Protocol

from agent.models import (
    AgentResult,
    DiagnosticInput,
    EvidenceItem,
    RetrievalResponse,
    SourceRef,
)


class AgentService(Protocol):
    async def diagnose(
        self, diagnostic: DiagnosticInput, retrieval: RetrievalResponse
    ) -> AgentResult: ...

    async def answer(self, question: str, retrieval: RetrievalResponse) -> AgentResult: ...


class MockAgentService:
    def __init__(self) -> None:
        self.diagnostic_calls = 0
        self.answer_calls = 0

    @property
    def total_calls(self) -> int:
        return self.diagnostic_calls + self.answer_calls

    async def diagnose(
        self, diagnostic: DiagnosticInput, retrieval: RetrievalResponse
    ) -> AgentResult:
        self.diagnostic_calls += 1
        if not retrieval.hits:
            return AgentResult(
                outcome="insufficient_evidence",
                verdict="not_found",
                answer="Применимая инструкция не найдена в доступном индексе.",
            )

        hit = retrieval.hits[0]
        source = SourceRef(
            document=hit.document,
            page=hit.page,
            chunk_id=hit.chunk_id,
            quote=hit.text,
        )
        conclusion = (
            f"Зафиксировано отклонение: {diagnostic.anomaly_title}. "
            "Требуется дефектовка по применимому руководству."
        )
        procedure = "Выполнить проверку и ремонт по процедуре из руководства."
        work = f"Проверить узел «{diagnostic.anomaly_title}» по руководству."
        return AgentResult(
            outcome="answer",
            verdict="applicable",
            answer=(
                f"ML зафиксировала отклонение «{diagnostic.anomaly_title}»: "
                f"{diagnostic.description} Руководство задаёт проверку узла; "
                "до дефектовки окончательная причина не считается подтверждённой."
            ),
            conclusion=conclusion,
            procedure=procedure,
            works=(work,),
            evidence=(
                EvidenceItem(kind="conclusion", subject=conclusion, sources=(source,)),
                EvidenceItem(kind="procedure", subject=procedure, sources=(source,)),
                EvidenceItem(kind="work", subject=work, sources=(source,)),
            ),
            sources=(source,),
        )

    async def answer(self, question: str, retrieval: RetrievalResponse) -> AgentResult:
        self.answer_calls += 1
        if not retrieval.hits:
            return AgentResult(
                outcome="insufficient_evidence",
                verdict="not_found",
                answer="Ответ в доступных руководствах для выбранного двигателя не найден.",
            )
        hit = retrieval.hits[0]
        return AgentResult(
            outcome="answer",
            verdict="general_only",
            answer=f"По документу «{hit.document}», страница {hit.page}: {hit.text}",
            sources=(
                SourceRef(
                    document=hit.document,
                    page=hit.page,
                    chunk_id=hit.chunk_id,
                ),
            ),
        )
