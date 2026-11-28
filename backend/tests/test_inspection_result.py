from backend.adapters import MockRetrievalService
from backend.tests.conftest import build_harness
from backend.tests.factories import make_applicable_result, make_hit, make_vehicle
from backend.tests.test_api_flow import create_conversation


def angle_harness():
    hit = make_hit(text="Установить угол впрыска по установочным меткам и проверить его.")
    return build_harness(
        retrieval=MockRetrievalService(hits=(hit,)),
        agent=_static_agent(hit),
    )


def _static_agent(hit):
    from backend.tests.test_applicability import StaticAgent

    return StaticAgent(make_applicable_result(hit))


def record(client, conversation_id, result, revision=1):
    return client.post(
        f"/api/conversations/{conversation_id}/inspection-result",
        json={"result": result, "expected_revision": revision},
    )


def test_mismatch_is_saved_and_draft_still_requires_confirmation():
    harness = angle_harness()
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )
        response = record(client, conversation_id, "mismatch")
        assert response.status_code == 200
        snapshot = response.json()
        assert snapshot["inspection_result"] == "mismatch"
        assert snapshot["revision"] == 1
        assert snapshot["diagnostic"]["anomaly_type"] == "F08"
        assert snapshot["diagnostic"]["status"] == "anomaly"
        restored = client.get(f"/api/conversations/{conversation_id}").json()
        assert restored["inspection_result"] == "mismatch"
        draft = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": 1},
        )
        assert draft.status_code == 201
        submitted = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/{draft.json()['draft']['draft_id']}/submit",
            json={"revision": 2, "confirmed": True},
        )
        assert submitted.status_code == 200
        assert submitted.json()["session"]["inspection_result"] == "mismatch"
        repeated = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts/{draft.json()['draft']['draft_id']}/submit",
            json={"revision": 2, "confirmed": True},
        )
        assert repeated.status_code == 409

    assert len(harness.tickets.submissions) == 1


def test_matches_blocks_angle_draft_without_changing_f08_or_ticket_count():
    harness = angle_harness()
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        diagnostic = client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )
        assert diagnostic.status_code == 200
        response = record(client, conversation_id, "matches")
        assert response.status_code == 200
        snapshot = response.json()
        assert snapshot["inspection_result"] == "matches"
        assert snapshot["state"] == "EVIDENCE_READY"
        assert snapshot["diagnostic"]["status"] == "anomaly"
        assert snapshot["can_create_draft"] is False
        draft = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": 1},
        )
        assert draft.status_code == 409

    assert harness.tickets.submissions == []


def test_matches_does_not_block_other_f08_procedures():
    hit = make_hit(text="Проверить топливную аппаратуру и форсунки по руководству.")
    harness = build_harness(
        retrieval=MockRetrievalService(hits=(hit,)),
        agent=_static_agent(hit),
    )
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )
        response = record(client, conversation_id, "matches")
        assert response.status_code == 200
        assert response.json()["can_create_draft"] is True
        draft = client.post(
            f"/api/conversations/{conversation_id}/ticket-drafts",
            json={"expected_revision": 1},
        )
        assert draft.status_code == 201


def test_new_check_clears_inspection_result_and_previous_ticket_context():
    harness = angle_harness()
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )
        record(client, conversation_id, "mismatch")
        response = client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-NORMAL", "expected_revision": 1},
        )
        assert response.status_code == 200
        snapshot = response.json()
        assert snapshot["inspection_result"] is None
        assert snapshot["active_draft"] is None
        assert snapshot["ticket_number"] is None
        assert snapshot["revision"] == 2


def test_other_engine_cannot_record_timing_mark_inspection():
    hit = make_hit(
        document="536.01.02 РК",
        engine_models=("ЯМЗ-536",),
        text="Проверить топливную аппаратуру.",
    )
    harness = build_harness(
        vehicles=type("Vehicles", (), {
            "list_vehicles": lambda self: (make_vehicle().model_copy(update={"engine_model": "ЯМЗ-536"}),),
            "get_vehicle": lambda self, vehicle_id: make_vehicle().model_copy(update={"engine_model": "ЯМЗ-536"}),
        })(),
        retrieval=MockRetrievalService(hits=(hit,)),
        agent=_static_agent(hit),
    )
    with harness.client() as client:
        conversation_id = create_conversation(client)["conversation_id"]
        client.post(
            f"/api/conversations/{conversation_id}/diagnostics",
            json={"session_id": "S-ANOMALY", "expected_revision": 0},
        )
        response = record(client, conversation_id, "matches")
        assert response.status_code == 409
        snapshot = client.get(f"/api/conversations/{conversation_id}").json()
        assert snapshot["inspection_result"] is None
        assert snapshot["diagnostic"]["anomaly_type"] == "F08"


def test_angle_classifier_uses_timing_meaning_instead_of_broad_part_words():
    from backend.state import is_angle_adjustment

    angle_procedures = (
        "Выставить опережение впрыска по рискам на муфте.",
        "Проверить фазы газораспределения и совместить установочные метки.",
        "Восстановить правильный угол раннего впрыска топлива.",
        "Сверить метки ТНВД и отрегулировать топливный насос.",
    )
    unrelated_procedures = (
        "Проверить шестерню привода масляного насоса.",
        "Установить установочный кронштейн генератора.",
        "Проверить форсунки и топливную аппаратуру.",
        "Заменить шестерню распределительного вала.",
    )
    for text in angle_procedures:
        result = make_applicable_result(make_hit(text=text)).model_copy(
            update={"procedure": text, "works": (text,)}
        )
        assert is_angle_adjustment("matches", result), text
        assert not is_angle_adjustment("mismatch", result), text
        assert not is_angle_adjustment(None, result), text
    for text in unrelated_procedures:
        result = make_applicable_result(make_hit(text=text)).model_copy(
            update={"procedure": text, "works": (text,)}
        )
        assert not is_angle_adjustment("matches", result), text
