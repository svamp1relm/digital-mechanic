from agent.models import AgentResult, SourceRef
from backend.adapters import InMemoryVehicleRepository, MockRetrievalService
from backend.evidence import EvidenceValidator, repair_quote
from backend.tests.conftest import build_harness
from backend.tests.factories import make_hit, make_retrieval, make_vehicle
from backend.tests.test_api_flow import create_conversation
from backend.tests.test_final_core_retries import SequenceChatAgent


INTERLEAVED_TABLE = """14.2 Неисправен датчик или     Проверить давление масла
указатель давления (дублирую- эталонным манометром или
щие приборы)                   диагностическим прибором, при
                               необходимости, заменить
                               датчик или указатель давления"""


def table_hit():
    return make_hit(
        chunk_id="a43f66bdbc4d0eb3b0f58aa73ce45cc49437813d3497a7c77fb72f36506433f7",
        document="536.3902150 РЭ",
        page=218,
        engine_models=("ЯМЗ-536",),
        text=INTERLEAVED_TABLE,
    )


def table_source(quote: str):
    hit = table_hit()
    return SourceRef(
        document=hit.document,
        page=hit.page,
        chunk_id=hit.chunk_id,
        quote=quote,
    )


def test_interleaved_columns_cannot_be_glued_but_short_quotes_remain_valid():
    stitched = (
        "Проверить давление масла\n"
        "эталонным манометром или\n"
        "диагностическим прибором, при\n"
        "необходимости, заменить\n"
        "датчик или указатель давления"
    )

    assert repair_quote(INTERLEAVED_TABLE, stitched) is None
    assert repair_quote(INTERLEAVED_TABLE, "Проверить давление масла") == (
        "Проверить давление масла"
    )
    assert repair_quote(INTERLEAVED_TABLE, "эталонным манометром или") == (
        "эталонным манометром или"
    )


def test_multiline_table_source_is_split_only_into_exact_separate_quotes():
    stitched = (
        "Проверить давление масла\n"
        "эталонным манометром или\n"
        "диагностическим прибором, при\n"
        "необходимости, заменить\n"
        "датчик или указатель давления"
    )
    result = AgentResult(
        outcome="answer",
        verdict="general_only",
        answer="Проверить давление эталонным манометром.",
        sources=(table_source(stitched),),
    )

    sanitized = EvidenceValidator().sanitize_diagnostic(
        result,
        make_retrieval(hits=(table_hit(),)),
        "ЯМЗ-536",
    )

    assert [source.quote for source in sanitized.sources] == [
        "Проверить давление масла",
        "эталонным манометром или",
        "диагностическим прибором, при",
        "необходимости, заменить",
        "датчик или указатель давления",
    ]
    assert all(source.quote in INTERLEAVED_TABLE for source in sanitized.sources)
    assert repair_quote(INTERLEAVED_TABLE, stitched) is None


def test_retry_uses_separate_exact_quotes_without_second_rag():
    invalid = AgentResult(
        outcome="answer",
        verdict="general_only",
        answer="Руководство содержит проверку давления.",
        sources=(
            table_source(
                "Проверить давление масла эталонным манометром или "
                "диагностическим прибором"
            ),
        ),
    )
    valid = AgentResult(
        outcome="answer",
        verdict="general_only",
        answer="Руководство содержит проверку давления.",
        sources=(
            table_source("Проверить давление масла"),
            table_source("эталонным манометром или"),
        ),
    )
    agent = SequenceChatAgent((invalid, valid))
    harness = build_harness(
        vehicles=InMemoryVehicleRepository(
            (make_vehicle().model_copy(update={"engine_model": "ЯМЗ-536", "fuel": "дизель"}),)
        ),
        retrieval=MockRetrievalService(hits=(table_hit(),)),
        agent=agent,
    )

    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        response = client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={"text": "Что указано о проверке давления масла?", "expected_revision": 0},
        )
        snapshot = client.get(f"/api/conversations/{conversation_id}").json()

    assert response.status_code == 200, response.text
    assert [source["quote"] for source in response.json()["sources"]] == [
        "Проверить давление масла",
        "эталонным манометром или",
    ]
    assert agent.answer_calls == 2
    assert len(harness.retrieval.requests) == 2
    assert snapshot["revision"] == 0
    assert harness.tickets.submissions == []
