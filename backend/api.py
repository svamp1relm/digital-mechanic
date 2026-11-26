import os
from pathlib import Path

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from agent.service import MockAgentService
from backend.adapters import (
    HttpMLAdapter,
    HttpTicketGateway,
    JsonVehicleRepository,
    MockRetrievalService,
)
from backend.application import ApplicationService
from backend.errors import AppError
from backend.models import (
    CreateConversationRequest,
    CreateDraftRequest,
    DiagnosticRequest,
    DraftResponse,
    MessageRequest,
    MessageResponse,
    SessionSnapshot,
    SubmitRequest,
    SubmitResponse,
    Vehicle,
)


LEGACY_TICKET_FIELDS = {
    "fault_id",
    "diagnosis",
    "priority",
    "works",
    "parts",
    "source_pages",
}


def create_app(service: ApplicationService | None = None) -> FastAPI:
    if service is None:
        root = Path(__file__).resolve().parent.parent
        service = ApplicationService(
            vehicles=JsonVehicleRepository(root / "data" / "vehicles.json"),
            ml=HttpMLAdapter(os.getenv("MOCK_ML_URL", "http://127.0.0.1:8001")),
            retrieval=MockRetrievalService(),
            agent=MockAgentService(),
            tickets=HttpTicketGateway(
                os.getenv("MOCK_TOIR_URL", "http://127.0.0.1:8002")
            ),
        )
    app = FastAPI(title="Цифровой механик", version="g1-mock")
    app.state.service = service

    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=exc.body())

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _: Request, exc: RequestValidationError
    ) -> JSONResponse:
        fields = {
            str(error["loc"][-1])
            for error in exc.errors()
            if error.get("type") == "extra_forbidden" and error.get("loc")
        }
        if fields & LEGACY_TICKET_FIELDS:
            error = AppError(
                418,
                "LEGACY_FIELDS_UNSUPPORTED",
                "Устаревшие поля заявки не поддерживаются.",
                details={"fields": sorted(fields & LEGACY_TICKET_FIELDS)},
            )
        else:
            error = AppError(
                status.HTTP_400_BAD_REQUEST,
                "VALIDATION_ERROR",
                "Запрос не соответствует схеме.",
                details={
                    "fields": [
                        {"location": list(item["loc"]), "message": item["msg"]}
                        for item in exc.errors()
                    ]
                },
            )
        return JSONResponse(status_code=error.status_code, content=error.body())

    @app.get("/api/vehicles", response_model=tuple[Vehicle, ...])
    async def vehicles() -> tuple[Vehicle, ...]:
        return service.list_vehicles()

    @app.post(
        "/api/conversations",
        response_model=SessionSnapshot,
        status_code=status.HTTP_201_CREATED,
    )
    async def create_conversation(
        payload: CreateConversationRequest,
    ) -> SessionSnapshot:
        return service.create_conversation(payload.vehicle_id)

    @app.get("/api/conversations/{conversation_id}", response_model=SessionSnapshot)
    async def get_conversation(conversation_id: str) -> SessionSnapshot:
        return service.get_snapshot(conversation_id)

    @app.post(
        "/api/conversations/{conversation_id}/diagnostics",
        response_model=SessionSnapshot,
    )
    async def diagnose(
        conversation_id: str, payload: DiagnosticRequest
    ) -> SessionSnapshot:
        return await service.diagnose(
            conversation_id, payload.session_id, payload.expected_revision
        )

    @app.post(
        "/api/conversations/{conversation_id}/messages",
        response_model=MessageResponse,
    )
    async def send_message(
        conversation_id: str, payload: MessageRequest
    ) -> MessageResponse:
        return await service.send_message(
            conversation_id, payload.text, payload.expected_revision
        )

    @app.post(
        "/api/conversations/{conversation_id}/ticket-drafts",
        response_model=DraftResponse,
        status_code=status.HTTP_201_CREATED,
    )
    async def create_draft(
        conversation_id: str, payload: CreateDraftRequest
    ) -> DraftResponse:
        return await service.create_draft(conversation_id, payload.expected_revision)

    @app.post(
        "/api/conversations/{conversation_id}/ticket-drafts/{draft_id}/submit",
        response_model=SubmitResponse,
    )
    async def submit(
        conversation_id: str, draft_id: str, payload: SubmitRequest
    ) -> SubmitResponse:
        return await service.submit(
            conversation_id, draft_id, payload.revision, payload.confirmed
        )

    return app
