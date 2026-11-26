from agent.service import MockAgentService
from backend.tests.conftest import build_harness
from backend.tests.test_api_flow import create_conversation, diagnose


class MalformedDiagnosticAgent(MockAgentService):
    async def diagnose(self, diagnostic, retrieval):
        return {"outcome": "answer"}


class MalformedChatAgent(MockAgentService):
    async def answer(self, question, retrieval):
        return {"answer": 42}


class MalformedRetrieval:
    index_build_id = "mock-index-v1"

    async def search(self, **kwargs):
        return {"index_build_id": "mock-index-v1"}


class MalformedML:
    async def diagnose(self, vehicle_id, session_id):
        return {"status": "normal"}


def test_malformed_diagnostic_agent_is_llm_bad_response_without_state_change():
    harness = build_harness(agent=MalformedDiagnosticAgent())
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )
        assert response.status_code == 502
        assert response.json()["error"]["code"] == "LLM_BAD_RESPONSE"
        snapshot = client.get(f"/api/conversations/{conversation_id}").json()
        assert snapshot["state"] == "NO_CHECK"
        assert snapshot["revision"] == 0
        assert snapshot["session_id"] is None


def test_malformed_chat_agent_does_not_change_ready_snapshot():
    harness = build_harness(agent=MalformedChatAgent())
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        ready = diagnose(client, conversation_id)
        response = client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={"text": "Вопрос", "expected_revision": 1},
        )
        assert response.status_code == 502
        assert response.json()["error"]["code"] == "LLM_BAD_RESPONSE"
        assert client.get(f"/api/conversations/{conversation_id}").json() == ready


def test_malformed_retrieval_and_ml_have_specific_errors():
    retrieval_harness = build_harness(retrieval=MalformedRetrieval())
    with retrieval_harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "RAG_UNAVAILABLE"

    ml_harness = build_harness(ml=MalformedML())
    with ml_harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )
        assert response.status_code == 502
        assert response.json()["error"]["code"] == "ML_BAD_RESPONSE"
        snapshot = client.get(f"/api/conversations/{conversation_id}").json()
        assert snapshot["state"] == "NO_CHECK"
        assert snapshot["revision"] == 0
