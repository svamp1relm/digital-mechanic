from dataclasses import dataclass

import httpx
from fastapi import FastAPI

from agent.orchestrator import DeclarativeToolOrchestrator
from backend.adapters import InMemoryVehicleRepository
from backend.api import create_app
from backend.application import ApplicationService
from backend.models import Diagnostic
from tests.support.doubles import FakeAgent, FakeML, FakeRetrieval, FakeTickets
from tests.support.factories import (
    ANOMALY_CHECK,
    VEHICLE_ID,
    default_diagnostics,
    make_vehicle,
)


@dataclass
class Harness:
    service: ApplicationService
    app: FastAPI
    ml: FakeML
    retrieval: FakeRetrieval
    agent: FakeAgent
    tickets: FakeTickets

    def http_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://mock-backend.test",
        )


def build_harness(
    *,
    diagnostics: tuple[Diagnostic, ...] | None = None,
    ml: FakeML | None = None,
    retrieval: FakeRetrieval | None = None,
    agent: FakeAgent | None = None,
    tickets: FakeTickets | None = None,
    orchestrator: DeclarativeToolOrchestrator | None = None,
) -> Harness:
    diagnostics = default_diagnostics() if diagnostics is None else diagnostics
    ml = FakeML(diagnostics) if ml is None else ml
    retrieval = FakeRetrieval() if retrieval is None else retrieval
    agent = FakeAgent() if agent is None else agent
    tickets = FakeTickets() if tickets is None else tickets
    service = ApplicationService(
        vehicles=InMemoryVehicleRepository((make_vehicle(),)),
        ml=ml,
        retrieval=retrieval,
        agent=agent,
        tickets=tickets,
        orchestrator=orchestrator,
    )
    return Harness(
        service=service,
        app=create_app(service),
        ml=ml,
        retrieval=retrieval,
        agent=agent,
        tickets=tickets,
    )


async def create_conversation(client: httpx.AsyncClient) -> dict:
    response = await client.post(
        "/api/conversations",
        json={"vehicle_id": VEHICLE_ID},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def diagnose(
    client: httpx.AsyncClient,
    conversation_id: str,
    session_id: str = ANOMALY_CHECK,
    revision: int = 0,
) -> dict:
    response = await client.post(
        f"/api/conversations/{conversation_id}/diagnostics",
        json={"session_id": session_id, "expected_revision": revision},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def create_draft(
    client: httpx.AsyncClient,
    conversation_id: str,
    revision: int = 1,
) -> dict:
    response = await client.post(
        f"/api/conversations/{conversation_id}/ticket-drafts",
        json={"expected_revision": revision},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def prepare_draft(
    client: httpx.AsyncClient,
) -> tuple[str, dict, dict]:
    snapshot = await create_conversation(client)
    conversation_id = snapshot["conversation_id"]
    ready = await diagnose(client, conversation_id)
    draft_response = await create_draft(
        client,
        conversation_id,
        ready["revision"],
    )
    return conversation_id, ready, draft_response
