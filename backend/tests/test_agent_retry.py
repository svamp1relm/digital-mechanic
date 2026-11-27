import pytest

from agent.models import AgentResult, EvidenceItem, SourceRef
from backend.adapters import MockRetrievalService
from backend.errors import AppError
from backend.tests.conftest import build_harness
from backend.tests.factories import make_applicable_result, make_hit
from backend.tests.test_api_flow import create_conversation, diagnose


class SequenceAgent:
    def __init__(self, valid_after_retry: bool) -> None:
        self.valid_after_retry = valid_after_retry
        self.diagnostic_calls = 0
        self.answer_calls = 0

    async def diagnose(self, diagnostic, retrieval):
        self.diagnostic_calls += 1
        result = make_applicable_result(retrieval.hits[0])
        if self.diagnostic_calls == 1 or not self.valid_after_retry:
            return result.model_copy(update={"works": ()})
        return result

    async def answer(self, question, retrieval):
        self.answer_calls += 1
        raise AssertionError("chat is not used in this test")


def test_invalid_agent_result_is_retried_once_without_repeating_rag():
    agent = SequenceAgent(valid_after_retry=True)
    harness = build_harness(agent=agent)

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        snapshot = diagnose(client, conversation_id)

    assert snapshot["state"] == "EVIDENCE_READY"
    assert agent.diagnostic_calls == 2
    assert len(harness.retrieval.requests) == 3


def test_second_invalid_agent_result_is_not_retried_or_committed():
    agent = SequenceAgent(valid_after_retry=False)
    harness = build_harness(agent=agent)

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )
        snapshot = client.get(f"/api/conversations/{conversation_id}").json()

    assert response.status_code == 502
    assert agent.diagnostic_calls == 2
    assert len(harness.retrieval.requests) == 3
    assert snapshot["state"] == "NO_CHECK"
    assert snapshot["active_draft"] is None


class ChatSequenceAgent:
    def __init__(self, outcomes) -> None:
        self.outcomes = tuple(outcomes)
        self.diagnostic_calls = 0
        self.answer_calls = 0

    async def diagnose(self, diagnostic, retrieval):
        self.diagnostic_calls += 1
        raise AssertionError("diagnostic is not used in this test")

    async def answer(self, question, retrieval):
        outcome = self.outcomes[self.answer_calls]
        self.answer_calls += 1
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def send_chat(client, conversation_id):
    return client.post(
        f"/api/conversations/{conversation_id}/messages",
        json={"text": "Что требуется проверить?", "expected_revision": 0},
    )


def test_invalid_chat_is_retried_once_without_repeating_rag():
    agent = ChatSequenceAgent((None, None))
    harness = build_harness(agent=agent)
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        agent.outcomes = (
            AgentResult(
                outcome="answer",
                verdict="general_only",
                answer="Невалидный ответ.",
                sources=(
                    SourceRef(
                        document="236.01.01 РК",
                        page=999,
                        chunk_id="unknown-chunk",
                    ),
                ),
            ),
            AgentResult(
                outcome="answer",
                verdict="general_only",
                answer="Валидный ответ.",
                sources=(
                    SourceRef(
                        document="236.01.01 РК",
                        page=1,
                        chunk_id="mock-ЯМЗ-236М2-1",
                    ),
                ),
            ),
        )
        response = send_chat(client, conversation_id)
        snapshot = client.get(f"/api/conversations/{conversation_id}").json()

    assert response.status_code == 200
    assert response.json()["answer"] == "Валидный ответ."
    assert agent.answer_calls == 2
    assert len(harness.retrieval.requests) == 2
    assert snapshot["revision"] == 0
    assert harness.tickets.submissions == []


@pytest.mark.parametrize(
    "source_changes",
    (
        {"chunk_id": "unknown-chunk"},
        {"page": 999},
        {"document": "236-3902150-Б РЭ"},
    ),
)
def test_repeated_invalid_chat_source_returns_502_without_commit(source_changes):
    placeholder = object()
    agent = ChatSequenceAgent((placeholder, placeholder))
    harness = build_harness(agent=agent)
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        valid = AgentResult(
            outcome="answer",
            verdict="general_only",
            answer="Ответ.",
            sources=(
                SourceRef(
                    document="236.01.01 РК",
                    page=1,
                    chunk_id="mock-ЯМЗ-236М2-1",
                ),
            ),
        )
        invalid = valid.model_copy(
            update={
                "sources": (
                    valid.sources[0].model_copy(update=source_changes),
                )
            }
        )
        agent.outcomes = (invalid, invalid)
        response = send_chat(client, conversation_id)
        snapshot = client.get(f"/api/conversations/{conversation_id}").json()

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "LLM_BAD_RESPONSE"
    assert agent.answer_calls == 2
    assert len(harness.retrieval.requests) == 2
    assert snapshot["state"] == "NO_CHECK"
    assert snapshot["revision"] == 0
    assert harness.tickets.submissions == []


def test_chat_transport_error_is_not_retried():
    agent = ChatSequenceAgent(
        (AppError(503, "LLM_UNAVAILABLE", "LLM недоступна.", retryable=True),)
    )
    harness = build_harness(agent=agent)
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = send_chat(client, conversation_id)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "LLM_UNAVAILABLE"
    assert agent.answer_calls == 1
    assert len(harness.retrieval.requests) == 2


class NonApplicableSourceAgent:
    def __init__(self, verdict: str, valid: bool = False) -> None:
        self.verdict = verdict
        self.valid = valid
        self.diagnostic_calls = 0
        self.answer_calls = 0

    async def diagnose(self, diagnostic, retrieval):
        self.diagnostic_calls += 1
        if self.valid:
            return AgentResult(
                outcome="insufficient_evidence",
                verdict=self.verdict,
                answer="Применимая инструкция не подтверждена.",
            )
        return AgentResult(
            outcome="insufficient_evidence",
            verdict=self.verdict,
            answer="Применимость не подтверждена.",
            sources=(
                SourceRef(
                    document="236.01.01 РК",
                    page=999,
                    chunk_id="unknown-chunk",
                ),
            ),
        )

    async def answer(self, question, retrieval):
        self.answer_calls += 1
        raise AssertionError("chat is not used in this test")


@pytest.mark.parametrize("verdict", ("uncertain", "not_found", "general_only"))
def test_non_applicable_forged_source_is_llm_error_not_missing_evidence(verdict):
    agent = NonApplicableSourceAgent(verdict)
    harness = build_harness(agent=agent)
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )
        snapshot = client.get(f"/api/conversations/{conversation_id}").json()

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "LLM_BAD_RESPONSE"
    assert agent.diagnostic_calls == 2
    assert snapshot["state"] == "NO_CHECK"
    assert snapshot["revision"] == 0
    assert snapshot["active_draft"] is None
    assert harness.tickets.submissions == []


def test_valid_non_applicable_without_sources_remains_missing_evidence():
    agent = NonApplicableSourceAgent("uncertain", valid=True)
    harness = build_harness(agent=agent)
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )

    assert response.status_code == 200
    assert response.json()["state"] == "EVIDENCE_MISSING"
    assert response.json()["revision"] == 1
    assert agent.diagnostic_calls == 1
    assert harness.tickets.submissions == []


class UnsupportedNumericAgent:
    def __init__(self) -> None:
        self.diagnostic_calls = 0
        self.answer_calls = 0
        self.retry_warnings = ()

    async def diagnose(self, diagnostic, retrieval):
        self.diagnostic_calls += 1
        self.retry_warnings = retrieval.warnings
        original = make_applicable_result(retrieval.hits[0])
        work = "Затянуть болты моментом 999 Н·м."
        source = original.sources[0]
        evidence = tuple(
            item for item in original.evidence if item.kind != "work"
        ) + (
            EvidenceItem(kind="work", subject=work, sources=(source,)),
            EvidenceItem(kind="numeric", subject="999 Н·м", sources=(source,)),
        )
        return original.model_copy(update={"works": (work,), "evidence": evidence})

    async def answer(self, question, retrieval):
        self.answer_calls += 1
        raise AssertionError("chat is not used in this test")


def test_unsupported_numeric_retries_once_and_never_creates_draft_or_ticket():
    agent = UnsupportedNumericAgent()
    harness = build_harness(agent=agent)
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )
        snapshot = client.get(f"/api/conversations/{conversation_id}").json()

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "LLM_BAD_RESPONSE"
    assert agent.diagnostic_calls == 2
    assert any(
        warning.startswith("LLM_VALIDATION_DETAILS:")
        and "999 Н·м" in warning
        for warning in agent.retry_warnings
    )
    assert len(harness.retrieval.requests) == 3
    assert snapshot["state"] == "NO_CHECK"
    assert snapshot["active_draft"] is None
    assert harness.tickets.submissions == []



def numeric_chat_result(hit, value):
    return AgentResult(
        outcome="answer",
        verdict="general_only",
        answer=f"Норматив {value}.",
        sources=(
            SourceRef(
                document=hit.document,
                page=hit.page,
                chunk_id=hit.chunk_id,
                quote=hit.text,
            ),
        ),
    )


def test_chat_numeric_value_with_supporting_quote_is_accepted():
    hit = make_hit(text="Затянуть болты моментом 25 Н·м.")
    result = numeric_chat_result(hit, "25 Н·м")
    agent = ChatSequenceAgent((result,))
    harness = build_harness(
        retrieval=MockRetrievalService(hits=(hit,)), agent=agent
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = send_chat(client, conversation_id)

    assert response.status_code == 200
    assert response.json()["answer"] == "Норматив 25 Н·м."
    assert response.json()["sources"][0]["quote"] == hit.text
    assert agent.answer_calls == 1


def test_chat_numeric_value_outside_quote_retries_once_then_returns_502():
    hit = make_hit(text="Затянуть болты моментом 25 Н·м.")
    result = numeric_chat_result(hit, "999 Н·м")
    agent = ChatSequenceAgent((result, result))
    harness = build_harness(
        retrieval=MockRetrievalService(hits=(hit,)), agent=agent
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = send_chat(client, conversation_id)
        snapshot = client.get(f"/api/conversations/{conversation_id}").json()

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "LLM_BAD_RESPONSE"
    assert response.json()["error"]["details"] == {"missing_numeric": ["999 Н·м"]}
    assert agent.answer_calls == 2
    assert len(harness.retrieval.requests) == 2
    assert snapshot["revision"] == 0


class UnsupportedNonApplicableNumericAgent:
    def __init__(self) -> None:
        self.diagnostic_calls = 0
        self.answer_calls = 0

    async def diagnose(self, diagnostic, retrieval):
        self.diagnostic_calls += 1
        hit = retrieval.hits[0]
        return AgentResult(
            outcome="insufficient_evidence",
            verdict="uncertain",
            answer="Норматив 999 Н·м не подтверждён.",
            sources=(
                SourceRef(
                    document=hit.document,
                    page=hit.page,
                    chunk_id=hit.chunk_id,
                    quote=hit.text,
                ),
            ),
        )

    async def answer(self, question, retrieval):
        self.answer_calls += 1
        raise AssertionError("chat is not used in this test")


def test_non_applicable_numeric_value_outside_quote_is_technical_error():
    agent = UnsupportedNonApplicableNumericAgent()
    harness = build_harness(agent=agent)

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )
        snapshot = client.get(f"/api/conversations/{conversation_id}").json()

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "LLM_BAD_RESPONSE"
    assert agent.diagnostic_calls == 2
    assert snapshot["state"] == "NO_CHECK"
    assert snapshot["revision"] == 0
    assert harness.tickets.submissions == []
