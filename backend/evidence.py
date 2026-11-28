import re
from difflib import SequenceMatcher

from agent.models import (
    GLOSSARY_SEARCH_CONFIG_ID,
    AgentResult,
    RetrievalResponse,
    SourceRef,
)
from backend.errors import AppError
from backend.numeric import (
    NUMERIC_REQUIREMENT,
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
ANOMALY_NODE_MARKERS = {
    "F01": ("клапан", "коромыс", "теплов", "зазор"),
    "F02": ("давлен", "масл", "смаз", "манометр"),
    "F03": ("охлажд", "перегрев", "проклад", "антифриз", "тосол"),
    "F04": ("ремен", "ремн", "шкив", "ролик"),
    "F05": ("генератор", "подшипник", "кронштейн"),
    "F06": ("сцеплен", "выжимн", "нажимн", "педал"),
    "F07": ("коробк", "кпп", "первичн", "маховик"),
    "F08": ("топлив", "форсун", "тнвд", "впрыск"),
    "F09": ("турб", "наддув", "картридж"),
    "F10": ("компрессор", "пневмо", "гидроусил"),
    "F11": ("рециркуляц", "egr", "отработавш"),
    "F12": ("зажиган", "свеч", "катуш", "бегун", "распределител", "искр", "провод", "крышк", "электрод", "напряжен"),
    "F13": ("бензин", "топлив", "форсун"),
    "F14": ("цепь грм", "цепн", "грм", "натяжител", "успокоител", "фаз"),
}
ANOMALY_FOREIGN_MARKERS = {
    "F01": ("коренн", "давлен", "топливн", "форсун", "свеч", "зажиган", "ремн", "ремен", "сцеплен", "коробк", "турб", "рециркуляц", "компрессор"),
    "F02": ("клапан", "топливн", "форсун", "свеч", "зажиган", "ремн", "ремен", "сцеплен", "коробк", "турб", "рециркуляц", "коренн"),
    "F03": ("ремн", "ремен", "сцеплен", "коробк", "зажиган", "свеч", "топливн"),
    "F04": ("топливн", "давлен", "клапан", "коренн", "свеч", "зажиган", "цепь грм", "цепн", "грм", "сцеплен", "коробк", "турб", "рециркуляц", "компрессор"),
    "F05": ("давлен", "клапан", "сцеплен", "коробк", "топливн", "свеч", "зажиган", "цепь грм", "цепн", "грм", "турб", "рециркуляц"),
    "F06": ("давлен", "клапан", "ремн", "ремен", "топливн", "свеч", "зажиган", "цепь грм", "цепн", "грм", "турб", "рециркуляц", "генератор", "коробк"),
    "F07": ("давлен", "клапан", "ремн", "ремен", "топливн", "свеч", "зажиган", "цепь грм", "цепн", "грм", "турб", "рециркуляц", "генератор", "сцеплен"),
    "F08": ("бензин", "свеч", "зажиган", "катуш", "давлен", "клапан", "ремн", "ремен", "сцеплен", "коробк"),
    "F09": ("клапан", "ремн", "ремен", "свеч", "зажиган", "сцеплен", "коробк", "рециркуляц"),
    "F10": ("турб", "клапан", "свеч", "зажиган", "сцеплен", "коробк", "рециркуляц"),
    "F11": ("давлен", "ремн", "ремен", "свеч", "зажиган", "сцеплен", "коробк", "топливн"),
    "F12": ("дизельн", "топливн", "форсун", "давлен", "ремн", "ремен", "сцеплен", "коробк", "коренн"),
    "F13": ("дизел", "тнвд", "свеч", "зажиган", "давлен", "клапан", "ремн", "ремен", "сцеплен", "коробк"),
    "F14": ("ремн", "ремен", "шкив", "давлен", "топливн", "свеч", "зажиган", "сцеплен", "коробк", "коренн"),
}
CONCLUSION_UNCERTAINTY_MARKERS = (
    "возмож", "вероят", "гипотез", "требу", "подозр", "может", "могут",
    "не подтверж", "предполаг",
)
REFUSAL_MARKERS = (
    "не найд", "не удалось", "нет данных", "недостаточ", "не подтверж",
    "не получил", "не относится", "другому узлу", "доступном индексе",
    "руководство не содержит", "в руководстве нет такого",
    "в документе нет такого", "в pdf нет такого",
)


def _contains_any(
    text: str,
    markers: tuple[str, ...],
    foreign_anomaly_type: str | None = None,
) -> bool:
    normalized = text.casefold().replace("ё", "е")
    if (
        foreign_anomaly_type == "F08"
        and any(marker in normalized for marker in ("топлив", "тнвд", "впрыск", "форсун"))
        and not any(marker in normalized for marker in ("масл", "смаз", "манометр"))
    ):
        normalized = re.sub(r"\bвысокого\s+давления\b", " ", normalized)
    return any(marker in normalized for marker in markers)


def _has_unsafe_valve_work_choice(*texts: str) -> bool:
    for text in texts:
        for clause in re.split(r"(?<=[.!?])\s+|[;\n]+", text.casefold()):
            if "менее чем" not in clause or not re.search(
                r"работ\w*|регулиров\w*", clause
            ):
                continue
            if not re.search(
                r"выбран|рекоменд|выполня|провод|выполнить|следует|допуска|разреша|нужно|необходимо",
                clause,
            ) or re.search(
                r"не (?:используем|предлага|выбира|допуска)|без (?:альтернатив|вариант)",
                clause,
            ):
                continue
            source_description = any(
                marker in clause
                for marker in ("указан", "формулиров", "цитат", "конфликт", "в рэ", "в рк")
            )
            selected_by_mechanic = re.search(
                r"выбран|рекомендация (?:механика|команды)|следует|нужно|необходимо",
                clause,
            )
            if source_description and not selected_by_mechanic:
                continue
            return True
    return False


def _valve_conflict_explanation_reasons(
    answer: str,
    *selected_texts: str,
) -> tuple[str, ...]:
    normalized = normalize_numeric_subject(answer).casefold()
    reasons = []
    if "менее чем" not in normalized:
        reasons.append("missing_less_than_15min")
    if "не ранее" not in normalized:
        reasons.append("missing_not_earlier_15min")
    if "0,20-0,40" not in normalized or "0,20-0,35" not in normalized:
        reasons.append("missing_gap_range")
    if not any(
        marker in normalized for marker in ("проворач", "прокрут", "после провер")
    ):
        reasons.append("missing_rotation_context")
    if "холодном" not in normalized:
        reasons.append("missing_cold_engine")
    if "производител" not in normalized:
        reasons.append("missing_manufacturer")
    if _has_unsafe_valve_work_choice(answer, *selected_texts):
        reasons.append("unsafe_selected_warm_work")
    return tuple(reasons)


TECHNICAL_ACTION_WITHOUT_SOURCE = re.compile(
    r"\b(?:проверь\w*|проверить|проверяй\w*|замени\w*|заменить|заменяй\w*|"
    r"отрегулируй\w*|отрегулировать|регулируй\w*|регулировать|выполни\w*|"
    r"выполнить|выполняй\w*|ослабь\w*|ослабить|затяни\w*|затянуть|сними\w*|"
    r"снять|снимай\w*|установи\w*|установить|измерь\w*|измерить|очисти\w*|"
    r"очистить|разбери\w*|разобрать|собери\w*|собрать|отверни\w*|отвернуть|"
    r"нажми\w*|нажать|останови\w*|остановить|не\s+нагружай\w*|"
    r"не\s+эксплуатируй\w*)\b",
    flags=re.IGNORECASE,
)


TECHNICAL_NOUN_WITHOUT_SOURCE = re.compile(
    r"\b(?:провер\w+|замен\w+|регулиров\w+|затяж\w+|осмотр\w*|измер\w+|"
    r"контрол\w*|ремонт\w*|разбор\w+|сбор\w+|очист\w*|установ\w+|сняти\w*|"
    r"демонтаж\w*|монтаж\w*|дефектов\w*)\b",
    flags=re.IGNORECASE,
)
REFUSAL_ADVICE = re.compile(
    r"\b(?:рекоменд\w*|требу\w*|нужн\w*|необход\w*|следует|обязат\w*|"
    r"поэтому|но)\b",
    flags=re.IGNORECASE,
)


def _is_source_free_refusal(answer: str) -> bool:
    sentences = tuple(
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+", answer.strip())
        if sentence.strip()
    )
    if not sentences:
        return False
    for sentence in sentences:
        normalized = normalize_quote(sentence).casefold()
        if re.fullmatch(
            r"(?:рекомендована|рекомендуется)\s+дефектовка[.!?]?",
            normalized,
        ):
            continue
        refusal_positions = tuple(
            normalized.find(marker)
            for marker in REFUSAL_MARKERS
            if marker in normalized
        )
        if not refusal_positions:
            return False
        if REFUSAL_ADVICE.search(normalized) or TECHNICAL_ACTION_WITHOUT_SOURCE.search(
            normalized
        ):
            return False
        nominal_actions = tuple(TECHNICAL_NOUN_WITHOUT_SOURCE.finditer(normalized))
        if nominal_actions:
            first_refusal = min(refusal_positions)
            if ":" in normalized or ";" in normalized or (
                first_refusal > 0
                and any(
                    match.start() > first_refusal for match in nominal_actions
                )
            ):
                return False
    return True


def _local_quote_context(hit_text: str, quote: str) -> str:
    normalized_hit = normalize_quote(hit_text)
    normalized_quote = normalize_quote(quote)
    quote_start = normalized_hit.find(normalized_quote)
    if quote_start < 0:
        return normalized_quote
    spans = []
    start = 0
    for boundary in re.finditer(r"[.!?](?:\s+|$)", normalized_hit):
        end = boundary.end()
        spans.append((start, end))
        start = end
    if start < len(normalized_hit):
        spans.append((start, len(normalized_hit)))
    quote_index = next(
        (
            index
            for index, (span_start, span_end) in enumerate(spans)
            if span_start <= quote_start < span_end
        ),
        len(spans) - 1,
    )
    context_start = spans[max(0, quote_index - 1)][0]
    context_end = spans[quote_index][1]
    context_start = max(context_start, quote_start - 300)
    context_end = min(context_end, quote_start + len(normalized_quote) + 100)
    return normalized_hit[context_start:context_end]


GENERIC_WORK_ACTIONS = (
    "ослаб", "затян", "отверн", "заверн", "придерж", "удерж", "встав",
    "поверн", "проверн", "вращ", "сня", "установ",
)
GENERIC_WORK_OBJECTS = (
    "болт", "гайк", "креплен", "кронштейн", "контргай", "шпильк", "шайб",
    "ворот", "щуп", "крышк", "стопор", "шплинт", "винт", "отверт", "ключ",
    "рычаг", "головк", "насадк", "приспособ", "натяжн", "коленч", "вал",
    "часов", "стрелк",
)
GENERIC_WORK_STOP_WORDS = {
    "и", "на", "по", "с", "со", "при", "помощи", "не", "до", "после",
    "необходимости", "его", "её", "их", "в", "во", "из", "от", "к", "для",
}


def _is_unambiguous_generic_work(text: str) -> bool:
    tokens = re.findall(r"[а-яё]+", text.casefold())
    if not tokens or not tokens[0].startswith(GENERIC_WORK_ACTIONS):
        return False
    return all(
        token in GENERIC_WORK_STOP_WORDS
        or token.startswith(GENERIC_WORK_OBJECTS)
        for token in tokens[1:]
    )


def _f04_refusal_selects_unlocalized_drive(answer: str) -> bool:
    normalized = answer.casefold().replace("ё", "е")
    if not any(
        marker in normalized
        for marker in ("не локализ", "не установлен", "не определ", "не удалось локализ")
    ):
        return False
    for sentence in re.split(r"(?<=[.!?])\s+", normalized):
        if (
            any(node in sentence for node in ("генератор", "водян", "компрессор"))
            and any(action in sentence for action in ("провер", "регулир", "замен", "натяж"))
            and not re.search(r"нельзя|не\s+(?:выбира|перенос|использу)|запрещ", sentence)
        ):
            return True
    return False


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
    numeric_candidates = []
    for numeric_match in NUMERIC_REQUIREMENT.finditer(normalized_hit):
        candidate_start = min(quote_start, numeric_match.start())
        candidate_end = max(quote_end, numeric_match.end())
        candidate = normalized_hit[candidate_start:candidate_end]
        if len(candidate) > 240:
            continue
        candidate_numeric = numeric_requirements(candidate)
        if any(
            numeric_subject_covered(value, candidate_numeric) for value in missing
        ):
            numeric_candidates.append(candidate)
    if numeric_candidates:
        return min(numeric_candidates, key=len)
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
            order_match = None
            if (
                engine_model == "ЯМЗ-236М2"
                and "1-4-2-5-3-6" in normalize_numeric_subject(result.answer)
            ):
                order_match = re.search(
                    r"1\s*[-–—−]\s*4\s*[-–—−]\s*2\s*[-–—−]\s*5\s*[-–—−]\s*3\s*[-–—−]\s*6",
                    hit.text,
                )

            def attach_order(candidates: tuple[SourceRef, ...]) -> tuple[SourceRef, ...]:
                if order_match is None or any(
                    "1-4-2-5-3-6" in normalize_numeric_subject(candidate.quote or "")
                    for candidate in candidates
                ):
                    return candidates
                return (
                    *candidates,
                    source.model_copy(update={"quote": order_match.group(0)}),
                )

            if source.quote is None:
                if order_match is not None:
                    return attach_order(())
                if not require_quote:
                    return (source,)
                raise AppError(
                    502, "LLM_BAD_RESPONSE", "Для доказательства нужна точная цитата."
                )
            quote = repair_quote(hit.text, source.quote)
            if quote is not None:
                return attach_order((source.model_copy(update={"quote": quote}),))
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

        aligned = list(evidence)
        for kind, subjects in (
            ("conclusion", (result.conclusion,) if result.conclusion else ()),
            ("procedure", (result.procedure,) if result.procedure else ()),
            ("work", result.works),
            ("part", result.parts),
        ):
            indexes = [
                index for index, item in enumerate(aligned) if item.kind == kind
            ]
            if len(subjects) == 1 and len(indexes) == 1:
                index = indexes[0]
                aligned[index] = aligned[index].model_copy(
                    update={"subject": subjects[0]}
                )
        evidence = tuple(normalize_numeric_item(item) for item in aligned)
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
        if (
            re.search(r"следует остановить|не нагружать", result.answer.casefold())
            and "рекоменд" not in result.answer.casefold()
        ):
            raise AppError(
                status,
                code,
                "Ограничение эксплуатации без прямой нормы должно быть названо рекомендацией.",
            )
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
            if anomaly_type == "F04" and _f04_refusal_selects_unlocalized_drive(
                result.answer
            ):
                raise AppError(
                    status,
                    code,
                    "При нелокализованном свисте сначала локализуйте привод, не выбирая агрегат.",
                    details={"reason": "f04_unlocalized_drive_selected"},
                )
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
            answer_sources = result.sources + tuple(
                source for item in result.evidence for source in item.sources
            )
            self._validate_numeric_quotes(
                answer_numeric, answer_sources, status, code
            )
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
        if anomaly_type in ANOMALY_NODE_MARKERS:
            markers = ANOMALY_NODE_MARKERS[anomaly_type]
            foreign_markers = ANOMALY_FOREIGN_MARKERS[anomaly_type]
            hits = {hit.chunk_id: hit for hit in retrieval.hits}
            procedure_items = tuple(
                item for item in result.evidence if item.kind == "procedure"
            )
            procedure_sources = tuple(
                source for item in procedure_items for source in item.sources
            )
            procedure_locations = {
                (source.document, source.page) for source in procedure_sources
            }

            def linked_to_procedure(source) -> bool:
                return (
                    source.chunk_id in {item.chunk_id for item in procedure_sources}
                    or any(
                        source.document == document
                        and abs(source.page - page) <= 1
                        for document, page in procedure_locations
                    )
                )

            def item_matches_anomaly(item) -> bool:
                if _contains_any(item.subject, foreign_markers, anomaly_type):
                    return False
                quotes = tuple(source.quote or "" for source in item.sources)
                if any(_contains_any(quote, foreign_markers, anomaly_type) for quote in quotes):
                    return False
                if _contains_any(item.subject, markers) or any(
                    _contains_any(quote, markers) for quote in quotes
                ):
                    return True
                if item.kind != "work" or not _is_unambiguous_generic_work(
                    item.subject
                ):
                    return False
                local_contexts = tuple(
                    _local_quote_context(
                        hits[source.chunk_id].text,
                        source.quote or "",
                    )
                    for source in item.sources
                )
                return (
                    bool(item.sources)
                    and all(linked_to_procedure(source) for source in item.sources)
                    and any(
                        _contains_any(context, markers)
                        for context in local_contexts
                    )
                    and not any(
                        _contains_any(context, foreign_markers, anomaly_type)
                        for context in local_contexts
                    )
                )

            content_items = tuple(
                item
                for item in result.evidence
                if item.kind in {"conclusion", "procedure", "work", "part"}
            )
            content_matches = all(
                item_matches_anomaly(item) for item in content_items
            )
            valid_content_chunks = {
                source.chunk_id
                for item in content_items
                if item_matches_anomaly(item)
                for source in item.sources
            }

            def numeric_matches_anomaly(item) -> bool:
                local_contexts = tuple(
                    _local_quote_context(
                        hits[source.chunk_id].text,
                        source.quote or "",
                    )
                    for source in item.sources
                )
                linked_to_content = any(
                    source.chunk_id in valid_content_chunks
                    for source in item.sources
                )
                independently_relevant = any(
                    _contains_any(source.quote or "", markers)
                    or _contains_any(context, markers)
                    for source, context in zip(item.sources, local_contexts)
                )
                has_foreign_context = any(
                    _contains_any(source.quote or "", foreign_markers, anomaly_type)
                    or _contains_any(context, foreign_markers, anomaly_type)
                    for source, context in zip(item.sources, local_contexts)
                )
                return (
                    (linked_to_content or independently_relevant)
                    and not has_foreign_context
                )

            numeric_items_for_node = tuple(
                item for item in result.evidence if item.kind == "numeric"
            )
            numeric_matches = all(
                numeric_matches_anomaly(item) for item in numeric_items_for_node
            )
            action_matches = (
                not _contains_any(assessment.action, foreign_markers, anomaly_type)
                and (
                    _contains_any(assessment.action, markers)
                    or assessment.action == result.procedure
                )
            )
            consistent = (
                _contains_any(assessment.node, markers)
                and not _contains_any(assessment.node, foreign_markers, anomaly_type)
                and action_matches
                and content_matches
                and numeric_matches
            )
            conclusion_is_cautious = _contains_any(
                result.conclusion or "", CONCLUSION_UNCERTAINTY_MARKERS
            )
            if not consistent or not conclusion_is_cautious:
                if saved_draft:
                    raise AppError(
                        status,
                        code,
                        "Узел, работы или заключение проекта не соответствуют диагностике.",
                        details={"anomaly_type": anomaly_type},
                    )
                raise InsufficientApplicability(
                    "anomaly_content_mismatch"
                    if not consistent
                    else "conclusion_requires_engineering_caution"
                )
        if anomaly_type == "F12":
            for item in result.evidence:
                if item.kind != "part":
                    continue
                words = re.findall(r"[а-яё]+", item.subject.casefold())
                part_roots = tuple(word[:4] for word in words if len(word) >= 4)
                replacement_needed = any(
                    all(root in (source.quote or "").casefold() for root in part_roots)
                    and "замен" in (source.quote or "").casefold()
                    and any(
                        marker in (source.quote or "").casefold()
                        for marker in ("поврежд", "трещ", "скол", "износ", "неисправ")
                    )
                    for source in item.sources
                )
                if not replacement_needed:
                    if saved_draft:
                        raise AppError(
                            status,
                            code,
                            "Необходимость запчасти для системы зажигания не подтверждена.",
                        )
                    raise InsufficientApplicability("ignition_part_need_not_confirmed")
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
        if anomaly_type == "F01" and engine_model == "ЯМЗ-236М2":
            selected_texts = (
                result.procedure or "",
                *result.works,
                assessment.action,
            )
            conflict_reasons = _valve_conflict_explanation_reasons(
                result.answer,
                *selected_texts,
            )
            if conflict_reasons:
                if saved_draft:
                    raise AppError(
                        status,
                        code,
                        "Для F01 нужны обе формулировки, конфликт и консервативная рекомендация.",
                        details={"missing_claims": list(conflict_reasons)},
                    )
                raise InsufficientApplicability(",".join(conflict_reasons))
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
                raise InsufficientApplicability("missing_independent_conflict_source")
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
        normalized_question = (question or "").casefold().replace("ё", "е")
        retrieval_text = normalize_numeric_subject(
            " ".join(hit.text for hit in retrieval.hits)
        )
        is_yamz236 = engine_model == "ЯМЗ-236М2"
        is_valve_question = (
            is_yamz236
            and "зазор" in normalized_question
            and "клапан" in normalized_question
        )
        if result.verdict == "applicable":
            raise AppError(
                502,
                "LLM_BAD_RESPONSE",
                "Чат использует general_only/not_found/uncertain, а не диагностический applicable.",
            )
        if (
            retrieval.search_config_id != GLOSSARY_SEARCH_CONFIG_ID
            and not result.sources
            and not _is_source_free_refusal(result.answer)
        ):
            raise AppError(
                502,
                "LLM_BAD_RESPONSE",
                "Содержательный ответ без источника должен быть явным отказом.",
            )
        if result.verdict in {"not_found", "uncertain"} and any(
            phrase in result.answer.casefold()
            for phrase in (
                "руководство не содержит",
                "в руководстве нет такого",
                "в документе нет такого",
                "в pdf нет такого",
            )
        ):
            raise AppError(
                502,
                "LLM_BAD_RESPONSE",
                "Отказ должен относиться к доступном индексе, а не ко всему PDF.",
            )
        required_numeric = numeric_requirements(result.answer)
        self._validate_sources(
            result.sources,
            retrieval,
            engine_model,
            bool(required_numeric) or is_valve_question,
            502,
            "LLM_BAD_RESPONSE",
        )
        self._validate_numeric_quotes(
            required_numeric, result.sources, 502, "LLM_BAD_RESPONSE"
        )
        if is_yamz236 and _has_unsafe_valve_work_choice(result.answer):
            raise AppError(
                502,
                "LLM_BAD_RESPONSE",
                "Выбранная регулировка клапанов допускается только на холодном двигателе.",
                details={"missing_claims": ["cold_engine_only"]},
            )
        complete_valve_evidence = is_valve_question and all(
            claim in retrieval_text
            for claim in (
                "менее чем",
                "не ранее",
                "0,20-0,40",
                "0,20-0,35",
                "1-4-2-5-3-6",
            )
        )
        specific_quote_gap = (
            ("цитат" in result.answer.casefold() or "quote" in result.answer.casefold())
            and any(
                claim in result.answer.casefold()
                for claim in ("поряд", "диапазон", "15 мин")
            )
        )
        if (
            complete_valve_evidence
            and result.verdict == "uncertain"
            and not result.sources
            and not specific_quote_gap
        ):
            raise AppError(
                502,
                "LLM_BAD_RESPONSE",
                "Обязательные доказательства доступны; нужен полный ответ или конкретный пробел цитаты.",
                details={"missing_claims": ["complete_valve_answer_or_specific_gap"]},
            )
        if result.verdict == "uncertain" and not required_numeric and not result.sources:
            return
        if is_yamz236:
            self._validate_valve_chat_claims(
                result.answer,
                result.sources,
                require_complete=is_valve_question,
                retrieval_text=retrieval_text,
            )
        if is_yamz236 and "давлен" in normalized_question and "масл" in normalized_question:
            idle_question = "холост" in normalized_question
            self._validate_pressure_mode_claims(
                result.answer,
                result.sources,
                retrieval_text=retrieval_text,
                idle_question=idle_question,
            )
            if (
                not idle_question
                and "400-700" in retrieval_text
                and "400-730" in retrieval_text
            ):
                self._validate_pressure_conflict_claims(result.answer, result.sources)
        if (
            is_yamz236
            and "корен" in normalized_question
            and "421-461" in retrieval_text
            and "430-470" in retrieval_text
        ):
            self._validate_torque_conflict_claims(result.answer, result.sources)

    @staticmethod
    def _validate_pressure_mode_claims(
        answer: str,
        sources: tuple[SourceRef, ...],
        *,
        retrieval_text: str,
        idle_question: bool,
    ) -> None:
        normalized = normalize_numeric_subject(answer).casefold()
        if re.search(r"общ\w*\s+минимум[^.!?\n]*400\s*кпа", normalized):
            raise AppError(
                502,
                "LLM_BAD_RESPONSE",
                "400 кПа нельзя называть общим минимумом для всех режимов.",
            )
        idle_with_400 = any(
            "холост" in sentence and "400 кпа" in sentence
            for sentence in re.split(r"(?<=[.!?])\s+", normalized)
        )
        if idle_with_400:
            raise AppError(
                502,
                "LLM_BAD_RESPONSE",
                "400 кПа не является минимумом холостого хода.",
            )
        if idle_question and "100 кпа" in retrieval_text.casefold():
            idle_source = any(
                "100 кпа" in normalize_numeric_subject(source.quote or "").casefold()
                and "холост" in (source.quote or "").casefold()
                for source in sources
            )
            if "100 кпа" not in normalized or not idle_source:
                raise AppError(
                    502,
                    "LLM_BAD_RESPONSE",
                    "Для холостого хода нужна подтверждённая норма 100 кПа.",
                )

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
        quotes = tuple(
            normalize_numeric_subject(source.quote or "").casefold()
            for source in sources
        )
        claims = {
            "range_400_700": "400-700" in normalized,
            "range_400_730": "400-730" in normalized,
            "no_obsolete_claim": "устар" not in normalized,
            "general_table_context": "общ" in normalized and "таблиц" in normalized,
            "nominal_context": "номинал" in normalized,
            "warmed_context": "прогрет" in normalized,
            "range_730_source": any("400-730" in quote for quote in quotes),
            "nominal_range_source": any(
                "400-700" in quote and "номинал" in quote for quote in quotes
            ),
            "warmed_range_source": any(
                "400-700" in quote and "прогрет" in quote for quote in quotes
            ),
            "independent_pressure_sources": cls._conflict_chunks(
                sources, "400-700", "400-730"
            ),
        }
        missing = tuple(name for name, present in claims.items() if not present)
        if missing:
            raise AppError(
                502,
                "LLM_BAD_RESPONSE",
                "Оба диапазона давления должны иметь собственные SourceRef.",
                details={
                    "missing_claims": ["oil_pressure_conflict_sources"],
                    "missing_pressure_claims": list(missing),
                },
            )

    @classmethod
    def _validate_torque_conflict_claims(
        cls, answer: str, sources: tuple[SourceRef, ...]
    ) -> None:
        normalized = normalize_numeric_subject(answer).casefold()
        has_two = "два" in normalized or "двух" in normalized
        has_three = "три" in normalized or "трёх" in normalized
        claims = {
            "torque_421_461": "421-461" in normalized,
            "torque_430_470": "430-470" in normalized,
            "kgf_range_42_46": "42-46" in normalized,
            "two_steps": has_two,
            "three_steps": has_three,
            "assembly_context": "сбор" in normalized,
            "team_rationale": "команд" in normalized,
            "conservative_option": "консерв" in normalized,
            "independent_torque_sources": cls._conflict_chunks(
                sources, "421-461", "430-470"
            ),
            "independent_step_sources": cls._conflict_chunks(
                sources, "два приема", "три приема"
            ),
            "kgf_range_source": any(
                "42-46" in normalize_numeric_subject(source.quote or "").casefold()
                for source in sources
            ),
        }
        missing = tuple(name for name, present in claims.items() if not present)
        if missing:
            raise AppError(
                502,
                "LLM_BAD_RESPONSE",
                "Момент, приёмы затяжки и обоснование команды должны иметь собственные SourceRef.",
                details={
                    "missing_claims": ["main_bearing_conflict_sources"],
                    "missing_torque_claims": list(missing),
                },
            )

    @staticmethod
    def _validate_valve_chat_claims(
        answer: str,
        sources: tuple[SourceRef, ...],
        *,
        require_complete: bool = False,
        retrieval_text: str = "",
    ) -> None:
        normalized_answer = normalize_numeric_subject(answer).casefold()
        normalized_retrieval = normalize_numeric_subject(retrieval_text).casefold()
        quotes = tuple(
            (source.chunk_id, normalize_numeric_subject(source.quote or "").casefold())
            for source in sources
        )
        regulation_range_required = (
            require_complete and "0,25-0,30" in normalized_retrieval
        )
        if regulation_range_required and "0,25-0,30" not in normalized_answer:
            raise AppError(
                502,
                "LLM_BAD_RESPONSE",
                "Норма регулировки 0,25–0,30 мм обязательна при наличии доказательства.",
                details={"missing_claims": ["regulation_gap_range"]},
            )
        order_required = require_complete and "1-4-2-5-3-6" in normalized_retrieval
        if (order_required or "1-4-2-5-3-6" in normalized_answer) and (
            "1-4-2-5-3-6" not in normalized_answer
            or not any("1-4-2-5-3-6" in quote for _, quote in quotes)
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
        time_required = (
            require_complete
            and "менее чем" in normalized_retrieval
            and "не ранее" in normalized_retrieval
            and "15 мин" in normalized_retrieval
        )
        if time_required or ("15 мин" in normalized_answer and "клапан" in normalized_answer):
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
            if (
                "менее чем" not in normalized_answer
                or "не ранее" not in normalized_answer
                or not less
                or not later
                or not any(first != second for first in less for second in later)
            ):
                raise AppError(
                    502,
                    "LLM_BAD_RESPONSE",
                    "Обе формулировки 15 минут должны иметь собственные SourceRef.",
                    details={"missing_claims": ["conflict_sources"]},
                )
        ranges_required = (
            require_complete
            and "0,20-0,35" in normalized_retrieval
            and "0,20-0,40" in normalized_retrieval
        )
        if ranges_required or "0,20" in normalized_answer:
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
            ranges_have_context = any(
                marker in normalized_answer
                for marker in ("проворач", "прокрут", "после провер")
            )
            if (
                "0,20-0,35" not in normalized_answer
                or "0,20-0,40" not in normalized_answer
                or not narrow
                or not wide
                or not any(first != second for first in narrow for second in wide)
                or (ranges_required and not ranges_have_context)
            ):
                raise AppError(
                    502,
                    "LLM_BAD_RESPONSE",
                    "Оба диапазона зазоров должны иметь условия и собственные SourceRef.",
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
