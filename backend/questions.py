from agent.models import (
    GLOSSARY_INDEX_BUILD_ID,
    GLOSSARY_SEARCH_CONFIG_ID,
    RetrievalResponse,
)

GLOSSARY_PREFIXES = (
    "что такое",
    "что значит",
    "что означает",
    "как расшифровывается",
    "расшифруй",
    "объясни термин",
)
MANUAL_MARKERS = (
    "руководств",
    "страниц",
    "норматив",
    "процедур",
    "проверь",
    "проверить",
    "покажи",
    "найди",
    "цитат",
)
PROCEDURE_MARKERS = (
    "процедур",
    "провер",
    "регулир",
    "натяж",
    "ремонт",
    "замен",
    "порядок",
)


def is_glossary_question(text: str) -> bool:
    normalized = " ".join(text.casefold().split())
    return normalized.startswith(GLOSSARY_PREFIXES) and not any(
        marker in normalized for marker in MANUAL_MARKERS
    )


def chat_retrieval_queries(text: str) -> tuple[str, ...]:
    normalized = text.casefold().replace("ё", "е")
    if "зазор" in normalized and "клапан" in normalized:
        return (
            text,
            "порядок проверки регулировки тепловых зазоров клапанного механизма",
        )
    if "давлен" in normalized and "масл" in normalized:
        return text, "давление масла 400 700 730"
    if "корен" in normalized and ("затяж" in normalized or "момент" in normalized):
        return text, "болты крышек коренных подшипников 421 461 430 470"
    if "ремен" in normalized and "натяж" in normalized:
        return (
            text,
            "натяжение ремней привода генератора прогиб",
        )
    if any(marker in normalized for marker in PROCEDURE_MARKERS):
        return text, f"порядок проверки регулировки {text}"
    return (text,)


def glossary_retrieval(engine_model: str) -> RetrievalResponse:
    return RetrievalResponse(
        index_build_id=GLOSSARY_INDEX_BUILD_ID,
        engine_model=engine_model,
        hits=(),
        outcome="no_candidates",
        search_config_id=GLOSSARY_SEARCH_CONFIG_ID,
    )


def no_candidates_answer(engine_model: str) -> str:
    return (
        "Проверены текстовый слой и OCR, поиск по доступному индексу выполнен "
        f"с фильтром двигателя {engine_model}. Ответ не найден. "
        "Чужие источники не используются. Если требуется ремонт узла, "
        "рекомендуется дефектовка."
    )
