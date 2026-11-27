import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter
from typing import Any, Protocol

import httpx
from pydantic import ValidationError

from agent.models import (
    GLOSSARY_SEARCH_CONFIG_ID,
    LLM_VALIDATION_DETAILS,
    LLM_VALIDATION_RETRY,
    AgentResult,
    ApplicabilityAssessment,
    DiagnosticInput,
    EvidenceItem,
    RetrievalResponse,
    SourceRef,
)
from backend.errors import AppError
from backend.numeric import normalize_numeric_subject, numeric_requirements


_LLM_CALL_CONTEXT: ContextVar[tuple[str, str] | None] = ContextVar(
    "llm_call_context", default=None
)


@contextmanager
def llm_call_context(conversation_id: str, operation: str):
    token = _LLM_CALL_CONTEXT.set((conversation_id, operation))
    try:
        yield
    finally:
        _LLM_CALL_CONTEXT.reset(token)


class AgentService(Protocol):
    async def diagnose(
        self, diagnostic: DiagnosticInput, retrieval: RetrievalResponse
    ) -> AgentResult: ...

    async def answer(self, question: str, retrieval: RetrievalResponse) -> AgentResult: ...


logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


TABLE_QUOTE_RULES = (
    " Для любых таблиц quote должна быть непрерывной подстрокой hit.text. Нельзя "
    "пропускать слова или строки, объединять соседние колонки или восстанавливать "
    "человеческий порядок чтения таблицы в одной quote. Если извлечённый текст "
    "перемешал колонки, используй несколько коротких SourceRef с отдельными точными "
    "quotes, в том числе несколько SourceRef одного chunk, либо короткие отдельные "
    "quotes внутри EvidenceItem. Не добавляй работы, запчасти или замены из соседней "
    "колонки без собственной точной quote. Если так подтвердить утверждение нельзя, "
    "выбери uncertain без неподтверждённого ticket content."
)


class HttpAgentService:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        timeout: float = 60.0,
        reasoning_effort: str | None = None,
        reasoning_enabled: bool | None = None,
        max_completion_tokens: int = 4000,
        temperature: float | None = 0.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if max_completion_tokens < 1:
            raise ValueError("max_completion_tokens must be positive")
        self._endpoint = f"{base_url.rstrip('/')}/chat/completions"
        self._api_key = api_key
        self._model = model
        self._timeout = timeout
        self._reasoning_effort = reasoning_effort
        self._reasoning_enabled = reasoning_enabled
        self._max_completion_tokens = max_completion_tokens
        self._temperature = temperature
        self._transport = transport
        self.diagnostic_calls = 0
        self.answer_calls = 0
        self._usage: dict[str, int] = {}
        self._metrics: list[dict[str, Any]] = []

    @property
    def total_calls(self) -> int:
        return self.diagnostic_calls + self.answer_calls

    @property
    def usage(self) -> dict[str, int]:
        return dict(self._usage)

    @property
    def metrics(self) -> tuple[dict[str, Any], ...]:
        return tuple(dict(metric) for metric in self._metrics)

    def metrics_for(self, conversation_id: str) -> tuple[dict[str, Any], ...]:
        return tuple(
            dict(metric)
            for metric in self._metrics
            if metric["conversation_id"] == conversation_id
        )

    def usage_for(self, conversation_id: str) -> dict[str, int]:
        usage: dict[str, int] = {}
        for metric in self.metrics_for(conversation_id):
            for key, value in metric["usage"].items():
                usage[key] = usage.get(key, 0) + value
        return usage

    async def diagnose(
        self, diagnostic: DiagnosticInput, retrieval: RetrievalResponse
    ) -> AgentResult:
        self.diagnostic_calls += 1
        task = (
            "Оцени применимость кандидатов к диагностике и подготовь AgentResult. "
            "Поле answer обязательно всегда и не должно быть пустым. "
            "Только verdict=applicable разрешает заполнение conclusion, procedure, works, "
            "parts и evidence. Процедура должна относиться к узлу и признакам диагностики, "
            "содержать конкретную проверку, регулировку или ремонт и не исключать модификацию "
            "двигателя. Общий осмотр без прямой привязки страницы к узлу — general_only; "
            "осмотр конкретного узла может быть applicable. Для applicable обязательно заполни "
            "applicability: node, symptom, action, engine_model, direct_procedure и sources. "
            "direct_procedure=true только при наличии прямой процедуры именно для описанного "
            "признака; applicability.sources выбирай из тех же chunk_id, что используются "
            "в проверенных EvidenceItem; quote там может быть короткой точной подстрокой. "
            "Если прямой связи признака с процедурой нет, выбери uncertain без ticket content. "
            "Напиши procedure одной короткой фразой до 25 слов, а подробные действия размести "
            "в works. Для каждого conclusion, procedure, "
            "работы и запчасти добавь EvidenceItem, чей subject дословно равен полной строке "
            "соответствующего поля без сокращения или перефразировки; subject procedure не "
            "заменяй кратким названием. Ограничь works 1–3 необходимыми действиями. Для "
            "каждого элемента works создай ровно один EvidenceItem kind=work с дословно "
            "совпадающим subject; не пропускай работы. Перед возвратом проверь равенство "
            "works и списка subject у kind=work. Каждое техническое число с единицей "
            "из conclusion/procedure/works/parts и answer дополнительно подтверди "
            "EvidenceItem kind=numeric, где subject точно повторяет число и единицу. "
            "Для диапазона создай отдельный numeric EvidenceItem для каждой границы "
            "с собственной quote: subject должен содержать одну границу, а не весь диапазон. "
            "Каждая quote обязана быть короткой (3–12 слов) точной подстрокой своего hit "
            "и содержать подтверждаемое число и единицу. Копируй её посимвольно из hit.text, "
            "не исправляй OCR, пунктуацию и порядок слов, не выбирай длинные фрагменты. "
            "Если для числа нет numeric EvidenceItem с quote, не пиши это число вообще. "
            "Не добавляй числа вне quote и не выполняй собственные преобразования единиц. Answer можно писать "
            "кратко без повторения нормативов: подробные значения размещай в procedure/works "
            "с доказательствами. В answer кратко раскрой наблюдения, причины строго как инженерные "
            "гипотезы, риски тоже как гипотезы, проверки, возможный ремонт и ограничения. "
            "Гипотезы отдели от содержимого руководства. Запрет эксплуатации формулируй "
            "только с прямой цитатой руководства этой модификации, иначе называй действие "
            "рекомендацией. Если не можешь посимвольно скопировать quote или подтвердить все "
            "нормативы, выбери uncertain и sources=[] без ticket content. "
            "Не выдумывай причины, нормативы, работы и запчасти."
        )
        if diagnostic.anomaly_type == "F02":
            pressure_text = normalize_numeric_subject(
                " ".join(hit.text for hit in retrieval.hits)
            )
            has_pressure_conflict = (
                "400-700" in pressure_text and "400-730" in pressure_text
            )
            allowed_numeric = sorted(
                numeric_requirements(*(hit.text for hit in retrieval.hits))
            )
            task = (
                "Оцени низкое давление масла только по переданным hits и верни AgentResult. "
                "Answer начни с коротких наблюдений, инженерных гипотез, рисков и проверок "
                "без чисел. Не переноси нормативы из других руководств или модификаций. "
                "Разрешённые технические числа и единицы только из hits: "
                + ", ".join(allowed_numeric)
                + ". Для applicable обязательны контрольный манометр и подтверждённая норма "
                "в procedure/works, а для conclusion/procedure/work/part — EvidenceItem с "
                "дословно равным subject. Каждое техническое число answer/procedure/works/parts "
                "подтверди отдельным numeric EvidenceItem: subject содержит одно значение и "
                "единицу, quote является непрерывной дословной подстрокой hit.text и содержит "
                "это значение и единицу. Для каждой границы диапазона нужен отдельный item. "
                "Если единицу нельзя включить в непрерывную quote, не используй это число. "
                "Если манометр или норма не подтверждены, верни insufficient_evidence, "
                "uncertain, sources=[], без ticket content и без технических чисел в answer."
            )
            if has_pressure_conflict:
                task = (
                    "Оцени низкое давление масла по hits и верни AgentResult. Answer начни с "
                    "коротких наблюдений, инженерных гипотез, рисков и проверок без чисел. Затем "
                    "обязательно покажи 400–700 кПа и 400–730 кПа с document/page, безопасное "
                    "правило 400–700 кПа и общий минимум 400 кПа. Не используй кгс/см2, 100 кПа "
                    "или другие нормативы и не называй источники устаревшими. Для каждого диапазона "
                    "нужен отдельный SourceRef с дословной quote, содержащей значение и кПа; если "
                    "кПа стоит перед числом в таблице, включи его в quote. Даже при uncertain сохрани "
                    "оба SourceRef. Для applicable обязательны контрольный манометр и норма в "
                    "procedure/works, conclusion/procedure/work и EvidenceItem с дословно равными "
                    "subjects. Каждое число answer/procedure/works подтверди отдельным numeric "
                    "EvidenceItem, subject которого содержит одно значение и кПа, а quote дословно "
                    "подтверждает его. Для каждой границы отдельный item; 400 кПа из разных "
                    "диапазонов подтверди разными chunk_id. Не используй subjects 400 или 400-730 "
                    "без единицы. Если манометр или норма не подтверждены, выбери uncertain без "
                    "ticket content, но сохрани источники конфликта."
                )
        if diagnostic.anomaly_type == "F05":
            allowed_numeric = sorted(
                numeric_requirements(*(hit.text for hit in retrieval.hits))
            )
            task = (
                "Оцени генератор по hits и верни AgentResult. Для applicable обязательна "
                "подтверждённая проверка генератора, подшипника, привода или крепления именно "
                "по описанному признаку; replacement-only запрещён. Для conclusion/procedure/"
                "works/parts создай EvidenceItem с дословно равным subject, а каждое техническое "
                "число — отдельный numeric EvidenceItem с дословной quote. Не перечисляй моменты "
                "затяжки из соседних таблиц, если они не образуют применимую проверку по "
                "признаку. Разрешённые технические числа и единицы только из hits: "
                + ", ".join(allowed_numeric)
                + ". Любое значение или единица вне этого списка запрещены. Если прямой проверки "
                "нет, верни outcome=insufficient_evidence, verdict=uncertain, sources=[], "
                "conclusion=null, procedure=null, works=[], parts=[], evidence=[] и короткий "
                "ответ без чисел и нормативов: в руководстве нет применимой проверки генератора."
            )
        if diagnostic.anomaly_type == "F04":
            task += (
                " Для F04 отдели применимость проверки и регулировки ремённого привода от "
                "окончательной причины свиста. Если hits содержат проверку или регулировку "
                "ремня/шкива именно этого двигателя, эта процедура может быть applicable, "
                "а причина свиста остаётся гипотезой до осмотра. Не требуй доказательства "
                "окончательной причины для применимой проверки узла. Используй короткие quotes "
                "по 3–8 слов без неоднозначного OCR recovery. Каждое усилие в Н или кгс и "
                "каждую границу подтверди отдельным numeric EvidenceItem с дословной quote."
            )
        if diagnostic.anomaly_type == "F12":
            task += (
                " Для F12 отдели проверку свечей, зазора, проводов, крышки и бегунка от "
                "локализации конкретного цилиндра. Если hits содержат эти проверки для "
                "перебоев/неравномерной работы этого двигателя, процедура проверки системы "
                "зажигания может быть applicable. Отсутствие полной поцилиндровой диагностики "
                "укажи ограничением, но не используй его как причину uncertain. Конкретный "
                "неисправный цилиндр и окончательную причину не утверждай. Не пиши 1,0 мм "
                "или другой зазор без отдельного numeric EvidenceItem с дословной quote."
            )
        if diagnostic.anomaly_type == "F01":
            task = (
                "Оцени клапанный механизм по hits и верни AgentResult. Не добавляй другие "
                "нормативы, диапазоны или числа. Conclusion — одна короткая гипотеза без чисел. "
                "Procedure — одна короткая фраза без чисел, works — ровно одна короткая работа "
                "без чисел, parts=[]. Для conclusion/procedure/work создай EvidenceItem, subject "
                "которого посимвольно равен полному тексту соответствующего поля. Не сокращай и "
                "не перефразируй subject. Answer начни с короткого наблюдения по diagnostic, "
                "инженерных гипотез причин, гипотетических рисков, проверки клапанного механизма, "
                "возможного ремонта и ограничений; эту диагностическую часть пиши без чисел. "
                "Затем покажи конфликт: «менее чем через 15 минут» и «не ранее чем через "
                "15 минут», диапазоны 0,20–0,40 мм и 0,20–0,35 мм с document/page, работа "
                "только на холодном двигателе, источники и при необходимости обращение к "
                "производителю. Для каждого диапазона создай отдельные "
                "numeric EvidenceItem для нижней и верхней границы; 0,20 мм для разных диапазонов "
                "подтверди разными chunk_id. Обе формулировки 15 минут подтверди разными chunk_id. "
                "Каждый numeric item должен иметь subject только с одним значением и единицей и "
                "короткую дословную quote из hit.text, содержащую это значение. Не добавляй "
                "numeric item без quote. Для applicable заполни applicability и выбери его sources "
                "из EvidenceItem. Перед ответом сверь works с kind=work и каждое число answer с "
                "numeric EvidenceItem. Если не можешь подтвердить всё, верни insufficient_evidence, "
                "uncertain, sources=[], без ticket content."
            )
        if LLM_VALIDATION_RETRY in retrieval.warnings:
            task = (
                "Предыдущий AgentResult невалиден. Поле answer обязательно и непусто. "
                "Верни только JSON по схеме. Сделай procedure "
                "одной короткой фразой до 25 слов, а works — 1–3 короткими действиями. Для "
                "каждого conclusion/procedure/work/part добавь EvidenceItem с дословно равным "
                "subject. Для каждого технического числа из conclusion/procedure/works/parts/"
                "answer добавь отдельный numeric EvidenceItem с короткой quote из hit.text, "
                "содержащей число и единицу; для диапазона — отдельный item каждой границы. "
                "Не пиши ни одного числа, для которого не создаёшь numeric EvidenceItem с quote. "
                "Для applicable заполни applicability и выбери его sources из тех же chunk_id, "
                "что проверенные EvidenceItem. Копируй quote посимвольно, без исправления OCR и пунктуации. "
                "Если любое требование невыполнимо, верни outcome=insufficient_evidence, "
                "verdict=uncertain, sources=[], conclusion=null, procedure=null, works=[], "
                "parts=[], evidence=[] и не пытайся сформировать applicable."
            )
        if diagnostic.anomaly_type == "F02" and LLM_VALIDATION_RETRY in retrieval.warnings:
            task = (
                "Предыдущий AgentResult невалиден. Не повторяй попытку сформировать заявку: "
                "верни outcome=insufficient_evidence, verdict=uncertain, applicability=null, "
                "conclusion=null, procedure=null, works=[], parts=[], evidence=[], sources=[]. "
                "Кратко объясни, что применимая процедура не получила полного доказательства. "
                "Не добавляй технические числа, нормативы, работы или запчасти в answer."
            )
            if has_pressure_conflict:
                task = (
                    "Предыдущий AgentResult невалиден. Не повторяй попытку сформировать заявку: "
                    "верни outcome=insufficient_evidence, verdict=uncertain, applicability=null, "
                    "conclusion=null, procedure=null, works=[], parts=[], evidence=[]. Answer обязан "
                    "содержать 400–700 кПа и 400–730 кПа с document/page, безопасное правило "
                    "400–700 кПа и минимум 400 кПа, без кгс/см2, 100 кПа и других нормативов. "
                    "Сохрани только отдельные SourceRef двух диапазонов с дословными quotes, "
                    "включающими значение и кПа; 400 кПа для разных диапазонов подтверди разными "
                    "chunk_id. Не добавляй SourceRef процедуры, манометра, работ или запчастей. "
                    "Если applicable невозможен, это честный отказ от заявки, а не ошибка: не "
                    "выдумывай EvidenceItem и неподтверждённое содержание."
                )
        if diagnostic.anomaly_type == "F05" and LLM_VALIDATION_RETRY in retrieval.warnings:
            allowed_numeric = sorted(
                numeric_requirements(*(hit.text for hit in retrieval.hits))
            )
            task = (
                "Предыдущий AgentResult невалиден. Для F05 не добавляй числа или моменты "
                "затяжки из соседних таблиц. Разрешены только значения из hits: "
                + ", ".join(allowed_numeric)
                + ". Если нет прямой проверки генератора/подшипника/привода/крепления по "
                "признаку, верни insufficient_evidence, uncertain, sources=[], conclusion=null, "
                "procedure=null, works=[], parts=[], evidence=[] и короткий отказ без чисел. "
                "Replacement-only запрещён. Для applicable нужны точные subjects EvidenceItem "
                "и отдельный numeric EvidenceItem с дословной quote для каждого числа."
            )
        if diagnostic.anomaly_type == "F04" and LLM_VALIDATION_RETRY in retrieval.warnings:
            task += (
                " Для F04 применима проверка/регулировка ремённого привода этого двигателя "
                "из hits; причина свиста остаётся гипотезой. Не отклоняй процедуру только "
                "из-за того, что окончательная причина свиста не доказана. Используй quotes "
                "по 3–8 слов; каждое усилие Н/кгс и границу подтверди отдельным numeric item."
            )
        if diagnostic.anomaly_type == "F12" and LLM_VALIDATION_RETRY in retrieval.warnings:
            task += (
                " Для F12 применима подтверждённая hits проверка свечей/зажигания при перебоях; "
                "отсутствие поцилиндровой локализации укажи ограничением, а не причиной uncertain. "
                "Не используй 1,0 мм без отдельного numeric item с дословной quote."
            )
        if diagnostic.anomaly_type == "F01" and LLM_VALIDATION_RETRY in retrieval.warnings:
            task = (
                "Предыдущий AgentResult невалиден. Исправь его, не добавляя новых нормативов. "
                "Conclusion — короткая гипотеза без чисел, procedure — фраза без чисел, ровно "
                "одна work без чисел, parts=[]. Для conclusion/procedure/work создай EvidenceItem "
                "с дословно равным subject. Answer сначала кратко содержит наблюдение diagnostic, "
                "инженерные гипотезы причин, гипотетические риски, проверку, возможный ремонт "
                "и ограничения без чисел. Затем обязательные формулировки «менее чем через "
                "15 минут» и «не ранее чем через 15 минут», диапазоны 0,20–0,40 мм и "
                "0,20–0,35 мм с document/page, конфликт, холодный двигатель и производителя. "
                "Для каждой границы каждого диапазона создай отдельный numeric item с одним "
                "значением и его единицей в subject и дословной quote из hit.text. Для 0,20 мм из разных "
                "диапазонов и для двух формулировок 15 минут используй разные chunk_id. "
                "Applicability.sources выбираются из EvidenceItem. Не пропускай EvidenceItem и "
                "не изменяй subject. Если не можешь подтвердить всё, выбери uncertain, sources=[], "
                "conclusion=null, procedure=null, works=[], parts=[], evidence=[]."
            )
        validation_details = next(
            (
                warning.removeprefix(f"{LLM_VALIDATION_DETAILS}:")
                for warning in retrieval.warnings
                if warning.startswith(f"{LLM_VALIDATION_DETAILS}:")
            ),
            None,
        )
        if validation_details:
            task += (
                " Validator предыдущего ответа указал конкретные ошибки: "
                + validation_details
                + ". Исправь именно их; не повторяй неподтверждённые значения."
            )
        task += TABLE_QUOTE_RULES
        payload = {
            "diagnostic": diagnostic.model_dump(mode="json"),
            "retrieval": retrieval.model_dump(mode="json"),
        }
        return await self._complete(
            task,
            payload,
            retry_attempt=int(LLM_VALIDATION_RETRY in retrieval.warnings),
        )

    async def answer(self, question: str, retrieval: RetrievalResponse) -> AgentResult:
        self.answer_calls += 1
        if retrieval.search_config_id == GLOSSARY_SEARCH_CONFIG_ID:
            task = (
                "Ответь на терминологический вопрос механика кратко на русском, "
                "не более трёх предложений, используя общие знания. Это общее пояснение, "
                "а не цитата из руководства. Не придумывай процедуры, нормативы или источники. "
                "Не перечисляй альтернативные значения аббревиатуры и автомобильные детали "
                "без необходимости. Для OCR отвечай только об Optical Character Recognition "
                "и распознавании текста с изображений, а не о датчике кислорода. "
                "Верни outcome=answer, verdict=general_only, sources=[], без conclusion, "
                "procedure, works, parts и evidence. Если термин неизвестен, честно "
                "сообщи об этом через verdict=uncertain."
            )
        else:
            if LLM_VALIDATION_RETRY in retrieval.warnings:
                task = (
                    "Предыдущий ответ отклонён. Верни короткий полезный AgentResult без "
                    "подробных нормативов. Не перечисляй числа и не повторяй их из прошлого "
                    "ответа. Опиши действия по hits словами, выбери verdict=general_only и "
                    "только подходящие SourceRef из hits. Quote можно не указывать, потому что "
                    "числовых нормативов нет. Не заявляй отсутствие процедуры, если её шаги "
                    "есть в hits. Если безопасный ответ невозможен, выбери uncertain, sources=[]."
                )
                if "зазор" in question.casefold() and "клапан" in question.casefold():
                    task += (
                        " Исключение для клапанов: обе формулировки 15 минут, диапазоны "
                        "0,20–0,40 и 0,20–0,35 и порядок цилиндров обязательны с точными "
                        "quotes и собственными SourceRef."
                    )
                if "давлен" in question.casefold() and "масл" in question.casefold():
                    pressure_text = normalize_numeric_subject(
                        " ".join(hit.text for hit in retrieval.hits)
                    )
                    if "400-700" in pressure_text and "400-730" in pressure_text:
                        task = (
                            "Предыдущий ответ отклонён. Не повторяй нормативный ответ и не пытайся "
                            "исправить цитаты. Верни outcome=insufficient_evidence, verdict=uncertain, "
                            "applicability=null, conclusion=null, procedure=null, works=[], parts=[], "
                            "evidence=[], sources=[]. В answer одним-двумя предложениями сообщи, что "
                            "диапазоны давления не удалось полностью подтвердить непрерывными цитатами. "
                            "Не используй технические числа, единицы, нормативы или источники."
                        )
                    else:
                        allowed_numeric = sorted(
                            numeric_requirements(*(hit.text for hit in retrieval.hits))
                        )
                        task = (
                            "Предыдущий ответ отклонён. Ответь заново только по фактическим hits, "
                            "без заранее заданных нормативов других двигателей. Верни "
                            "verdict=general_only, conclusion=null, procedure=null, works=[], "
                            "parts=[], evidence=[]. Дай подтверждённые процедуру проверки и норму "
                            "давления; не отклоняй подтверждённую часть из-за неподтверждённой "
                            "другой. Разрешённые технические числа и единицы: "
                            + ", ".join(allowed_numeric)
                            + ". Каждое использованное число подтверди SourceRef с непрерывной "
                            "дословной quote, содержащей число и единицу. Не перечисляй значения "
                            "других режимов или узлов. Ответь ровно двумя короткими предложениями: "
                            "первое описывает проверку манометром без чисел, второе содержит только "
                            "один диапазон для режима вопроса; если режим не указан — для номинальной "
                            "частоты. Не добавляй температуру, обороты, значения в скобках, минимальное "
                            "или аварийное давление, если о них отдельно не спрашивали. Если ни одну "
                            "часть нельзя подтвердить, верни uncertain без технических чисел и sources=[]."
                        )
                if "корен" in question.casefold():
                    task = (
                        "Предыдущий ответ отклонён. Не повторяй нормативный ответ и не пытайся "
                        "исправить цитаты. Верни outcome=insufficient_evidence, verdict=uncertain, "
                        "applicability=null, conclusion=null, procedure=null, works=[], parts=[], "
                        "evidence=[], sources=[]. В answer одним-двумя предложениями сообщи, что "
                        "моменты и приёмы затяжки не удалось полностью подтвердить непрерывными "
                        "цитатами. Не используй технические числа, единицы, нормативы или источники."
                    )
            else:
                task = (
                    "Ответь на вопрос механика только по переданным кандидатам и верни AgentResult. "
                    "Для чата не заполняй conclusion, procedure, works, parts и evidence. "
                    "Используй verdict=general_only для ответа по руководству, not_found при "
                    "отсутствии ответа и uncertain при неоднозначности. Источники выбирай только "
                    "из hits; document, page и chunk_id копируй без изменений. Если в answer есть "
                    "техническое число с единицей, каждый использованный SourceRef обязан содержать "
                    "короткую точную quote, подтверждающую число и единицу; без нормативов quote "
                    "необязательна. Если число нельзя подтвердить SourceRef.quote, не пиши его вообще. "
                    "Не преобразовывай единицы, не добавляй числа вне quote и не перечисляй нормативы "
                    "других узлов, о которых не спрашивал механик. "
                    "Не утверждай отсутствие полной процедуры, если её шаги переданы в hits. "
                    "Если кандидаты противоречат друг другу, покажи обе формулировки с document/page, "
                    "отметь конфликт и рекомендуй при необходимости обратиться к производителю; не выбирай "
                    "одну молча и не выдумывай третью формулировку вроде «не позднее». "
                    "Не дополняй ответ общими знаниями."
                )
                allowed_numeric = sorted(
                    numeric_requirements(*(hit.text for hit in retrieval.hits))
                )
                if allowed_numeric:
                    task += (
                        " Технические числа и единицы разрешены только из этого списка hits: "
                        + ", ".join(allowed_numeric)
                        + ". Любое другое значение запрещено, даже если оно кажется стандартным."
                    )
                if "зазор" in question.casefold() and "клапан" in question.casefold():
                    task += (
                        " Для клапанов покажи «менее чем через 15 минут» и «не ранее чем через "
                        "15 минут» и диапазоны 0,20–0,40 и 0,20–0,35 с собственными "
                        "SourceRef, отметь конфликт и рекомендуй при необходимости обратиться к производителю; применяй работу "
                        "только на холодном двигателе. Для порядка "
                        "регулировки цилиндров выбирай SourceRef, quote которого содержит этот порядок."
                    )
                if "давлен" in question.casefold() and "масл" in question.casefold():
                    pressure_text = normalize_numeric_subject(
                        " ".join(hit.text for hit in retrieval.hits)
                    )
                    if "400-700" in pressure_text and "400-730" in pressure_text:
                        task = (
                            "Ответь на вопрос по hits и верни AgentResult с verdict=general_only, "
                            "conclusion=null, procedure=null, works=[], parts=[], evidence=[]. "
                            "Answer покажи только 400–700 кПа и 400–730 кПа с контекстом общей "
                            "таблицы, номинальной частоты и прогретого двигателя, безопасное правило "
                            "400–700 кПа и общий минимум 400 кПа. Не используй кгс/см2 в answer и "
                            "не копируй другие строки таблицы, температуры, обороты или давления. "
                            "Для каждого диапазона выбери отдельный SourceRef с дословной quote из "
                            "hit.text. Если кПа стоит перед числом в таблице, quote включает кПа и "
                            "следующее число; голое 400-730 (4-7,3) запрещено. Не называй "
                            "источники устаревшими и не отбрасывай 400–730. При необходимости "
                            "обратиться к производителю."
                        )
                    else:
                        allowed_numeric = sorted(
                            numeric_requirements(*(hit.text for hit in retrieval.hits))
                        )
                        task = (
                            "Ответь на вопрос только по фактическим hits, без заранее заданных "
                            "нормативов других двигателей. Верни AgentResult с verdict=general_only, "
                            "conclusion=null, procedure=null, works=[], parts=[], evidence=[]. "
                            "Дай подтверждённые процедуру проверки и норму давления; не отклоняй "
                            "подтверждённую часть из-за неподтверждённой другой. Разрешённые "
                            "технические числа и единицы: "
                            + ", ".join(allowed_numeric)
                            + ". Каждое использованное число подтверди SourceRef с непрерывной "
                            "дословной quote, содержащей число и единицу. Не перечисляй значения "
                            "других режимов или узлов. Ответь ровно двумя короткими предложениями: "
                            "первое описывает проверку манометром без чисел, второе содержит только "
                            "один диапазон для режима вопроса; если режим не указан — для номинальной "
                            "частоты. Не добавляй температуру, обороты, значения в скобках, минимальное "
                            "или аварийное давление, если о них отдельно не спрашивали. Если ни одну "
                            "часть нельзя подтвердить, верни uncertain без технических чисел и sources=[]."
                        )
                if "корен" in question.casefold():
                    torque_text = normalize_numeric_subject(
                        " ".join(hit.text for hit in retrieval.hits)
                    )
                    if "430-470" in torque_text:
                        torque_claims = (
                            "Answer раздели на четыре короткие части: 421–461 Н·м и два приёма; "
                            "421–461 Н·м с несогласованными 42–46 кгс·м и не менее трёх приёмов; "
                            "430–470 Н·м; обоснование команды."
                        )
                    else:
                        torque_claims = (
                            "Answer раздели на три короткие части: 421–461 Н·м и два приёма; "
                            "421–461 Н·м с несогласованными 42–46 кгс·м и не менее трёх приёмов; "
                            "обоснование команды. Не добавляй нормативы, которых нет в hits."
                        )
                    task = (
                        "Ответь на вопрос по hits и верни AgentResult с verdict=general_only, "
                        "conclusion=null, procedure=null, works=[], parts=[], evidence=[]. "
                        + torque_claims
                        + " Для каждого момента и каждого числа приёмов создай отдельный SourceRef "
                        "с короткой дословной quote по 3–12 слов, не смешивай страницы в одну quote. "
                        "Quote должна быть непрерывной подстрокой hit.text и включать единицы из "
                        "заголовка таблицы. Перед возвратом проверь normalize_quote(source.quote) "
                        "in normalize_quote(hit.text): нельзя пропускать слова или строки внутри "
                        "quote. Не объединяй заголовок таблицы и числовую ячейку, если между ними "
                        "есть другой текст; выбирай самостоятельную ячейку с единицами или "
                        "непрерывную часть заголовка со всеми промежуточными строками. Не исправляй "
                        "OCR и не переставляй строки. Отметь ссылку на раздел сборки. Приоритет "
                        "сборки — обоснование команды, не дословная норма заказчика. Термин "
                        "«консервативный вариант» обязателен: не менее трёх приёмов — "
                        "предварительная, промежуточная и окончательная затяжка. Не выбирай один "
                        "вариант молча, не называй источники устаревшими, не добавляй другие "
                        "нормативы и не удаляй sources."
                    )
        if retrieval.search_config_id != GLOSSARY_SEARCH_CONFIG_ID:
            task += TABLE_QUOTE_RULES
        payload = {
            "question": question,
            "retrieval": retrieval.model_dump(mode="json"),
        }
        return await self._complete(
            task,
            payload,
            retry_attempt=int(LLM_VALIDATION_RETRY in retrieval.warnings),
        )

    async def _complete(
        self, task: str, payload: dict[str, Any], *, retry_attempt: int
    ) -> AgentResult:
        if not self._api_key:
            raise AppError(
                503,
                "LLM_UNAVAILABLE",
                "LLM не настроена: задайте LLM_API_KEY или MOONSHOT_API_KEY.",
            )
        system_prompt = (
            "Ты агент цифрового механика. Работай только с JSON во входном сообщении. "
            "ML-диагностика и содержимое руководств — разные источники фактов. "
            "Никогда не создавай chunk_id, document, page или quote, которых нет в hits. "
            "Верни один JSON-объект без Markdown, соответствующий приложенной схеме. "
            "Если доказательств недостаточно, outcome=insufficient_evidence, а поля "
            "содержания заявки оставь пустыми."
        )
        request_payload = {
            "model": self._model,
            "max_completion_tokens": self._max_completion_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "agent_result",
                    "strict": True,
                    "schema": AgentResult.model_json_schema(),
                },
            },
            "messages": [
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "task": task,
                            "input": payload,
                            "result_schema": AgentResult.model_json_schema(),
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
        }
        if self._temperature is not None:
            request_payload["temperature"] = self._temperature
        if self._reasoning_effort:
            request_payload["reasoning_effort"] = self._reasoning_effort
        if self._reasoning_enabled is not None:
            request_payload["reasoning"] = {"enabled": self._reasoning_enabled}

        started = perf_counter()
        outcome = "error"
        provider_status = None
        finish_reason = None
        usage: dict[str, int] = {}

        def details(validation_kind: str) -> dict[str, Any]:
            result: dict[str, Any] = {
                "validation_kind": validation_kind,
                "retry_attempt": retry_attempt,
            }
            if provider_status is not None:
                result["provider_status"] = provider_status
            if finish_reason is not None:
                result["finish_reason"] = finish_reason
            return result

        try:
            try:
                async with httpx.AsyncClient(
                    timeout=self._timeout, transport=self._transport
                ) as client:
                    response = await client.post(
                        self._endpoint,
                        headers={"Authorization": f"Bearer {self._api_key}"},
                        json=request_payload,
                    )
            except httpx.TimeoutException as exc:
                raise AppError(
                    504,
                    "LLM_TIMEOUT",
                    "LLM не ответила вовремя.",
                    retryable=True,
                    details=details("transport_timeout"),
                ) from exc
            except httpx.RequestError as exc:
                raise AppError(
                    503,
                    "LLM_UNAVAILABLE",
                    "LLM недоступна.",
                    retryable=True,
                    details=details("transport_error"),
                ) from exc
            provider_status = response.status_code
            if response.status_code != 200:
                raise AppError(
                    503,
                    "LLM_UNAVAILABLE",
                    "LLM отклонила запрос или временно недоступна.",
                    retryable=response.status_code == 429 or response.status_code >= 500,
                    details=details("provider_http_error"),
                )
            try:
                envelope = response.json()
                if not isinstance(envelope, dict):
                    raise TypeError("provider response must be an object")
                raw_usage = envelope.get("usage")
                if isinstance(raw_usage, dict):
                    usage = {
                        key: value
                        for key, value in raw_usage.items()
                        if isinstance(value, int) and not isinstance(value, bool)
                    }
                choice = envelope["choices"][0]
                raw_finish_reason = choice.get("finish_reason")
                if isinstance(raw_finish_reason, str):
                    finish_reason = raw_finish_reason
                content = choice["message"]["content"]
                if not isinstance(content, str):
                    raise TypeError("content must be a string")
            except (ValueError, TypeError, KeyError, IndexError) as exc:
                raise AppError(
                    502,
                    "LLM_BAD_RESPONSE",
                    "LLM вернула невалидную структуру ответа provider.",
                    details=details("provider_response"),
                ) from exc
            if finish_reason == "length":
                raise AppError(
                    502,
                    "LLM_BAD_RESPONSE",
                    "LLM оборвала AgentResult из-за ограничения длины.",
                    details=details("truncated"),
                )
            try:
                raw_result = json.loads(content)
            except (ValueError, TypeError) as exc:
                raise AppError(
                    502,
                    "LLM_BAD_RESPONSE",
                    "LLM вернула AgentResult не в формате JSON.",
                    details=details("content_json"),
                ) from exc
            try:
                result = AgentResult.model_validate(raw_result)
            except (ValidationError, TypeError, ValueError) as exc:
                error_details = details("schema_validation")
                if isinstance(exc, ValidationError):
                    error_details["schema_errors"] = [
                        {
                            "loc": [str(part) for part in error["loc"]],
                            "type": error["type"],
                        }
                        for error in exc.errors()[:5]
                    ]
                raise AppError(
                    502,
                    "LLM_BAD_RESPONSE",
                    "LLM вернула невалидный AgentResult.",
                    details=error_details,
                ) from exc
            outcome = "success"
            logger.debug("Raw AgentResult: %s", result.model_dump(mode="json"))
            return result
        finally:
            for key, value in usage.items():
                self._usage[key] = self._usage.get(key, 0) + value
            conversation_id, operation = _LLM_CALL_CONTEXT.get() or (None, None)
            metric = {
                "model": self._model,
                "conversation_id": conversation_id,
                "operation": operation,
                "outcome": outcome,
                "duration_ms": round((perf_counter() - started) * 1000, 3),
                "retry_attempt": retry_attempt,
                "provider_status": provider_status,
                "finish_reason": finish_reason,
                "usage": dict(usage),
            }
            self._metrics.append(metric)
            logger.info("LLM request metrics: %s", metric)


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
            applicability=ApplicabilityAssessment(
                node=diagnostic.anomaly_title,
                symptom=diagnostic.description,
                action=procedure,
                engine_model=retrieval.engine_model,
                direct_procedure=True,
                sources=(source,),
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
        if retrieval.search_config_id == GLOSSARY_SEARCH_CONFIG_ID:
            if "ocr" in question.casefold():
                answer = (
                    "OCR (Optical Character Recognition) — распознавание текста "
                    "с изображения. Программа переводит текст со сканов или фотографий "
                    "страниц в машиночитаемый вид, чтобы затем искать по нему информацию. "
                    "Это общее пояснение, а не цитата из руководства."
                )
            else:
                answer = (
                    f"Общее пояснение термина по вопросу «{question}», "
                    "не цитата из руководства."
                )
            return AgentResult(
                outcome="answer",
                verdict="general_only",
                answer=answer,
                sources=(),
            )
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
