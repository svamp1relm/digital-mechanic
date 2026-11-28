import asyncio

import pytest

from backend.adapters import MockTicketGateway, TicketResult
from backend.errors import AppError
from backend.tests.conftest import build_harness
from backend.tests.factories import make_diagnostic


class BlockingML:
    def __init__(self):
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = []

    async def diagnose(self, vehicle_id, session_id):
        self.calls.append((vehicle_id, session_id))
        if session_id == "S-ANOMALY":
            self.started.set()
            await self.release.wait()
            return make_diagnostic(session_id)
        return make_diagnostic(
            session_id,
            status="normal",
            anomaly_type=None,
            anomaly_title=None,
        )


class FlakyML:
    def __init__(self):
        self.calls = []
        self.failures = {"S-ANOMALY": 1}

    async def diagnose(self, vehicle_id, session_id):
        self.calls.append((vehicle_id, session_id))
        if self.failures.get(session_id, 0):
            self.failures[session_id] -= 1
            raise AppError(504, "ML_TIMEOUT", "Таймаут", retryable=True)
        if session_id == "S-NORMAL":
            return make_diagnostic(
                session_id,
                status="normal",
                anomaly_type=None,
                anomaly_title=None,
            )
        return make_diagnostic(session_id)


class BlockingTicketGateway(MockTicketGateway):
    def __init__(self):
        super().__init__()
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def submit(self, payload):
        self.submissions.append(payload)
        self.started.set()
        await self.release.wait()
        return TicketResult("TKT-0001", "created")


@pytest.mark.anyio
async def test_parallel_submit_calls_toir_only_once():
    tickets = BlockingTicketGateway()
    harness = build_harness(tickets=tickets)
    snapshot = harness.service.create_conversation("V-1")
    conversation_id = snapshot.conversation_id
    await harness.service.diagnose(conversation_id, "S-ANOMALY", 0)
    draft_response = await harness.service.create_draft(conversation_id, 1)
    draft_id = draft_response.draft.draft_id

    first = asyncio.create_task(
        harness.service.submit(conversation_id, draft_id, 2, True)
    )
    await asyncio.wait_for(tickets.started.wait(), timeout=1)
    with pytest.raises(AppError) as error:
        await harness.service.submit(conversation_id, draft_id, 2, True)
    assert error.value.status_code == 409
    assert error.value.code == "SUBMIT_IN_PROGRESS"
    assert len(tickets.submissions) == 1

    tickets.release.set()
    result = await asyncio.wait_for(first, timeout=1)
    assert result.ticket_number == "TKT-0001"
    assert result.session.state == "SUBMITTED"


@pytest.mark.anyio
async def test_changing_operations_are_locked():
    ml = BlockingML()
    harness = build_harness(ml=ml)
    conversation_id = harness.service.create_conversation("V-1").conversation_id
    first = asyncio.create_task(
        harness.service.diagnose(conversation_id, "S-ANOMALY", 0)
    )
    await asyncio.wait_for(ml.started.wait(), timeout=1)

    with pytest.raises(AppError) as error:
        await harness.service.diagnose(conversation_id, "S-NORMAL", 0)
    assert error.value.code == "OPERATION_IN_PROGRESS"
    assert len(ml.calls) == 1

    ml.release.set()
    result = await asyncio.wait_for(first, timeout=1)
    assert result.state == "EVIDENCE_READY"


@pytest.mark.anyio
async def test_late_diagnostic_commit_cannot_overwrite_newer_check():
    ml = BlockingML()
    harness = build_harness(ml=ml)
    conversation_id = harness.service.create_conversation("V-1").conversation_id
    session = harness.service._sessions[conversation_id]

    first = asyncio.create_task(
        harness.service.diagnose(conversation_id, "S-ANOMALY", 0)
    )
    await asyncio.wait_for(ml.started.wait(), timeout=1)
    async with session.lock:
        session.active_operation = None

    latest = await harness.service.diagnose(conversation_id, "S-NORMAL", 0)
    assert latest.state == "NORMAL"
    assert latest.revision == 1
    assert latest.session_id == "S-NORMAL"

    ml.release.set()
    with pytest.raises(AppError) as error:
        await asyncio.wait_for(first, timeout=1)
    assert error.value.code == "STALE_SESSION"
    assert harness.service.get_snapshot(conversation_id) == latest


@pytest.mark.anyio
async def test_technical_error_preserves_last_good_snapshot_and_allows_retry():
    ml = FlakyML()
    harness = build_harness(ml=ml)
    conversation_id = harness.service.create_conversation("V-1").conversation_id
    normal = await harness.service.diagnose(conversation_id, "S-NORMAL", 0)
    assert normal.revision == 1

    with pytest.raises(AppError) as error:
        await harness.service.diagnose(conversation_id, "S-ANOMALY", 1)
    assert error.value.code == "ML_TIMEOUT"
    preserved = harness.service.get_snapshot(conversation_id)
    assert preserved == normal

    recovered = await harness.service.diagnose(conversation_id, "S-ANOMALY", 1)
    assert recovered.state == "EVIDENCE_READY"
    assert recovered.revision == 2


class UncertainTicketGateway(MockTicketGateway):
    async def submit(self, payload):
        self.submissions.append(payload)
        raise AppError(504, "TOIR_TIMEOUT", "Исход неизвестен", retryable=True)


@pytest.mark.anyio
async def test_uncertain_submit_preserves_draft_without_false_ticket_number():
    tickets = UncertainTicketGateway()
    harness = build_harness(tickets=tickets)
    conversation_id = harness.service.create_conversation("V-1").conversation_id
    await harness.service.diagnose(conversation_id, "S-ANOMALY", 0)
    draft = await harness.service.create_draft(conversation_id, 1)

    with pytest.raises(AppError) as error:
        await harness.service.submit(
            conversation_id, draft.draft.draft_id, 2, True
        )
    assert error.value.code == "TOIR_TIMEOUT"
    snapshot = harness.service.get_snapshot(conversation_id)
    assert snapshot.state == "DRAFT_READY"
    assert snapshot.revision == 2
    assert snapshot.ticket_number is None
    assert snapshot.active_draft == draft.draft
    assert snapshot.submit_outcome_unknown is True
    assert len(tickets.submissions) == 1
    stored = harness.service._sessions[conversation_id].active_draft
    assert stored.submit_outcome_unknown is True
