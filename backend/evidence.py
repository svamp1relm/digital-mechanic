import re

from agent.models import AgentResult, RetrievalResponse, SourceRef
from backend.errors import AppError


DOCUMENT_PAGE_COUNTS = {
    "236-3902150-Б РЭ": 172,
    "236.01.01 РК": 287,
    "536.3902150 РЭ": 285,
    "536.01.02 РК": 603,
    "Двигатели ЗМЗ-5234.10 со сцеплением. Руководство по ремонту": 158,
    "Руководство по эксплуатации, техническому обслуживанию и ремонту": 238,
}


def normalize_quote(value: str) -> str:
    return re.sub(r"\s+", " ", value.replace("\u00a0", " ")).strip()


class EvidenceValidator:
    def validate_retrieval(self, retrieval: RetrievalResponse, engine_model: str) -> None:
        if retrieval.engine_model != engine_model:
            raise AppError(
                503, "RAG_UNAVAILABLE", "Поиск вернул результат без нужного фильтра двигателя."
            )
        chunk_ids = set()
        for hit in retrieval.hits:
            if (
                engine_model not in hit.engine_models
                or hit.chunk_id in chunk_ids
                or hit.page > DOCUMENT_PAGE_COUNTS.get(hit.document, 0)
            ):
                raise AppError(
                    503,
                    "RAG_UNAVAILABLE",
                    "Поиск вернул кандидата с невалидными метаданными.",
                    retryable=True,
                )
            chunk_ids.add(hit.chunk_id)

    def validate_diagnostic(
        self,
        result: AgentResult,
        retrieval: RetrievalResponse,
        engine_model: str,
        *,
        saved_draft: bool = False,
    ) -> tuple[SourceRef, ...]:
        code = "EVIDENCE_INVALID" if saved_draft else "LLM_BAD_RESPONSE"
        status = 422 if saved_draft else 502
        self._validate_sources(
            result.sources, retrieval, engine_model, False, status, code
        )
        if result.verdict != "applicable":
            if saved_draft:
                raise AppError(status, code, "Применимость сохранённого проекта не подтверждена.")
            return ()
        if (
            result.outcome != "answer"
            or not result.conclusion
            or not result.conclusion.strip()
            or not result.procedure
            or not result.procedure.strip()
            or not result.works
            or any(not work.strip() for work in result.works)
            or any(not part.strip() for part in result.parts)
        ):
            raise AppError(status, code, "Содержание заявки неполное.")

        expected = {("conclusion", result.conclusion), ("procedure", result.procedure)}
        expected.update(("work", work) for work in result.works)
        expected.update(("part", part) for part in result.parts)
        actual = {(item.kind, item.subject) for item in result.evidence}
        if not expected.issubset(actual):
            raise AppError(
                status, code, "Не каждая работа, запчасть или вывод подтверждены источниками."
            )

        references: list[SourceRef] = []
        seen = set()
        for item in result.evidence:
            self._validate_sources(item.sources, retrieval, engine_model, True, status, code)
            for source in item.sources:
                key = (source.chunk_id, source.document, source.page, source.quote)
                if key not in seen:
                    references.append(source)
                    seen.add(key)
        if not references:
            raise AppError(status, code, "У заявки отсутствуют проверенные источники.")
        return tuple(references)

    def validate_chat(
        self, result: AgentResult, retrieval: RetrievalResponse, engine_model: str
    ) -> None:
        if not result.answer.strip():
            raise AppError(502, "LLM_BAD_RESPONSE", "Агент вернул пустой ответ.")
        self._validate_sources(
            result.sources, retrieval, engine_model, False, 502, "LLM_BAD_RESPONSE"
        )

    def _validate_sources(
        self,
        sources: tuple[SourceRef, ...],
        retrieval: RetrievalResponse,
        engine_model: str,
        require_quote: bool,
        status: int,
        code: str,
    ) -> None:
        hits = {hit.chunk_id: hit for hit in retrieval.hits}
        for source in sources:
            hit = hits.get(source.chunk_id)
            if (
                hit is None
                or source.document != hit.document
                or source.page != hit.page
                or engine_model not in hit.engine_models
                or hit.page > DOCUMENT_PAGE_COUNTS.get(hit.document, 0)
            ):
                raise AppError(status, code, "Источник не принадлежит разрешённым кандидатам.")
            if require_quote and (source.quote is None or not source.quote.strip()):
                raise AppError(status, code, "Для доказательства нужна точная цитата.")
            if source.quote is not None and normalize_quote(source.quote) not in normalize_quote(
                hit.text
            ):
                raise AppError(status, code, "Цитата не является подстрокой указанного чанка.")
