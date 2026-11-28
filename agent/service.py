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
            "нормативы, выбери uncertain и sources=[] без ticket content. Conclusion формулируй "
            "только как осторожную инженерную гипотезу или потребность в проверке, а не как "
            "установленный дефект. Не отправляй механика «к специалисту»: предлагай локализовать "
            "источник шума и проверить конкретный узел. Ограничение нагрузки описывай как явную "
            "инженерную рекомендацию с практическим условием и причиной, без туманного запрета "
            "«не эксплуатировать генератор». Не выдумывай причины, нормативы, работы и запчасти."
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
                    "обязательно покажи 400–700 кПа и 400–730 кПа с document/page и контекстами "
                    "общей таблицы, номинальной частоты и прогретого двигателя, безопасное правило "
                    "400–700 кПа. 400 кПа — только нижняя граница этих диапазонов, а не общий "
                    "минимум всех режимов. В answer разрешены только 400, 700 и 730 кПа; "
                    "температуры, обороты, кгс/см2, 100 кПа и другие значения запрещены. "
                    "Не называй источники устаревшими. Для каждого диапазона "
                    "нужен отдельный SourceRef с дословной quote, содержащей значение и кПа; если "
                    "кПа стоит перед числом в таблице, включи его в quote. Запрещены табличные "
                    "quotes «400-730 (4-7,3)» и «400-700 (4-7)» без кПа. Для 400–700 кПа нужны "
                    "отдельные quotes с «номинал» и с «прогрет» внутри quote. Перед возвратом "
                    "проверь, что numeric_requirements(quote) содержит подтверждаемое значение "
                    "и кПа. Даже при uncertain сохрани "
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
            allowed_numeric = sorted(
                numeric_requirements(*(hit.text for hit in retrieval.hits))
            )
            task += (
                " Для F04 отдели применимость проверки и регулировки ремённого привода от "
                "окончательной причины свиста. Если diagnostic не локализует агрегат, не выбирай "
                "произвольно генератор, водяной насос или компрессор и не переноси числа из их "
                "соседних таблиц. Используй только общую процедуру ремённого привода, если она "
                "прямо подтверждена hits; иначе выбери uncertain. В answer причина свиста остаётся "
                "гипотезой до осмотра. При uncertain рекомендуй сначала локализовать источник "
                "свиста, затем использовать процедуру выбранного агрегата; не давай инструкций "
                "для генератора, насоса или компрессора до локализации. Разрешённые технические числа только из hits: "
                + ", ".join(allowed_numeric)
                + ". Каждое усилие и границу подтверди отдельным numeric EvidenceItem с "
                "дословной quote 3–8 слов. Если нельзя однозначно связать значение с выбранной "
                "процедурой, не используй его."
            )
        if diagnostic.anomaly_type == "F12":
            task = (
                "Оцени систему зажигания по hits и верни AgentResult. Conclusion — ровно одна "
                "короткая инженерная гипотеза без чисел, наблюдений ML и длинных перечней; "
                "не называй дефект установленным. Procedure — одна короткая фраза без чисел. "
                "Works — 1–3 конкретные проверки зажигания, свечей, проводов, крышки или бегунка. "
                "Для каждого conclusion/procedure/work создай отдельный EvidenceItem соответствующего "
                "kind, subject которого посимвольно равен полному полю. Перед возвратом сверь каждый "
                "символ. Конкретный неисправный цилиндр и окончательную причину не утверждай; "
                "отсутствие поцилиндровой локализации укажи ограничением; само по себе оно не является причиной uncertain, если общая проверка системы зажигания подтверждена hits. applicability.sources выбирай только из chunk_id, реально присутствующих в EvidenceItem procedure/work; не используй чанки conclusion, chat или новый отдельный чанк только для applicability. Если такую связь подтвердить нельзя, выбери uncertain, а не подменяй источник. "
                "Для заявки на дефектовку parts=[]: упоминание, установка или осмотр детали не "
                "доказывают необходимость замены. Если используешь зазор 0,85–1,0 мм, создай отдельные "
                "numeric EvidenceItem «0,85 мм» и «1,0 мм» с дословными quotes, содержащими обе "
                "границы и единицу. Любое другое число также требует отдельного numeric item и quote. "
                "Если не можешь полностью подтвердить числа, не пиши их. Если применимой проверки нет "
                "или точные EvidenceItem создать нельзя, верни insufficient_evidence, uncertain, "
                "sources=[], без ticket content и без технических чисел."
            )
        if (
            diagnostic.anomaly_type == "F08"
            and retrieval.engine_model == "ЯМЗ-236М2"
        ):
            task = (
                "Оцени дизельную топливоподачу ЯМЗ-236М2 только по переданным hits. Сначала "
                "проверь, содержит ли hit прямую процедуру установки топливного насоса и "
                "проверки или регулировки угла опережения впрыска по установочным меткам. При её "
                "наличии не отклоняй её из-за более общих страниц о стуках или переборке и не "
                "заменяй общей переборкой. Верни applicable: conclusion — осторожная гипотеза о "
                "возможном нарушении установки угла; procedure — конкретная проверка или "
                "регулировка угла опережения по установочным меткам; works — одна конкретная "
                "проверка положения метки Е или других установочных меток из подтверждающего hit. "
                "applicability.node должен называть угол опережения или установочные метки "
                "топливного насоса, applicability.action — ту же конкретную процедуру. "
                "applicability.sources выбирай только из chunk_id EvidenceItem procedure/work. "
                "Для conclusion/procedure/work создай отдельные EvidenceItem с посимвольно равными "
                "subjects и точными quotes из соответствующих hits. Не используй страницу общей "
                "переборки как доказательство процедуры по меткам и не склеивай quotes разных "
                "страниц. parts=[], если замена детали не подтверждена. Не указывай числовой угол "
                "и не добавляй нормативы или моменты затяжки без необходимости. Answer кратко "
                "раздели наблюдение ML, гипотезу и необходимость осмотра; не объявляй дефект "
                "установленным. Если прямой процедуры по меткам нет, оцени другую конкретную "
                "процедуру форсунок или топливной аппаратуры по тем же правилам. Если применимой "
                "процедуры и точных доказательств нет, верни insufficient_evidence, uncertain, "
                "sources=[], без ticket content и без технических чисел."
            )
        if (
            diagnostic.anomaly_type == "F01"
            and retrieval.engine_model == "ЯМЗ-236М2"
        ):
            task = (
                "Оцени клапанный механизм ЯМЗ-236М2 по hits и верни AgentResult. Не добавляй "
                "другие нормативы. Conclusion обязательно начни со слов «Возможное нарушение» "
                "или «Вероятное нарушение»; никогда не пиши просто «Нарушение…». Conclusion — "
                "короткая гипотеза без чисел, procedure — фраза "
                "без чисел, works — ровно одна короткая работа без чисел, parts=[]. Для "
                "conclusion/procedure/work создай EvidenceItem с посимвольно равным subject. "
                "Answer начни с короткого наблюдения по diagnostic, инженерных гипотез причин, "
                "гипотетических рисков, проверки клапанного механизма, возможного ремонта и "
                "ограничений без чисел. Затем покажи конфликт "
                "условий: «менее чем через 15 минут» и «не ранее чем через 15 минут» с "
                "document/page и разными chunk_id. Выбранная работа разрешена только на холодном "
                "двигателе: никогда не предлагай «или менее чем через 15 минут» как выбранное "
                "действие. Источники описывай только словами «в РЭ/РК указано», без глаголов "
                "«рекомендуется», «выполнять» или «проводить» рядом с «менее чем». Фраза "
                "«Рекомендация механика» разрешает только работу на холодном двигателе. "
                "Диапазоны 0,20–0,40 мм и 0,20–0,35 мм называй проверочными допусками "
                "после проворачивания в соответствующих разделах, а не взаимозаменяемыми нормами "
                "регулировки или одним конфликтом диапазонов. Для каждой границы создай отдельный "
                "numeric EvidenceItem с одним значением и единицей в subject и короткой дословной "
                "quote из hit.text. Для 0,20 мм из разных диапазонов используй разные chunk_id. "
                "Для каждой формулировки времени также создай numeric EvidenceItem с subject "
                "«15 минут» и quote, содержащей 15 минут из соответствующего chunk_id. "
                "Если используешь 0,25–0,30 мм, создай отдельные numeric items «0,25 мм» "
                "и «0,30 мм» с quotes. Для applicable заполни applicability; каждый его "
                "chunk_id обязан дословно присутствовать в sources EvidenceItem procedure/work. "
                "Не создавай отдельный источник только для applicability. "
                "В answer обязательно включи «При сомнении обратитесь к производителю». "
                "Если не можешь подтвердить всё, верни "
                "insufficient_evidence, uncertain, sources=[], без ticket content."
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
                    "содержать 400–700 кПа и 400–730 кПа с document/page и контекстами общей "
                    "таблицы, номинальной частоты и прогретого двигателя, безопасное правило "
                    "400–700 кПа; 400 кПа — только нижняя граница этих диапазонов, а не минимум "
                    "всех режимов. Разрешены только 400, 700 и 730 кПа; температуры, обороты, "
                    "кгс/см2, 100 кПа и другие значения запрещены. "
                    "Сохрани только отдельные SourceRef двух диапазонов с дословными quotes, "
                    "включающими значение и кПа. Запрещены quotes «400-730 (4-7,3)» и "
                    "«400-700 (4-7)» без кПа. Для 400–700 кПа сохрани отдельные quotes с "
                    "«номинал» и с «прогрет» внутри quote; проверь numeric_requirements(quote). "
                    "400 кПа для разных диапазонов подтверди разными chunk_id. Не добавляй SourceRef процедуры, манометра, работ или запчастей. "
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
            task = (
                "Предыдущий AgentResult невалиден. Для F04 не выбирай другой агрегат и не "
                "переноси усилия из соседних таблиц; причина свиста остаётся гипотезой. "
                "Исправь только доказанную общую проверку ремённого привода с дословными quotes "
                "и отдельными numeric items. Если диагностика "
                "не локализует привод или любое доказательство неполно, верни insufficient_evidence, "
                "uncertain, applicability=null, conclusion=null, procedure=null, works=[], parts=[], "
                "evidence=[], sources=[] и короткий отказ без чисел: сначала локализовать источник "
                "свиста, после локализации использовать процедуру выбранного агрегата. Не давай "
                "процедур генератора, насоса или компрессора. Не повторяй невалидный applicable."
            )
        if diagnostic.anomaly_type == "F12" and LLM_VALIDATION_RETRY in retrieval.warnings:
            task = (
                "Предыдущий AgentResult F12 невалиден. Исправь только структуру доказательств. "
                "Conclusion — одна короткая инженерная гипотеза без чисел и перечней, procedure — "
                "одна фраза без чисел, works — 1–3 проверки зажигания, parts=[]. Для каждого "
                "conclusion/procedure/work обязателен отдельный EvidenceItem с посимвольно равным "
                "полному subject. Не сокращай conclusion в subject. Для 0,85–1,0 мм создай отдельные "
                "numeric items «0,85 мм» и «1,0 мм» с дословными quotes; без полного подтверждения "
                "не используй эти или другие числа. Неисправный цилиндр и причина не установлены; "
                "отсутствие поцилиндровой локализации укажи ограничением; само по себе оно не является причиной uncertain, если общая проверка системы зажигания подтверждена hits. applicability.sources выбирай только из chunk_id, реально присутствующих в EvidenceItem procedure/work; не используй чанки conclusion, chat или новый отдельный чанк только для applicability. Если такую связь подтвердить нельзя, выбери uncertain, а не подменяй источник. "
                "Если применимую проверку и точные EvidenceItem подтвердить нельзя, верни "
                "insufficient_evidence, uncertain, applicability=null, conclusion=null, procedure=null, "
                "works=[], parts=[], evidence=[], sources=[] и короткий отказ без чисел."
            )
        if (
            diagnostic.anomaly_type == "F08"
            and retrieval.engine_model == "ЯМЗ-236М2"
            and LLM_VALIDATION_RETRY in retrieval.warnings
        ):
            task = (
                "Предыдущий AgentResult F08 невалиден. Исправь конкретные ошибки доказательств, "
                "не заменяя процедуру угла опережения по установочным меткам общей переборкой. "
                "Если hit содержит эту прямую процедуру, сохрани applicable: conclusion — "
                "осторожная гипотеза о возможном нарушении установки угла; procedure — проверка "
                "или регулировка угла по меткам; works — одна проверка положения метки Е или "
                "других установочных меток из hit; parts=[] без подтверждённой замены. "
                "applicability.node и action должны относиться к углу опережения и установочным "
                "меткам топливного насоса. Для conclusion/procedure/work создай отдельные "
                "EvidenceItem с посимвольно равными subjects. applicability.sources выбирай только "
                "из chunk_id EvidenceItem procedure/work. Каждая quote должна быть точной "
                "непрерывной подстрокой своего hit; не используй общую переборку как доказательство "
                "процедуры по меткам и не склеивай страницы. Не добавляй числовой угол или другие "
                "технические числа. Если сформировать полное доказательство нельзя, верни "
                "insufficient_evidence, uncertain, applicability=null, conclusion=null, "
                "procedure=null, works=[], parts=[], evidence=[], sources=[] и конкретно укажи "
                "недостающее доказательство без выдуманных работ."
            )
        if (
            diagnostic.anomaly_type == "F01"
            and retrieval.engine_model == "ЯМЗ-236М2"
            and LLM_VALIDATION_RETRY in retrieval.warnings
        ):
            task = (
                "Предыдущий AgentResult невалиден. Исправь его, не добавляя новых нормативов. "
                "Conclusion обязательно начни со слов «Возможное нарушение» или «Вероятное "
                "нарушение»; не пиши просто «Нарушение…». Conclusion — гипотеза без чисел, "
                "procedure — фраза без чисел, ровно одна work "
                "без чисел, parts=[]. Создай EvidenceItem с дословно равными subjects. Answer "
                "сначала раздели наблюдения, гипотезы, риски, проверку и ограничения без чисел. "
                "Покажи «менее чем через 15 минут» и «не ранее чем через 15 минут» с разными "
                "chunk_id. Выбранная работа — только на холодном двигателе, без альтернативы "
                "«или менее чем через 15 минут». Источники описывай словами «в РЭ/РК указано», "
                "не как рекомендацию выполнять работу через 15 минут. «Рекомендация механика» "
                "разрешает только холодный двигатель. Диапазоны 0,20–0,40 мм и 0,20–0,35 мм "
                "опиши как проверочные допуски после проворачивания в соответствующих разделах, "
                "а не как взаимозаменяемые нормы регулировки. Для каждой границы создай отдельный "
                "numeric item с дословной quote; для 0,20 мм используй разные chunk_id. "
                "Для каждой временной формулировки добавь numeric item subject=«15 минут» "
                "с quote, содержащей 15 минут из соответствующего chunk_id. Для 0,25–0,30 мм "
                "нужны отдельные numeric items 0,25 мм и 0,30 мм. Каждый applicability.chunk_id "
                "обязан присутствовать в sources EvidenceItem procedure/work; не создавай для "
                "applicability отдельный источник. Обязательно напиши "
                "«При сомнении обратитесь к производителю». "
                "Если не можешь подтвердить всё, выбери uncertain, sources=[], conclusion=null, "
                "procedure=null, works=[], parts=[], evidence=[]."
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
        task += (
            " Наблюдение ML, инженерную гипотезу, рекомендацию механика и прямую норму PDF "
            "разделяй явно. Если предлагаешь остановить или не нагружать двигатель без прямой "
            "цитаты нормы, начни это положение со слов «Инженерная рекомендация команды»."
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
                if (
                    retrieval.engine_model == "ЯМЗ-236М2"
                    and "зазор" in question.casefold()
                    and "клапан" in question.casefold()
                ):
                    order_chunks = tuple(
                        hit.chunk_id
                        for hit in retrieval.hits
                        if "1-4-2-5-3-6" in normalize_numeric_subject(hit.text)
                    )
                    valve_retrieval_text = normalize_numeric_subject(
                        " ".join(hit.text for hit in retrieval.hits)
                    )
                    complete_valve_evidence = bool(order_chunks) and all(
                        claim in valve_retrieval_text
                        for claim in ("менее чем", "не ранее", "0,20-0,40", "0,20-0,35", "0,25-0,30")
                    )
                    task = (
                        "Предыдущий ответ о клапанах ЯМЗ-236М2 отклонён. Для полного ответа верни "
                        "verdict=general_only, applicability=null, conclusion=null, procedure=null, works=[], parts=[], "
                        "evidence=[]. Answer обязан содержать обе формулировки «менее чем через "
                        "15 минут» и «не ранее чем через 15 минут», проверочные допуски "
                        "0,20–0,40 мм и 0,20–0,35 мм после проворачивания, порядок цилиндров "
                        "1-4-2-5-3-6 и выбранную работу только на холодном двигателе. Норма "
                        "регулировки 0,25–0,30 мм обязательна; подтверди обе границы точными "
                        "quotes. Не добавляй другие необязательные числа. Для каждой "
                        "временной формулировки и каждого диапазона нужен собственный SourceRef "
                        "с дословной непрерывной quote. Для порядка создай отдельный SourceRef, "
                        "quote которого дословно содержит 1-4-2-5-3-6; разрешённые chunk_id: "
                        + ", ".join(order_chunks)
                        + ". Не заменяй дефисы и не выбирай другой chunk для порядка. "
                        + (
                            "Обязательные доказательства присутствуют в hits: исправь quotes и "
                            "верни полный ответ, не выбирай generic refusal."
                            if complete_valve_evidence
                            else "Если полный набор подтвердить нельзя, верни "
                            "outcome=insufficient_evidence, verdict=uncertain, sources=[], без "
                            "технических чисел. В answer отказа напиши только «Применимая процедура "
                            "не подтверждена в доступном индексе для ЯМЗ-236М2», без действий."
                        )
                    )
                if "давлен" in question.casefold() and "масл" in question.casefold():
                    pressure_text = normalize_numeric_subject(
                        " ".join(hit.text for hit in retrieval.hits)
                    )
                    if (
                        retrieval.engine_model == "ЯМЗ-236М2"
                        and "холост" in question.casefold()
                    ):
                        task = (
                            "Предыдущий ответ отклонён. Ответь только о холостом ходе. Верни "
                            "verdict=general_only, applicability=null, conclusion=null, procedure=null, "
                            "works=[], parts=[], evidence=[]. При наличии прямой quote укажи только "
                            "не менее 100 кПа с SourceRef, содержащим число и режим. Не добавляй "
                            "кгс/см² и другие переводы единиц. Не используй 400 кПа как минимум "
                            "холостого хода. Если 100 кПа не подтверждено, верни uncertain без "
                            "чисел и sources=[]."
                        )
                    elif (
                        retrieval.engine_model == "ЯМЗ-236М2"
                        and "400-700" in pressure_text
                        and "400-730" in pressure_text
                    ):
                        task = (
                            "Предыдущий ответ отклонён. Исправь его без новых нормативов. Верни "
                            "verdict=general_only, conclusion=null, procedure=null, works=[], parts=[], "
                            "evidence=[]. Сохрани 400–700 кПа и 400–730 кПа с контекстами общей "
                            "таблицы, номинальной частоты и прогретого двигателя; 400 кПа — только "
                            "нижняя граница, не общий минимум. В answer разрешены только числа 400, "
                            "700 и 730 с единицей кПа. Запрещены 4–7,3, кгс/см2, обороты и любые "
                            "конверсии или значения в скобках. Нужны минимум три самостоятельных "
                            "SourceRef: quote с 400–730 кПа и словами общей таблицы; quote с "
                            "400–700 кПа и словом «номиналь» внутри той же quote; quote с "
                            "400–700 кПа и словом «прогрет» внутри той же quote. Каждая quote "
                            "обязана быть непрерывной дословной подстрокой своего hit.text. Разрешено "
                            "одного chunk, но нельзя склеивать несмежные строки. Если точные "
                            "самостоятельные quotes невозможны, верни uncertain без чисел и sources=[]."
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
                if (
                    retrieval.engine_model == "ЯМЗ-236М2"
                    and "корен" in question.casefold()
                ):
                    task = (
                        "Предыдущий ответ отклонён. Исправь только доказательства, не добавляя "
                        "новых нормативов. Верни verdict=general_only, conclusion=null, procedure=null, "
                        "works=[], parts=[], evidence=[]. Сохрани 421–461 Н·м, два приёма, "
                        "несогласованные 42–46 кгс·м, не менее трёх приёмов и консервативный "
                        "вариант сборки; если 430–470 Н·м есть в hits, сохрани и его. Для каждого "
                        "момента, диапазона и числа приёмов выбери отдельный короткий SourceRef "
                        "с непрерывной дословной quote из hit.text, включая единицу. Можно использовать "
                        "несколько SourceRef одного chunk; нельзя пропускать или склеивать строки. "
                        "Проверь normalize_quote(source.quote) in normalize_quote(hit.text). "
                        "Answer обязан завершаться формулировкой: «Обоснование команды: приоритет "
                        "раздела «Сборка двигателя»; консервативный вариант — не менее трёх приёмов». "
                        "Приоритет сборки — обоснование команды. Если полный набор подтвердить "
                        "нельзя, верни uncertain без технических чисел и sources=[]."
                    )
            else:
                task = (
                    "Ответь на вопрос механика только по переданным кандидатам и верни AgentResult. "
                    "Для чата не заполняй conclusion, procedure, works, parts и evidence. "
                    "Используй verdict=general_only для ответа по руководству, not_found при "
                    "отсутствии ответа и uncertain при неоднозначности. Для содержательного ответа "
                    "по руководству обязателен минимум один SourceRef. Источники выбирай только "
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
                    "При отказе используй грамматически самодостаточную формулировку: «Ответ или "
                    "применимая процедура не найдены в доступном индексе для этого двигателя»; "
                    "не подставляй название узла в слово «не найдено» и не утверждай, что всё "
                    "руководство не содержит узел или процедуру. Для not_found/unrelated без "
                    "источников не давай технических инструкций. Не дополняй ответ общими знаниями."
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
                if (
                    retrieval.engine_model == "ЯМЗ-236М2"
                    and "зазор" in question.casefold()
                    and "клапан" in question.casefold()
                ):
                    order_chunks = tuple(
                        hit.chunk_id
                        for hit in retrieval.hits
                        if "1-4-2-5-3-6" in normalize_numeric_subject(hit.text)
                    )
                    valve_retrieval_text = normalize_numeric_subject(
                        " ".join(hit.text for hit in retrieval.hits)
                    )
                    complete_valve_evidence = bool(order_chunks) and all(
                        claim in valve_retrieval_text
                        for claim in ("менее чем", "не ранее", "0,20-0,40", "0,20-0,35", "0,25-0,30")
                    )
                    task += (
                        " Для клапанов ЯМЗ-236М2 покажи «менее чем через 15 минут» и «не ранее "
                        "чем через 15 минут» с собственными SourceRef и отметь конфликт условий. "
                        "Диапазоны 0,20–0,40 мм и 0,20–0,35 мм называй проверочными допусками "
                        "после проворачивания в соответствующих разделах, а не одной нормой "
                        "регулировки или конфликтом диапазонов. Выбранная работа — только на "
                        "холодном двигателе, без альтернативы «или менее чем через 15 минут». "
                        "Норма регулировки 0,25–0,30 мм обязательна; подтверди обе границы точными quotes. Не добавляй другие необязательные числа. "
                        "Для порядка цилиндров создай отдельный SourceRef, quote которого "
                        "дословно содержит строку 1-4-2-5-3-6 из hit.text. Для этого SourceRef "
                        "разрешены только chunk_id: "
                        + ", ".join(order_chunks)
                        + ". Не заменяй дефисы и не выбирай чанк без этой строки. "
                        + (
                            "Обязательные доказательства доступны в hits: верни полный ответ, "
                            "не заменяй его generic refusal. "
                            if complete_valve_evidence
                            else "Если обязательный claim или quote подтвердить нельзя, верни "
                            "uncertain без чисел и sources=[], с честным отказом без действий. "
                        )
                        + "При необходимости рекомендуй обратиться к производителю."
                    )
                if "давлен" in question.casefold() and "масл" in question.casefold():
                    pressure_text = normalize_numeric_subject(
                        " ".join(hit.text for hit in retrieval.hits)
                    )
                    if (
                        retrieval.engine_model == "ЯМЗ-236М2"
                        and "холост" in question.casefold()
                    ):
                        task = (
                            "Ответь только о режиме холостого хода по hits. Верни outcome=answer, "
                            "verdict=general_only, applicability=null, conclusion=null, procedure=null, "
                            "works=[], parts=[], evidence=[]. Если hit содержит норму не менее 100 кПа "
                            "при минимальной частоте холостого хода, укажи именно 100 кПа с SourceRef, "
                            "quote которого содержит 100 кПа и режим холостого хода. Не добавляй "
                            "перевод в кгс/см² или другие единицы и не выполняй конверсии. Не называй "
                            "400 кПа минимумом холостого хода и не переноси диапазоны номинального "
                            "режима. Если эта норма не подтверждена, верни uncertain без технических "
                            "чисел и sources=[]."
                        )
                    elif (
                        retrieval.engine_model == "ЯМЗ-236М2"
                        and "400-700" in pressure_text
                        and "400-730" in pressure_text
                    ):
                        task = (
                            "Ответь на вопрос по hits и верни AgentResult с verdict=general_only, "
                            "conclusion=null, procedure=null, works=[], parts=[], evidence=[]. "
                            "Answer покажи 400–700 кПа и 400–730 кПа с контекстом общей таблицы, "
                            "номинальной частоты и прогретого двигателя и безопасное правило "
                            "400–700 кПа. Укажи, что 400 кПа — только нижняя граница этих диапазонов, "
                            "а не общий минимум для всех режимов. В answer разрешены только 400, "
                            "700 и 730 кПа; не используй 4–7,3, кгс/см2, обороты или конверсии "
                            "в answer и не копируй другие строки таблицы или давления. Нужны отдельные "
                            "SourceRef: quote с 400–730 кПа и контекстом общей таблицы; quote с "
                            "400–700 кПа и словом «номинал» внутри quote; quote с 400–700 кПа "
                            "и словом «прогрет» внутри quote. Каждая quote непрерывна и дословна. "
                            "Если кПа стоит перед числом в таблице, quote включает кПа и следующее число; голое "
                            "400-730 (4-7,3) запрещено. Не называй источники устаревшими и не "
                            "отбрасывай 400–730. При необходимости обратиться к производителю."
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
                if (
                    retrieval.engine_model == "ЯМЗ-236М2"
                    and "корен" in question.casefold()
                ):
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
                        "предварительная, промежуточная и окончательная затяжка. Финальная часть "
                        "answer дословно: «Обоснование команды: приоритет раздела «Сборка двигателя»; "
                        "консервативный вариант — не менее трёх приёмов». Не выбирай один "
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
        procedure = (
            f"Проверить узел «{diagnostic.anomaly_title}» и выполнить ремонт "
            "по процедуре из руководства."
        )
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
