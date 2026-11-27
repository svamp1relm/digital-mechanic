import re
from difflib import SequenceMatcher

from agent.models import AgentResult, RetrievalResponse, SourceRef
from backend.errors import AppError
from backend.numeric import (
    NUMERIC_UNIT,
    normalize_numeric_subject,
    normalize_quote,
    numeric_requirements,
    numeric_subject_covered,
)

DOCUMENT_PAGE_COUNTS = {
    "236-3902150-Б РЭ": 172,
    "236.01.01 РК": 287,
    "536.3902150 РЭ": 285,
    "536.01.02 РК": 603,
    "Двигатели ЗМЗ-5234.10 со сцеплением. Руководство по ремонту": 158,
    "Руководство по эксплуатации, техническому обслуживанию и ремонту": 238,
}

PROTECTED_NEGATIONS = {"не", "ни", "нет", "нельзя", "запрещено", "запрещается"}
PRESSURE_UNITS = {"МПа", "кПа", "Па", "бар", "кгс/см²"}


class InsufficientApplicability(Exception):
    pass


def _protected_quote_token(token: str) -> bool:
    return any(character.isdigit() for character in token) or token.casefold() in PROTECTED_NEGATIONS


def _token_distance(quote: list[str], candidate: list[str]) -> int:
    previous = list(range(len(candidate) + 1))
    for quote_index, quote_token in enumerate(quote, start=1):
        current = [quote_index]
        for candidate_index, candidate_token in enumerate(candidate, start=1):
            if quote_token == candidate_token:
                substitution = previous[candidate_index - 1]
            elif (
                not _protected_quote_token(quote_token)
                and not _protected_quote_token(candidate_token)
                and quote_token[0] == candidate_token[0]
                and SequenceMatcher(None, quote_token, candidate_token).ratio() >= 0.8
            ):
                substitution = previous[candidate_index - 1] + 1
            else:
                substitution = previous[candidate_index - 1] + 2
            current.append(
                min(
                    substitution,
                    current[candidate_index - 1] + 1,
                    previous[candidate_index] + 1,
                )
            )
        previous = current
    return previous[-1]


def repair_quote(hit_text: str, quote: str) -> str | None:
    normalized_hit = normalize_quote(hit_text)
    normalized_quote = normalize_quote(quote)
    if not normalized_quote:
        return None
    if normalized_quote in normalized_hit:
        return normalized_quote

    token_pattern = re.compile(r"\w+|[^\w\s]", flags=re.UNICODE)
    hit_tokens = list(token_pattern.finditer(normalized_hit))
    quote_tokens = token_pattern.findall(normalized_quote)
    if len(quote_tokens) < 3:
        return None
    protected_quote = [
        token for token in quote_tokens if _protected_quote_token(token)
    ]
    max_changes = min(4, max(1, len(quote_tokens) // 5))
    best_distance = max_changes + 1
    best_candidates: set[str] = set()
    for start in range(len(hit_tokens)):
        for length in range(
            max(1, len(quote_tokens) - max_changes),
            len(quote_tokens) + max_changes + 1,
        ):
            end = start + length
            if end > len(hit_tokens):
                break
            candidate_tokens = [token.group(0) for token in hit_tokens[start:end]]
            if [
                token for token in candidate_tokens if _protected_quote_token(token)
            ] != protected_quote:
                continue
            distance = _token_distance(quote_tokens, candidate_tokens)
            candidate = normalized_hit[
                hit_tokens[start].start() : hit_tokens[end - 1].end()
            ]
            if distance < best_distance:
                best_distance = distance
                best_candidates = {candidate}
            elif distance == best_distance:
                best_candidates.add(candidate)
    if best_distance <= max_changes and len(best_candidates) == 1:
        return best_candidates.pop()
    return None


def expand_numeric_context(hit_text: str, quote: str, required: set[str]) -> str:
    normalized_hit = normalize_quote(hit_text)
    normalized_quote = normalize_quote(quote)
    quote_start = normalized_hit.find(normalized_quote)
    if quote_start < 0:
        return normalized_quote
    quoted_numeric = numeric_requirements(normalized_quote)
    missing = {
        value
        for value in required
        if not numeric_subject_covered(value, quoted_numeric)
    }
    if not missing:
        return normalized_quote
    quote_end = quote_start + len(normalized_quote)
    unit_pattern = re.compile(rf"(?<![\w])(?:{NUMERIC_UNIT})(?![\w])")
    for unit_match in reversed(list(unit_pattern.finditer(normalized_hit[:quote_start]))):
        candidate = normalized_hit[unit_match.start() : quote_end]
        if len(candidate) > 240:
            continue
        candidate_numeric = numeric_requirements(candidate)
        if any(numeric_subject_covered(value, candidate_numeric) for value in missing):
            return candidate
    return normalized_quote


class EvidenceValidator:
    def validate_retrieval(self, retrieval: RetrievalResponse, engine_model: str) -> None:
        if retrieval.engine_model != engine_model:
            raise AppError(
                503, "RAG_UNAVAILABLE", "Поиск вернул результат без нужного фильтра двигателя."
            )
        if retrieval.outcome != ("candidates" if retrieval.hits else "no_candidates"):
            raise AppError(
                503, "RAG_UNAVAILABLE", "Поиск вернул противоречивый outcome.", retryable=True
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

    def sanitize_diagnostic(
        self,
        result: AgentResult,
        retrieval: RetrievalResponse,
        engine_model: str,
    ) -> AgentResult:
        hits = {hit.chunk_id: hit for hit in retrieval.hits}

        def repair(source: SourceRef, require_quote: bool) -> tuple[SourceRef, ...]:
            hit = hits.get(source.chunk_id)
            if (
                hit is None
                or source.document != hit.document
                or source.page != hit.page
                or engine_model not in hit.engine_models
                or hit.page > DOCUMENT_PAGE_COUNTS.get(hit.document, 0)
            ):
                raise AppError(
                    502,
                    "LLM_BAD_RESPONSE",
                    "Источник не принадлежит разрешённым кандидатам.",
                )
            if source.quote is None:
                if not require_quote:
                    return (source,)
                raise AppError(
                    502, "LLM_BAD_RESPONSE", "Для доказательства нужна точная цитата."
                )
            quote = repair_quote(hit.text, source.quote)
            if quote is not None:
                return (source.model_copy(update={"quote": quote}),)
            normalized_hit = normalize_quote(hit.text)
            lines = tuple(
                dict.fromkeys(
                    normalized
                    for line in source.quote.splitlines()
                    if (normalized := normalize_quote(line))
                )
            )
            if len(lines) > 1 and all(line in normalized_hit for line in lines):
                return tuple(
                    source.model_copy(update={"quote": line}) for line in lines
                )
            raise AppError(
                502,
                "LLM_BAD_RESPONSE",
                "Цитату нельзя однозначно восстановить из указанного чанка.",
                details={"chunk_id": source.chunk_id, "quote": source.quote},
            )

        def repaired_sources(
            candidates: tuple[SourceRef, ...], require_quote: bool
        ) -> tuple[SourceRef, ...]:
            return tuple(
                repaired
                for source in candidates
                for repaired in repair(source, require_quote)
            )

        sources = repaired_sources(result.sources, result.verdict == "applicable")
        evidence = tuple(
            item.model_copy(update={"sources": repaired_sources(item.sources, True)})
            for item in result.evidence
        )
        applicability = result.applicability
        if applicability is not None:
            applicability = applicability.model_copy(
                update={"sources": repaired_sources(applicability.sources, True)}
            )

        def expand_sources(
            candidates: tuple[SourceRef, ...], *subjects: str
        ) -> tuple[SourceRef, ...]:
            required = numeric_requirements(*subjects)
            return tuple(
                source.model_copy(
                    update={
                        "quote": expand_numeric_context(
                            hits[source.chunk_id].text, source.quote, required
                        )
                    }
                )
                if source.quote is not None
                else source
                for source in candidates
            )

        def normalize_numeric_item(item):
            if item.kind != "numeric":
                return item
            requirements = numeric_requirements(item.subject)
            if len(requirements) != 1:
                return item
            return item.model_copy(update={"subject": next(iter(requirements))})

        evidence = tuple(normalize_numeric_item(item) for item in evidence)
        sources = expand_sources(sources, result.answer)
        evidence = tuple(
            item.model_copy(
                update={
                    "sources": expand_sources(item.sources, result.answer, item.subject)
                }
            )
            for item in evidence
        )
        return result.model_copy(
            update={
                "sources": sources,
                "evidence": evidence,
                "applicability": applicability,
            }
        )

    def validate_diagnostic(
        self,
        result: AgentResult,
        retrieval: RetrievalResponse,
        engine_model: str,
        *,
        saved_draft: bool = False,
        anomaly_type: str | None = None,
    ) -> tuple[SourceRef, ...]:
        code = "EVIDENCE_INVALID" if saved_draft else "LLM_BAD_RESPONSE"
        status = 422 if saved_draft else 502
        answer_numeric = numeric_requirements(result.answer)
        self._validate_sources(
            result.sources,
            retrieval,
            engine_model,
            result.verdict == "applicable" or bool(answer_numeric),
            status,
            code,
        )
        retrieval_text = normalize_numeric_subject(
            " ".join(hit.text for hit in retrieval.hits)
        )
        if (
            anomaly_type == "F02"
            and "400-700" in retrieval_text
            and "400-730" in retrieval_text
        ):
            conflict_sources = result.sources + tuple(
                source for item in result.evidence for source in item.sources
            )
            self._validate_pressure_conflict_claims(result.answer, conflict_sources)
        if result.verdict != "applicable":
            if saved_draft:
                raise AppError(status, code, "Применимость сохранённого проекта не подтверждена.")
            self._validate_numeric_quotes(
                answer_numeric, result.sources, status, code
            )
            return ()
        missing_content = []
        if result.outcome != "answer":
            missing_content.append("outcome=answer")
        if not result.conclusion or not result.conclusion.strip():
            missing_content.append("conclusion")
        if not result.procedure or not result.procedure.strip():
            missing_content.append("procedure")
        if not result.works or any(not work.strip() for work in result.works):
            missing_content.append("works")
        if any(not part.strip() for part in result.parts):
            missing_content.append("parts")
        if missing_content:
            raise AppError(
                status,
                code,
                "Содержание заявки неполное.",
                details={"missing_content": missing_content},
            )

        assessment = result.applicability
        if assessment is None or any(
            not value.strip()
            for value in (
                assessment.node,
                assessment.symptom,
                assessment.action,
                assessment.engine_model,
            )
        ):
            raise AppError(
                status, code, "Применимость не имеет полного структурированного обоснования."
            )
        if not assessment.direct_procedure:
            if saved_draft:
                raise AppError(
                    status, code, "Прямая процедура для сохранённого проекта не подтверждена."
                )
            raise InsufficientApplicability("direct_procedure_not_confirmed")
        if assessment.engine_model != engine_model:
            raise AppError(
                status, code, "Обоснование применимости относится к другому двигателю."
            )
        self._validate_sources(
            assessment.sources, retrieval, engine_model, True, status, code
        )

        expected = {("conclusion", result.conclusion), ("procedure", result.procedure)}
        expected.update(("work", work) for work in result.works)
        expected.update(("part", part) for part in result.parts)
        actual = {(item.kind, item.subject) for item in result.evidence}
        if not expected.issubset(actual):
            missing = sorted(expected - actual)
            raise AppError(
                status,
                code,
                "Не каждая работа, запчасть или вывод подтверждены источниками.",
                details={"missing_evidence": [
                    {"kind": kind, "subject": subject} for kind, subject in missing
                ]},
            )
        evidence_chunk_ids = {
            source.chunk_id
            for item in result.evidence
            for source in item.sources
        }
        assessment_chunk_ids = {source.chunk_id for source in assessment.sources}
        if not assessment_chunk_ids or not assessment_chunk_ids.issubset(
            evidence_chunk_ids
        ):
            raise AppError(
                status,
                code,
                "Обоснование применимости не связано с проверенными EvidenceItem.",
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

        required_numeric = numeric_requirements(
            result.answer,
            result.conclusion or "",
            result.procedure or "",
            *result.works,
            *result.parts,
        )
        numeric_items = [
            item for item in result.evidence if item.kind == "numeric"
        ]

        def supported_by_item(required: str, item) -> bool:
            subject = normalize_numeric_subject(item.subject)
            if not numeric_subject_covered(required, {subject}):
                return False
            quoted_numeric = numeric_requirements(
                *(source.quote or "" for source in item.sources)
            )
            return numeric_subject_covered(required, quoted_numeric)

        missing_numeric = {
            value
            for value in required_numeric
            if not any(supported_by_item(value, item) for item in numeric_items)
        }
        if missing_numeric:
            raise AppError(
                status,
                code,
                "Не каждое число и единица измерения подтверждены источниками.",
                details={"missing_numeric": sorted(missing_numeric)},
            )
        if anomaly_type == "F05":
            check_actions = ("провер", "осмотр", "измер", "прослуш", "люфт", "вращ")
            generator_nodes = ("генератор", "подшипник", "привод", "кронштейн")
            inspection_confirmed = any(
                any(action in item.subject.casefold() for action in check_actions)
                and any(node in item.subject.casefold() for node in generator_nodes)
                and any(
                    any(action in (source.quote or "").casefold() for action in check_actions)
                    and any(
                        node in (source.quote or "").casefold()
                        for node in generator_nodes
                    )
                    for source in item.sources
                )
                for item in result.evidence
                if item.kind in {"procedure", "work"}
            )
            if not inspection_confirmed:
                if saved_draft:
                    raise AppError(
                        status,
                        code,
                        "Для генератора нужна подтверждённая проверка, а не только замена детали.",
                    )
                raise InsufficientApplicability("generator_inspection_missing")
        if anomaly_type == "F01":
            answer = normalize_numeric_subject(result.answer).casefold()
            conflict_complete = (
                "менее чем" in answer
                and "не ранее" in answer
                and "0,20-0,40" in answer
                and "0,20-0,35" in answer
                and "холодном" in answer
                and "производител" in answer
            )
            if not conflict_complete:
                if saved_draft:
                    raise AppError(
                        status,
                        code,
                        "Для F01 нужны обе формулировки, конфликт и консервативная рекомендация.",
                    )
                raise InsufficientApplicability("valve_conflict_explanation_incomplete")
            quotes = tuple(
                (source.chunk_id, normalize_numeric_subject(source.quote or "").casefold())
                for item in result.evidence
                for source in item.sources
            )

            def distinct_chunks(first: str, second: str) -> bool:
                first_chunks = {
                    chunk_id for chunk_id, quote in quotes if first in quote
                }
                second_chunks = {
                    chunk_id for chunk_id, quote in quotes if second in quote
                }
                return any(
                    first_chunk != second_chunk
                    for first_chunk in first_chunks
                    for second_chunk in second_chunks
                )

            conflict_sources_complete = (
                distinct_chunks("менее чем", "не ранее")
                and distinct_chunks("0,20-0,35", "0,20-0,40")
            )
            if not conflict_sources_complete:
                if saved_draft:
                    raise AppError(
                        status,
                        code,
                        "Для F01 нужны отдельные SourceRef для каждой формулировки и диапазона.",
                    )
                raise InsufficientApplicability("valve_conflict_sources_incomplete")
        if anomaly_type == "F02":
            manometer_confirmed = any(
                "манометр" in item.subject.casefold()
                and any(
                    "манометр" in (source.quote or "").casefold()
                    for source in item.sources
                )
                for item in result.evidence
                if item.kind in {"procedure", "work"}
            )
            pressure_norms = {
                value
                for value in numeric_requirements(
                    result.procedure or "", *result.works
                )
                if value.rsplit(" ", 1)[-1] in PRESSURE_UNITS
            }
            if not manometer_confirmed or not pressure_norms:
                if saved_draft:
                    raise AppError(
                        status,
                        code,
                        "Для давления масла нужны контрольный манометр и числовая норма.",
                    )
                raise InsufficientApplicability("oil_pressure_measurement_or_norm_missing")
        return tuple(references)

    def validate_chat(
        self,
        result: AgentResult,
        retrieval: RetrievalResponse,
        engine_model: str,
        question: str | None = None,
    ) -> None:
        if not result.answer.strip():
            raise AppError(502, "LLM_BAD_RESPONSE", "Агент вернул пустой ответ.")
        required_numeric = numeric_requirements(result.answer)
        self._validate_sources(
            result.sources,
            retrieval,
            engine_model,
            bool(required_numeric),
            502,
            "LLM_BAD_RESPONSE",
        )
        self._validate_numeric_quotes(
            required_numeric, result.sources, 502, "LLM_BAD_RESPONSE"
        )
        if result.verdict == "uncertain" and not required_numeric and not result.sources:
            return
        self._validate_valve_chat_claims(result.answer, result.sources)
        normalized_question = (question or "").casefold().replace("ё", "е")
        retrieval_text = normalize_numeric_subject(
            " ".join(hit.text for hit in retrieval.hits)
        )
        if (
            "давлен" in normalized_question
            and "масл" in normalized_question
            and "400-700" in retrieval_text
            and "400-730" in retrieval_text
        ):
            self._validate_pressure_conflict_claims(result.answer, result.sources)
        if (
            "корен" in normalized_question
            and "421-461" in retrieval_text
            and "430-470" in retrieval_text
        ):
            self._validate_torque_conflict_claims(result.answer, result.sources)

    @staticmethod
    def _conflict_chunks(
        sources: tuple[SourceRef, ...], first: str, second: str
    ) -> bool:
        quotes = tuple(
            (source.chunk_id, normalize_numeric_subject(source.quote or "").casefold())
            for source in sources
        )
        first_chunks = {chunk for chunk, quote in quotes if first in quote}
        second_chunks = {chunk for chunk, quote in quotes if second in quote}
        return any(first != second for first in first_chunks for second in second_chunks)

    @classmethod
    def _validate_pressure_conflict_claims(
        cls, answer: str, sources: tuple[SourceRef, ...]
    ) -> None:
        normalized = normalize_numeric_subject(answer).casefold()
        complete = (
            "400-700" in normalized
            and "400-730" in normalized
            and "устар" not in normalized
            and cls._conflict_chunks(sources, "400-700", "400-730")
        )
        if not complete:
            raise AppError(
                502,
                "LLM_BAD_RESPONSE",
                "Оба диапазона давления должны иметь собственные SourceRef.",
                details={"missing_claims": ["oil_pressure_conflict_sources"]},
            )

    @classmethod
    def _validate_torque_conflict_claims(
        cls, answer: str, sources: tuple[SourceRef, ...]
    ) -> None:
        normalized = normalize_numeric_subject(answer).casefold()
        has_two = "два" in normalized or "двух" in normalized
        has_three = "три" in normalized or "трёх" in normalized
        complete = (
            "421-461" in normalized
            and "430-470" in normalized
            and "42-46" in normalized
            and has_two
            and has_three
            and "сбор" in normalized
            and "команд" in normalized
            and "консерв" in normalized
            and cls._conflict_chunks(sources, "421-461", "430-470")
            and cls._conflict_chunks(sources, "два приема", "три приема")
            and any(
                "42-46" in normalize_numeric_subject(source.quote or "").casefold()
                for source in sources
            )
        )
        if not complete:
            raise AppError(
                502,
                "LLM_BAD_RESPONSE",
                "Момент, приёмы затяжки и обоснование команды должны иметь собственные SourceRef.",
                details={"missing_claims": ["main_bearing_conflict_sources"]},
            )

    @staticmethod
    def _validate_valve_chat_claims(
        answer: str, sources: tuple[SourceRef, ...]
    ) -> None:
        normalized_answer = normalize_numeric_subject(answer).casefold()
        quotes = tuple(
            (source.chunk_id, normalize_numeric_subject(source.quote or "").casefold())
            for source in sources
        )
        if "1-4-2-5-3-6" in normalized_answer and not any(
            "1-4-2-5-3-6" in quote for _, quote in quotes
        ):
            raise AppError(
                502,
                "LLM_BAD_RESPONSE",
                "Порядок регулировки цилиндров не подтверждён цитатой.",
                details={"missing_claims": ["cylinder_order"]},
            )
        if "не позднее" in normalized_answer and not any(
            "не позднее" in quote for _, quote in quotes
        ):
            raise AppError(
                502,
                "LLM_BAD_RESPONSE",
                "Формулировка «не позднее» отсутствует в цитатах.",
                details={"missing_claims": ["unsupported_third_formulation"]},
            )
        if (
            "15 мин" in normalized_answer
            and "клапан" in normalized_answer
        ):
            less = {
                chunk_id
                for chunk_id, quote in quotes
                if "менее чем" in quote and "15 мин" in quote
            }
            later = {
                chunk_id
                for chunk_id, quote in quotes
                if "не ранее" in quote and "15 мин" in quote
            }
            if not less or not later or not any(
                first != second for first in less for second in later
            ):
                raise AppError(
                    502,
                    "LLM_BAD_RESPONSE",
                    "Обе формулировки 15 минут должны иметь собственные SourceRef.",
                    details={"missing_claims": ["conflict_sources"]},
                )
        if "0,20" in normalized_answer:
            narrow = {
                chunk_id
                for chunk_id, quote in quotes
                if "0,20-0,35" in quote
            }
            wide = {
                chunk_id
                for chunk_id, quote in quotes
                if "0,20-0,40" in quote
            }
            if (
                "0,20-0,35" not in normalized_answer
                or "0,20-0,40" not in normalized_answer
                or not narrow
                or not wide
                or not any(first != second for first in narrow for second in wide)
            ):
                raise AppError(
                    502,
                    "LLM_BAD_RESPONSE",
                    "Оба диапазона зазоров должны иметь собственные SourceRef.",
                    details={"missing_claims": ["gap_conflict_sources"]},
                )

    @staticmethod
    def _validate_numeric_quotes(
        required_numeric: set[str],
        sources: tuple[SourceRef, ...],
        status: int,
        code: str,
    ) -> None:
        if not required_numeric:
            return
        quoted_numeric = numeric_requirements(
            *(source.quote or "" for source in sources)
        )
        missing_numeric = {
            value
            for value in required_numeric
            if not numeric_subject_covered(value, quoted_numeric)
        }
        if missing_numeric:
            raise AppError(
                status,
                code,
                "Не каждое число и единица измерения подтверждены цитатой.",
                details={"missing_numeric": sorted(missing_numeric)},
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
            if source.quote is not None and not normalize_quote(source.quote):
                raise AppError(status, code, "Цитата не должна быть пустой.")
            if source.quote is not None and normalize_quote(source.quote) not in normalize_quote(
                hit.text
            ):
                raise AppError(status, code, "Цитата не является подстрокой указанного чанка.")
