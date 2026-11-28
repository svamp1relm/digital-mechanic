from backend.adapters import MockRetrievalService
from backend.questions import is_glossary_question
from backend.tests.conftest import build_harness
from backend.tests.test_api_flow import create_conversation, diagnose


def test_glossary_question_does_not_call_rag():
    harness = build_harness()
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        diagnose(client, conversation_id)
        harness.retrieval.requests.clear()

        response = client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={"text": "Что такое OCR?", "expected_revision": 1},
        )

        assert response.status_code == 200
        payload = response.json()
        assert "Optical Character Recognition" in payload["answer"]
        assert "распознавание текста" in payload["answer"]
        assert "общее пояснение" in payload["answer"]
        assert payload["sources"] == []
        assert payload["session"]["revision"] == 1
        assert harness.retrieval.requests == []


def test_no_candidates_shows_completed_checks_without_empty_retry():
    harness = build_harness(retrieval=MockRetrievalService(hits=()))
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        diagnose(client, conversation_id)

        response = client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={"text": "Как проверить систему EGR?", "expected_revision": 1},
        )

        assert response.status_code == 200
        answer = response.json()["answer"]
        assert "Проверены текстовый слой и OCR" in answer
        assert "фильтром двигателя ЯМЗ-236М2" in answer
        assert "Ответ не найден" in answer
        assert "повторный поиск" not in answer.casefold()
        assert response.json()["sources"] == []


def test_glossary_classification_does_not_capture_manual_questions():
    assert is_glossary_question("Что такое OCR?")
    assert is_glossary_question("Расшифруй API")
    assert not is_glossary_question("Что значит EGR?")
    assert not is_glossary_question("Что такое тепловой зазор клапана?")
    assert not is_glossary_question("Что означает низкое давление масла?")
    assert not is_glossary_question("Что такое OCR и как проверить его?")
    assert not is_glossary_question("Как проверить систему EGR по руководству?")
    assert not is_glossary_question("Почему шумит коробка передач?")
