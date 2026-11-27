from backend.adapters import MockRetrievalService
from backend.evidence import repair_quote
from backend.numeric import normalize_quote, numeric_requirements
from backend.tests.conftest import build_harness
from backend.tests.factories import make_hit
from backend.tests.test_api_flow import create_conversation
from backend.tests.test_conflicts import source, torque_fixtures
from backend.tests.test_final_core_retries import SequenceChatAgent, valid_torque_result


TABLE_TEXT = """Момент затяжки
Резьбовое соединение
Н·м (кгс·м)
Болты крепления крышек коренных подшипников:
− вертикальные 430-470 (43-47)"""


def test_glued_table_heading_is_rejected_but_continuous_quote_is_preserved():
    assert repair_quote(TABLE_TEXT, "Момент затяжки Н·м (кгс·м)") is None

    continuous = (
        "Момент затяжки\nРезьбовое соединение\nН·м (кгс·м)\n"
        "Болты крепления крышек коренных подшипников:"
    )
    assert repair_quote(TABLE_TEXT, continuous) == normalize_quote(continuous)

    value = "не менее 430-470 Н·м (43-47 кгс·м)"
    assert repair_quote(TABLE_TEXT, "430-470 (43-47)") == "430-470 (43-47)"
    assert numeric_requirements("не менее 430-470 Н·м (43-47 кгс·м)") >= {
        "430 Н·м",
        "470 Н·м",
        "43 кгс·м",
        "47 кгс·м",
    }
    assert value == "не менее 430-470 Н·м (43-47 кгс·м)"


def test_torque_retry_receives_exact_quote_error_without_second_rag():
    two, three, _ = torque_fixtures()
    layout_hit = make_hit(
        chunk_id="5a538c2e3994f278a453b2f6da4635b37715945b0d2adabb3a66080897af2484",
        document="236-3902150-Б РЭ",
        page=68,
        text=TABLE_TEXT,
    )
    invalid = valid_torque_result().model_copy(
        update={
            "sources": (
                *valid_torque_result().sources[:2],
                source(layout_hit, "Момент затяжки Н·м (кгс·м)"),
            )
        }
    )
    continuous_quote = (
        "Момент затяжки\nРезьбовое соединение\nН·м (кгс·м)\n"
        "Болты крепления крышек коренных подшипников:\n"
        "− вертикальные 430-470 (43-47)"
    )
    valid = valid_torque_result().model_copy(
        update={
            "sources": (
                *valid_torque_result().sources[:2],
                source(layout_hit, continuous_quote),
            )
        }
    )
    agent = SequenceChatAgent((invalid, valid))
    harness = build_harness(
        retrieval=MockRetrievalService(hits=(two, three, layout_hit)), agent=agent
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
    assert any(
        layout_hit.chunk_id in warning
        and "Момент затяжки Н·м (кгс·м)" in warning
        for warning in agent.retry_warnings
    )
    assert len(harness.retrieval.requests) == 2
    assert snapshot["revision"] == 0
    assert response.json()["sources"][-1]["quote"] == normalize_quote(continuous_quote)
    assert harness.tickets.submissions == []
