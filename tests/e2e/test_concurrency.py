import asyncio

import pytest

from tests.support.doubles import FakeAgent, FakeML, FakeRetrieval, FakeTickets
from tests.support.factories import (
    ANOMALY_CHECK,
    ANOMALY_TITLE,
    NORMAL_CHECK,
    default_diagnostics,
)
from tests.support.harness import build_harness, create_conversation, prepare_draft


@pytest.mark.anyio
async def test_parallel_submit_has_one_toir_call():
    tickets = FakeTickets(block=True)
    harness = build_harness(tickets=tickets)
    async with harness.http_client() as client:
        conversation_id, _, draft_response = await prepare_draft(client)
        draft = draft_response["draft"]
        path = (
            f"/api/conversations/{conversation_id}/ticket-drafts/"
            f"{draft['draft_id']}/submit"
        )
        payload = {"revision": draft["revision"], "confirmed": True}
        first_task = asyncio.create_task(client.post(path, json=payload))
        try:
            await asyncio.wait_for(tickets.started.wait(), timeout=2)
            parallel_response = await client.post(path, json=payload)
        finally:
            tickets.release.set()
        first_response = await asyncio.wait_for(first_task, timeout=2)

        assert first_response.status_code == 200, first_response.text
        assert first_response.json()["ticket_number"] == "TKT-0001"
        assert parallel_response.status_code == 409
        assert parallel_response.json()["error"]["code"] == "SUBMIT_IN_PROGRESS"
        assert len(tickets.submissions) == 1

        repeated_response = await client.post(path, json=payload)
        assert repeated_response.status_code == 409
        assert repeated_response.json()["error"]["code"] == "TICKET_ALREADY_SUBMITTED"
        assert len(tickets.submissions) == 1


@pytest.mark.anyio
async def test_second_diagnostic_is_rejected_while_first_is_active():
    ml = FakeML(default_diagnostics(), block_on=ANOMALY_CHECK)
    harness = build_harness(ml=ml)
    async with harness.http_client() as client:
        snapshot = await create_conversation(client)
        conversation_id = snapshot["conversation_id"]
        first_task = asyncio.create_task(
            client.post(
                f"/api/conversations/{conversation_id}/diagnostics",
                json={"session_id": ANOMALY_CHECK, "expected_revision": 0},
            )
        )
        try:
            await asyncio.wait_for(ml.started.wait(), timeout=2)
            competing = await client.post(
                f"/api/conversations/{conversation_id}/diagnostics",
                json={"session_id": NORMAL_CHECK, "expected_revision": 0},
            )
        finally:
            ml.release.set()
        first = await asyncio.wait_for(first_task, timeout=2)

        assert competing.status_code == 409
        assert competing.json()["error"]["code"] == "OPERATION_IN_PROGRESS"
        assert first.status_code == 200, first.text
        assert first.json()["session_id"] == ANOMALY_CHECK
        assert first.json()["state"] == "EVIDENCE_READY"


@pytest.mark.anyio
@pytest.mark.parametrize("late_stage", ["ml", "retrieval", "agent"])
async def test_late_old_diagnostic_cannot_overwrite_new_check(late_stage):
    ml = FakeML(
        default_diagnostics(),
        block_on=ANOMALY_CHECK if late_stage == "ml" else None,
    )
    retrieval = FakeRetrieval(
        block_on=ANOMALY_CHECK if late_stage == "retrieval" else None
    )
    agent = FakeAgent(
        block_on_anomaly_title=ANOMALY_TITLE if late_stage == "agent" else None
    )
    harness = build_harness(ml=ml, retrieval=retrieval, agent=agent)
    gate = {"ml": ml, "retrieval": retrieval, "agent": agent}[late_stage]

    async with harness.http_client() as client:
        snapshot = await create_conversation(client)
        conversation_id = snapshot["conversation_id"]
        old_task = asyncio.create_task(
            client.post(
                f"/api/conversations/{conversation_id}/diagnostics",
                json={"session_id": ANOMALY_CHECK, "expected_revision": 0},
            )
        )
        try:
            await asyncio.wait_for(gate.started.wait(), timeout=2)
            record = harness.service._sessions[conversation_id]
            async with record.lock:
                assert record.active_operation is not None
                record.active_operation = None
            latest_response = await client.post(
                f"/api/conversations/{conversation_id}/diagnostics",
                json={"session_id": NORMAL_CHECK, "expected_revision": 0},
            )
        finally:
            gate.release.set()
        old_response = await asyncio.wait_for(old_task, timeout=2)

        assert latest_response.status_code == 200, latest_response.text
        latest = latest_response.json()
        assert latest["session_id"] == NORMAL_CHECK
        assert latest["state"] == "NORMAL"
        assert latest["revision"] == 1
        assert latest["active_draft"] is None
        assert latest["ticket_number"] is None
        assert old_response.status_code == 409
        assert old_response.json()["error"]["code"] == "STALE_SESSION"

        snapshot_response = await client.get(f"/api/conversations/{conversation_id}")
        assert snapshot_response.status_code == 200
        assert snapshot_response.json() == latest
        assert harness.tickets.submissions == []
