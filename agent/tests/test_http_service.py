import json

import httpx
import pytest
from pydantic import ValidationError

from agent.models import (
    AgentResult,
    ApplicabilityAssessment,
    DiagnosticInput,
    EvidenceItem,
    RetrievalHit,
    RetrievalResponse,
    SourceRef,
)
from agent.service import HttpAgentService, llm_call_context
from backend.errors import AppError


def make_hit() -> RetrievalHit:
    return RetrievalHit(
        chunk_id="chunk-1",
        text="Проверьте компрессор и затяните болты моментом 25 Н·м.",
        document="236.01.01 РК",
        page=10,
        engine_models=("ЯМЗ-236М2",),
        score=0.9,
        extraction_method="text",
    )


def make_retrieval() -> RetrievalResponse:
    return RetrievalResponse(
        index_build_id="index-1",
        engine_model="ЯМЗ-236М2",
        hits=(make_hit(),),
        outcome="candidates",
        search_config_id="search-1",
    )


def make_diagnostic() -> DiagnosticInput:
    return DiagnosticInput(
        anomaly_type="F10",
        anomaly_title="Компрессор",
        description="Стук компрессора",
    )


def make_result() -> AgentResult:
    hit = make_hit()
    source = SourceRef(
        document=hit.document,
        page=hit.page,
        chunk_id=hit.chunk_id,
        quote=hit.text,
    )
    conclusion = "Требуется проверка компрессора."
    procedure = "Проверить компрессор."
    work = "Затянуть болты моментом 25 Н·м."
    return AgentResult(
        outcome="answer",
        verdict="applicable",
        answer="Найдена применимая процедура.",
        applicability=ApplicabilityAssessment(
            node="Компрессор",
            symptom="Стук компрессора",
            action=procedure,
            engine_model=hit.engine_models[0],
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
            EvidenceItem(kind="numeric", subject="25 Н·м", sources=(source,)),
        ),
        sources=(source,),
    )


@pytest.mark.anyio
async def test_http_agent_makes_one_structured_call_with_retrieval_only():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["authorization"] = request.headers["Authorization"]
        seen["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": make_result().model_dump_json()}}
                ]
            },
        )

    service = HttpAgentService(
        base_url="http://llm.test/v1",
        api_key="test-key",
        model="test-model",
        reasoning_effort="low",
        reasoning_enabled=False,
        max_completion_tokens=4000,
        transport=httpx.MockTransport(handler),
    )
    result = await service.diagnose(make_diagnostic(), make_retrieval())

    assert result == make_result()
    assert service.total_calls == 1
    assert seen["authorization"] == "Bearer test-key"
    payload = seen["payload"]
    assert payload["model"] == "test-model"
    assert payload["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "agent_result",
            "strict": True,
            "schema": AgentResult.model_json_schema(),
        },
    }
    assert payload["reasoning_effort"] == "low"
    assert payload["reasoning"] == {"enabled": False}
    assert payload["max_completion_tokens"] == 4000
    assert payload["temperature"] == 0.0
    prompt = json.loads(payload["messages"][1]["content"])
    assert prompt["input"]["retrieval"]["hits"][0]["chunk_id"] == "chunk-1"
    assert len(prompt["input"]["retrieval"]["hits"]) == 1
    assert prompt["input"]["diagnostic"]["anomaly_type"] == "F10"
    assert "answer обязательно всегда" in prompt["task"]
    assert "причин" in prompt["task"]
    assert "риск" in prompt["task"]
    assert "гипотез" in prompt["task"]
    assert "дословно равен полной строке" in prompt["task"]
    assert "conclusion/procedure/works/parts и answer" in prompt["task"]
    assert "3–12 слов" in prompt["task"]
    assert "перемешал колонки" in prompt["task"]
    assert "несколько коротких SourceRef" in prompt["task"]
    assert "менее чем через 15 минут" not in prompt["task"]
    assert "applicability" in prompt["task"]


@pytest.mark.anyio
async def test_http_agent_rejects_malformed_agent_result():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "outcome": "answer",
                                    "verdict": "general_only",
                                    "answer": "Общий ответ",
                                    "works": ["Недопустимая работа"],
                                }
                            )
                        }
                    }
                ]
            },
        )

    service = HttpAgentService(
        base_url="http://llm.test/v1",
        api_key="test-key",
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(AppError) as error:
        await service.answer("Вопрос", make_retrieval())
    assert error.value.code == "LLM_BAD_RESPONSE"


@pytest.mark.anyio
async def test_http_agent_requires_explicit_configuration():
    service = HttpAgentService(
        base_url="http://llm.test/v1", api_key=None, model="test-model"
    )
    with pytest.raises(AppError) as error:
        await service.diagnose(make_diagnostic(), make_retrieval())
    assert error.value.code == "LLM_UNAVAILABLE"


def test_agent_result_forbids_ticket_content_for_non_applicable_verdict():
    with pytest.raises(ValidationError):
        AgentResult(
            outcome="answer",
            verdict="uncertain",
            answer="Применимость не подтверждена.",
            conclusion="Недопустимый вывод",
        )


@pytest.mark.anyio
async def test_http_agent_glossary_uses_general_knowledge_without_sources():
    from agent.models import GLOSSARY_SEARCH_CONFIG_ID

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        result = AgentResult(
            outcome="answer",
            verdict="general_only",
            answer="OCR — распознавание текста с изображений, общее пояснение.",
            sources=(),
        )
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": result.model_dump_json()}}]},
        )

    service = HttpAgentService(
        base_url="http://llm.test/v1",
        api_key="test-key",
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    retrieval = RetrievalResponse(
        index_build_id="general-knowledge-v1",
        engine_model="ЯМЗ-236М2",
        hits=(),
        outcome="no_candidates",
        search_config_id=GLOSSARY_SEARCH_CONFIG_ID,
    )
    result = await service.answer("Что такое OCR?", retrieval)

    assert "общее пояснение" in result.answer
    assert result.sources == ()
    prompt = json.loads(seen["payload"]["messages"][1]["content"])
    assert "общие знания" in prompt["task"]
    assert "sources=[]" in prompt["task"]


@pytest.mark.anyio
async def test_http_agent_sums_usage_across_validation_retry():
    from agent.models import LLM_VALIDATION_RETRY

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        content = (
            json.dumps({"outcome": "answer"})
            if calls == 1
            else make_result().model_dump_json()
        )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": content},
                    }
                ],
                "usage": {
                    "prompt_tokens": 10 * calls,
                    "completion_tokens": 5 * calls,
                    "total_tokens": 15 * calls,
                },
            },
        )

    service = HttpAgentService(
        base_url="http://llm.test/v1",
        api_key="test-key",
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(AppError) as first_error:
        await service.diagnose(make_diagnostic(), make_retrieval())
    result = await service.diagnose(
        make_diagnostic(),
        make_retrieval().model_copy(
            update={"warnings": (LLM_VALIDATION_RETRY,)}
        ),
    )

    assert result == make_result()
    assert {
        "validation_kind": "schema_validation",
        "retry_attempt": 0,
        "provider_status": 200,
        "finish_reason": "stop",
    }.items() <= first_error.value.details.items()
    assert first_error.value.details["schema_errors"]
    assert all(
        set(error) == {"loc", "type"}
        for error in first_error.value.details["schema_errors"]
    )
    assert service.usage == {
        "prompt_tokens": 30,
        "completion_tokens": 15,
        "total_tokens": 45,
    }
    assert [metric["retry_attempt"] for metric in service.metrics] == [0, 1]
    assert all(metric["duration_ms"] >= 0 for metric in service.metrics)
    assert all(metric["finish_reason"] == "stop" for metric in service.metrics)


@pytest.mark.anyio
async def test_http_agent_distinguishes_truncation_from_schema_validation():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"content": "{\"outcome\":"},
                    }
                ]
            },
        )

    service = HttpAgentService(
        base_url="http://llm.test/v1",
        api_key="test-key",
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(AppError) as error:
        await service.answer("Вопрос", make_retrieval())

    assert error.value.code == "LLM_BAD_RESPONSE"
    assert error.value.details == {
        "validation_kind": "truncated",
        "retry_attempt": 0,
        "provider_status": 200,
        "finish_reason": "length",
    }


@pytest.mark.anyio
async def test_http_agent_error_details_do_not_leak_secrets_or_manual_context():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"error": {"message": "secret-llm-key SECRET_MANUAL_CONTEXT"}},
        )

    service = HttpAgentService(
        base_url="http://llm.test/v1",
        api_key="secret-llm-key",
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    retrieval = make_retrieval().model_copy(
        update={
            "hits": (
                make_hit().model_copy(update={"text": "SECRET_MANUAL_CONTEXT"}),
            )
        }
    )
    with pytest.raises(AppError) as error:
        await service.diagnose(make_diagnostic(), retrieval)

    assert error.value.code == "LLM_UNAVAILABLE"
    assert error.value.details == {
        "validation_kind": "provider_http_error",
        "retry_attempt": 0,
        "provider_status": 400,
    }
    serialized_details = json.dumps(error.value.details)
    assert "secret-llm-key" not in serialized_details
    assert "SECRET_MANUAL_CONTEXT" not in serialized_details



@pytest.mark.anyio
async def test_http_agent_metrics_are_linked_to_conversation_and_operation():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": make_result().model_dump_json()},
                    }
                ],
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 7,
                    "total_tokens": 19,
                },
            },
        )

    service = HttpAgentService(
        base_url="http://llm.test/v1",
        api_key="test-key",
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    with llm_call_context("conversation-42", "diagnostics"):
        await service.diagnose(make_diagnostic(), make_retrieval())

    metric = service.metrics_for("conversation-42")[0]
    assert metric["operation"] == "diagnostics"
    assert metric["retry_attempt"] == 0
    assert metric["finish_reason"] == "stop"
    assert service.usage_for("conversation-42") == {
        "prompt_tokens": 12,
        "completion_tokens": 7,
        "total_tokens": 19,
    }
    assert service.metrics_for("other-conversation") == ()
    assert service.usage_for("other-conversation") == {}



def test_agent_json_schema_enforces_verdict_content_consistency():
    schema = AgentResult.model_json_schema()

    applicable_rule, non_applicable_rule = schema["allOf"]
    assert applicable_rule["then"]["required"] == ["applicability"]
    assert non_applicable_rule["then"]["properties"]["works"]["maxItems"] == 0
    assert non_applicable_rule["then"]["properties"]["evidence"]["maxItems"] == 0



@pytest.mark.anyio
async def test_http_agent_retry_prompt_is_short_and_has_safe_fallback():
    from agent.models import LLM_VALIDATION_RETRY

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": make_result().model_dump_json()}}]},
        )

    service = HttpAgentService(
        base_url="http://llm.test/v1",
        api_key="test-key",
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    await service.diagnose(
        make_diagnostic(),
        make_retrieval().model_copy(
            update={
                "warnings": (
                    LLM_VALIDATION_RETRY,
                    'LLM_VALIDATION_DETAILS:{"missing_numeric":["45 Н"]}',
                )
            }
        ),
    )

    task = json.loads(seen["payload"]["messages"][1]["content"])["task"]
    assert "Предыдущий AgentResult невалиден" in task
    assert "verdict=uncertain, sources=[]" in task
    assert "не пытайся сформировать applicable" in task
    assert "45 Н" in task
    assert "Исправь именно их" in task



@pytest.mark.anyio
async def test_http_agent_adds_valve_conflict_only_to_f01_prompt():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": make_result().model_dump_json()}}]},
        )

    service = HttpAgentService(
        base_url="http://llm.test/v1",
        api_key="test-key",
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    diagnostic = make_diagnostic().model_copy(
        update={"anomaly_type": "F01", "anomaly_title": "Клапанный механизм"}
    )
    await service.diagnose(diagnostic, make_retrieval())

    task = json.loads(seen["payload"]["messages"][1]["content"])["task"]
    assert "менее чем через 15 минут" in task
    assert "не ранее чем через 15 минут" in task
    assert "только на холодном двигателе" in task
    assert "наблюдения по diagnostic" in task
    assert "инженерных гипотез причин" in task
    assert "гипотетических рисков" in task
    assert "возможного ремонта" in task
    assert "производител" in task
    assert "специалист" not in task



@pytest.mark.anyio
@pytest.mark.parametrize("has_pressure_conflict", [False, True])
async def test_http_agent_f02_retry_requires_conservative_uncertain_result(
    has_pressure_conflict: bool,
):
    from agent.models import LLM_VALIDATION_RETRY

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": make_result().model_dump_json()}}]},
        )

    service = HttpAgentService(
        base_url="http://llm.test/v1",
        api_key="test-key",
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    retrieval = make_retrieval()
    if has_pressure_conflict:
        hit = retrieval.hits[0].model_copy(
            update={"text": "Давление масла 400-700 кПа; другой режим 400-730 кПа."}
        )
        retrieval = retrieval.model_copy(update={"hits": (hit,)})
    await service.diagnose(
        make_diagnostic().model_copy(
            update={"anomaly_type": "F02", "anomaly_title": "Низкое давление масла"}
        ),
        retrieval.model_copy(update={"warnings": (LLM_VALIDATION_RETRY,)}),
    )

    task = json.loads(seen["payload"]["messages"][1]["content"])["task"]
    assert "Не повторяй попытку сформировать заявку" in task
    assert "outcome=insufficient_evidence, verdict=uncertain" in task
    assert "works=[], parts=[], evidence=[]" in task
    assert ("400–700 кПа" in task) is has_pressure_conflict
    assert ("400–730 кПа" in task) is has_pressure_conflict
    if has_pressure_conflict:
        assert "400-730 (4-7,3)" in task
        assert "numeric_requirements(quote)" in task
    else:
        assert "Не добавляй технические числа" in task


@pytest.mark.anyio
async def test_http_agent_does_not_contaminate_f05_with_oil_pressure_rule():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": make_result().model_dump_json()}}]},
        )

    service = HttpAgentService(
        base_url="http://llm.test/v1",
        api_key="test-key",
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    diagnostic = make_diagnostic().model_copy(
        update={"anomaly_type": "F05", "anomaly_title": "Генератор"}
    )
    await service.diagnose(diagnostic, make_retrieval())

    task = json.loads(seen["payload"]["messages"][1]["content"])["task"]
    assert "манометр" not in task
    assert "подтверждённая проверка генератора" in task



@pytest.mark.anyio
@pytest.mark.parametrize(
    ("anomaly_type", "expected_text"),
    [("F04", "причина свиста"), ("F08", "общей переборк"), ("F12", "поцилиндровой")],
)
@pytest.mark.parametrize("retry", [False, True])
async def test_http_agent_preserves_node_procedure_guidance_on_retry(
    anomaly_type: str, expected_text: str, retry: bool
):
    from agent.models import LLM_VALIDATION_RETRY

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": make_result().model_dump_json()}}]},
        )

    service = HttpAgentService(
        base_url="http://llm.test/v1",
        api_key="test-key",
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    retrieval = make_retrieval().model_copy(
        update={"warnings": (LLM_VALIDATION_RETRY,) if retry else ()}
    )
    await service.diagnose(
        make_diagnostic().model_copy(update={"anomaly_type": anomaly_type}), retrieval
    )

    task = json.loads(seen["payload"]["messages"][1]["content"])["task"]
    assert expected_text in task



@pytest.mark.anyio
@pytest.mark.parametrize(
    ("question", "required"),
    [
        (
            "Какое давление масла нормально?",
            ("400–700", "400–730", "нижняя граница", "SourceRef"),
        ),
        (
            "Как затягивать болты коренных подшипников?",
            ("421–461", "430–470", "не менее трёх", "обоснование команды", "консервативный вариант", "normalize_quote(source.quote)"),
        ),
        (
            "Как проверить зазор клапанов?",
            ("0,20–0,40", "0,20–0,35", "1-4-2-5-3-6", "холодном"),
        ),
    ],
)
@pytest.mark.parametrize("retry", [False, True])
async def test_http_agent_chat_preserves_required_conflicts_or_safe_refusal_on_retry(
    question: str, required: tuple[str, ...], retry: bool
):
    from agent.models import LLM_VALIDATION_RETRY

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": make_result().model_dump_json()}}]},
        )

    service = HttpAgentService(
        base_url="http://llm.test/v1",
        api_key="test-key",
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    retrieval = make_retrieval().model_copy(
        update={"warnings": (LLM_VALIDATION_RETRY,) if retry else ()}
    )
    if "корен" in question and not retry:
        hit = retrieval.hits[0].model_copy(
            update={
                "text": retrieval.hits[0].text
                + " Момент затяжки Н·м (кгс·м): 430-470 (43-47)."
            }
        )
        retrieval = retrieval.model_copy(update={"hits": (hit,)})
    if "давлен" in question:
        hit = retrieval.hits[0].model_copy(
            update={
                "text": retrieval.hits[0].text
                + " Давление масла 400-700 кПа; другая таблица 400-730 кПа."
            }
        )
        retrieval = retrieval.model_copy(update={"hits": (hit,)})
    await service.answer(question, retrieval)

    task = json.loads(seen["payload"]["messages"][1]["content"])["task"]
    if retry and ("корен" in question or "давлен" in question):
        assert "Предыдущий ответ отклонён" in task
        assert "Исправь" in task
        assert "sources=[]" in task
    for text in required:
        assert text in task
    if retry and "клапан" in question:
        assert "Не перечисляй числа" not in task
    assert "специалист" not in task

    if "корен" in question and not retry:
        await service.answer(question, make_retrieval())
        task_without_rounded = json.loads(seen["payload"]["messages"][1]["content"])[
            "task"
        ]
        assert "421–461" in task_without_rounded
        assert "430–470" not in task_without_rounded


@pytest.mark.anyio
@pytest.mark.parametrize("retry", [False, True])
async def test_http_agent_chat_pressure_uses_actual_hits_without_yamz236_norms(
    retry: bool,
):
    from agent.models import LLM_VALIDATION_RETRY

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": make_result().model_dump_json()}}]},
        )

    service = HttpAgentService(
        base_url="http://llm.test/v1",
        api_key="test-key",
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    hit = make_hit().model_copy(
        update={
            "text": (
                "Давление масла прогретого двигателя 400…635 кПа при номинальной "
                "частоте. Проверить давление масла эталонным манометром."
            ),
            "document": "536.3902150 РЭ",
            "page": 158,
            "engine_models": ("ЯМЗ-536",),
        }
    )
    retrieval = make_retrieval().model_copy(
        update={
            "engine_model": "ЯМЗ-536",
            "hits": (hit,),
            "warnings": (LLM_VALIDATION_RETRY,) if retry else (),
        }
    )

    await service.answer("Какая норма давления масла для ЯМЗ-536?", retrieval)

    task = json.loads(seen["payload"]["messages"][1]["content"])["task"]
    assert "635 кПа" in task
    assert "400–700" not in task
    assert "400–730" not in task
    assert "quote" in task
