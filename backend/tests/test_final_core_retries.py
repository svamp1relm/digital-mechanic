import pytest

from agent.models import AgentResult, EvidenceItem
from backend.adapters import MockRetrievalService
from backend.errors import AppError
from backend.evidence import EvidenceValidator
from backend.tests.conftest import build_harness
from backend.tests.factories import (
    make_applicable_result,
    make_diagnostic,
    make_hit,
    make_retrieval,
)
from backend.tests.test_api_flow import create_conversation, diagnose
from backend.tests.test_conflicts import chat_result, source, torque_fixtures


def unsupported_f05_result(hit):
    original = make_applicable_result(hit)
    work = "Затянуть крепление генератора моментом 39,2 Н·м."
    evidence = tuple(item for item in original.evidence if item.kind != "work") + (
        EvidenceItem(kind="work", subject=work, sources=original.sources),
        EvidenceItem(kind="numeric", subject="39,2 Н·м", sources=original.sources),
    )
    return original.model_copy(update={"works": (work,), "evidence": evidence})


def test_f05_unsupported_torque_is_rejected_by_validator():
    hit = make_hit()
    result = unsupported_f05_result(hit)

    with pytest.raises(AppError) as error:
        EvidenceValidator().validate_diagnostic(
            result,
            make_retrieval(hits=(hit,)),
            "ЯМЗ-236М2",
            anomaly_type="F05",
        )

    assert error.value.code == "LLM_BAD_RESPONSE"
    assert error.value.details["missing_numeric"] == ["39,2 Н·м"]


class F05RetryAgent:
    def __init__(self, hit) -> None:
        self.hit = hit
        self.diagnostic_calls = 0
        self.answer_calls = 0
        self.retry_warnings = ()

    async def diagnose(self, diagnostic, retrieval):
        self.diagnostic_calls += 1
        self.retry_warnings = retrieval.warnings
        if self.diagnostic_calls == 1:
            return unsupported_f05_result(self.hit)
        return AgentResult(
            outcome="insufficient_evidence",
            verdict="uncertain",
            answer="В руководстве нет подтверждённой проверки генератора по этому признаку.",
            sources=(),
        )

    async def answer(self, question, retrieval):
        self.answer_calls += 1
        raise AssertionError("chat is not used")


def test_f05_retry_returns_refusal_without_numbers_or_second_rag():
    hit = make_hit()
    agent = F05RetryAgent(hit)
    harness = build_harness(
        diagnostics=(make_diagnostic(anomaly_type="F05", anomaly_title="Генератор"),),
        retrieval=MockRetrievalService(hits=(hit,)),
        agent=agent,
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        snapshot = diagnose(client, conversation_id)
        draft = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": snapshot["revision"]},
        )

    assert snapshot["state"] == "EVIDENCE_MISSING"
    assert snapshot["revision"] == 1
    assert snapshot["active_draft"] is None
    assert "39,2" not in snapshot["explanation"]
    assert agent.diagnostic_calls == 2
    assert any("39,2 Н·м" in warning for warning in agent.retry_warnings)
    assert len(harness.retrieval.requests) == 3
    assert draft.status_code == 409
    assert harness.tickets.submissions == []


class SequenceChatAgent:
    def __init__(self, outcomes) -> None:
        self.outcomes = tuple(outcomes)
        self.answer_calls = 0
        self.diagnostic_calls = 0
        self.retry_warnings = ()

    async def diagnose(self, diagnostic, retrieval):
        self.diagnostic_calls += 1
        raise AssertionError("diagnostics is not used")

    async def answer(self, question, retrieval):
        self.retry_warnings = retrieval.warnings
        result = self.outcomes[self.answer_calls]
        self.answer_calls += 1
        return result


def valid_torque_result():
    two, three, rounded = torque_fixtures()
    return chat_result(
        "РК 41: 421–461 Н·м (43–47 кгс·м), два приёма и ссылка на сборку; "
        "РК 248: 421–461 Н·м и несогласованные 42–46 кгс·м, не менее трёх приёмов; "
        "РЭ 68: 430–470 Н·м. Приоритет сборки — обоснование команды, не дословная "
        "норма заказчика. Консервативно: предварительная, промежуточная и окончательная затяжка.",
        (source(two), source(three), source(rounded)),
    )


def test_torque_retry_fixes_claims_without_second_rag():
    two, three, rounded = torque_fixtures()
    invalid = chat_result("Выбрать затяжку по руководству.", (source(two),))
    agent = SequenceChatAgent((invalid, valid_torque_result()))
    harness = build_harness(
        retrieval=MockRetrievalService(hits=(two, three, rounded)), agent=agent
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={
                "text": "Какой момент и число приёмов затяжки болтов коренных подшипников?",
                "expected_revision": 0,
            },
        )
        snapshot = client.get(f"/api/conversations/{conversation_id}").json()

    assert response.status_code == 200, response.text
    assert agent.answer_calls == 2
    assert any("main_bearing_conflict_sources" in warning for warning in agent.retry_warnings)
    assert len(harness.retrieval.requests) == 2
    assert snapshot["revision"] == 0
    assert harness.tickets.submissions == []


@pytest.mark.parametrize(
    "change",
    [
        lambda result: result.model_copy(update={"answer": result.answer.replace("430–470 Н·м", "")}),
        lambda result: result.model_copy(update={"answer": result.answer.replace("не менее трёх приёмов", "")}),
        lambda result: result.model_copy(update={"answer": result.answer.replace("обоснование команды", "")}),
        lambda result: result.model_copy(update={"sources": result.sources[:2]}),
    ],
)
def test_torque_missing_required_claim_or_source_is_rejected(change):
    two, three, rounded = torque_fixtures()
    result = change(valid_torque_result())

    with pytest.raises(AppError):
        EvidenceValidator().validate_chat(
            result,
            make_retrieval(hits=(two, three, rounded)),
            "ЯМЗ-236М2",
            "Как затягивать болты коренных подшипников?",
        )


def test_numeric_subject_normalization_preserves_quote_and_range_boundaries():
    hit = make_hit(text="Проверку выполнять не ранее, чем через 15 минут.")
    original = make_applicable_result(hit)
    result = original.model_copy(
        update={
            "evidence": (
                *original.evidence,
                EvidenceItem(
                    kind="numeric",
                    subject="не ранее чем через 15 минут",
                    sources=original.sources,
                ),
                EvidenceItem(
                    kind="numeric",
                    subject="0,20-0,40 мм",
                    sources=original.sources,
                ),
            )
        }
    )

    recovered = EvidenceValidator().sanitize_diagnostic(
        result, make_retrieval(hits=(hit,)), "ЯМЗ-236М2"
    )

    assert recovered.evidence[-2].subject == "15 мин"
    assert recovered.evidence[-2].sources[0].quote == hit.text
    assert recovered.evidence[-1].subject == "0,20-0,40 мм"
