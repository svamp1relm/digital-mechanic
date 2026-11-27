from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient

from agent.service import MockAgentService
from backend.adapters import (
    InMemoryVehicleRepository,
    VehicleRepository,
    MockMLAdapter,
    MockRetrievalService,
    MockTicketGateway,
)
from backend.api import create_app
from backend.application import ApplicationService
from backend.models import Diagnostic
from backend.tests.factories import make_diagnostic, make_vehicle


@dataclass
class Harness:
    service: ApplicationService
    ml: MockMLAdapter
    retrieval: MockRetrievalService
    agent: MockAgentService
    tickets: MockTicketGateway

    def client(self) -> TestClient:
        return TestClient(create_app(self.service))


def build_harness(
    *,
    diagnostics: tuple[Diagnostic, ...] | None = None,
    retrieval: MockRetrievalService | None = None,
    agent: MockAgentService | None = None,
    tickets: MockTicketGateway | None = None,
    ml: MockMLAdapter | None = None,
    vehicles: VehicleRepository | None = None,
) -> Harness:
    if diagnostics is None:
        diagnostics = (
            make_diagnostic(),
            make_diagnostic(
                "S-NORMAL",
                status="normal",
                anomaly_type=None,
                anomaly_title=None,
                anomaly_score=0.1,
                description="Признаков неисправности нет",
            ),
            make_diagnostic("S-BAD", signal_quality="bad"),
            make_diagnostic("S-LOW", confidence=0.49, signal_quality="warning"),
        )
    ml = ml or MockMLAdapter(diagnostics)
    retrieval = retrieval or MockRetrievalService()
    agent = agent or MockAgentService()
    tickets = tickets or MockTicketGateway()
    service = ApplicationService(
        vehicles=vehicles or InMemoryVehicleRepository((make_vehicle(),)),
        ml=ml,
        retrieval=retrieval,
        agent=agent,
        tickets=tickets,
    )
    return Harness(service, ml, retrieval, agent, tickets)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def harness() -> Harness:
    return build_harness()
