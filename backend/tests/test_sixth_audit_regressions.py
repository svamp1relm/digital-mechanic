from agent.models import AgentResult
from backend.tests.conftest import build_harness
from backend.tests.test_agent_retry import ChatSequenceAgent, SequenceAgent
from backend.tests.test_api_flow import create_conversation


def test_validation_trace_preserves_raw_sanitized_retry_and_retrieval_metadata():
    agent = SequenceAgent(valid_after_retry=True)
    harness = build_harness(agent=agent)

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )

    assert response.status_code == 200
    traces = harness.service.validation_traces_for(conversation_id)
    assert len(traces) == 1
    trace = traces[0]
    assert trace["operation"] == "diagnostics"
    assert trace["outcome"] == "success"
    assert len(trace["attempts"]) == 2
    assert "raw_result" in trace["attempts"][0]
    assert trace["attempts"][0]["outcome"] == "error"
    assert "raw_result" in trace["attempts"][1]
    assert "sanitized_result" in trace["attempts"][1]
    assert trace["attempts"][1]["outcome"] == "success"
    assert trace["retrieval"]["hits"]
    assert all(
        set(hit) == {"document", "page", "chunk_id"}
        for hit in trace["retrieval"]["hits"]
    )


def test_validation_trace_preserves_terminal_chat_error_for_each_attempt():
    invalid = AgentResult(
        outcome="answer",
        verdict="general_only",
        answer="Технический ответ без источника.",
        sources=(),
    )
    agent = ChatSequenceAgent((invalid, invalid))
    harness = build_harness(agent=agent)

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={"text": "Что требуется проверить?", "expected_revision": 0},
        )

    assert response.status_code == 502
    trace = harness.service.validation_traces_for(conversation_id)[0]
    assert trace["operation"] == "chat"
    assert trace["outcome"] == "error"
    assert len(trace["attempts"]) == 2
    assert [attempt["outcome"] for attempt in trace["attempts"]] == ["error", "error"]
    assert all(
        attempt["error"]["code"] == "LLM_BAD_RESPONSE"
        for attempt in trace["attempts"]
    )
