import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import httpx
from pydantic import ValidationError

from agent.models import RetrievalHit, RetrievalResponse
from backend.errors import AppError
from backend.models import CheckRef, Diagnostic, Vehicle


class VehicleRepository(Protocol):
    def list_vehicles(self) -> tuple[Vehicle, ...]: ...

    def get_vehicle(self, vehicle_id: str) -> Vehicle: ...


class MLAdapter(Protocol):
    async def diagnose(self, vehicle_id: str, session_id: str) -> Diagnostic: ...


class RetrievalService(Protocol):
    @property
    def index_build_id(self) -> str: ...

    async def search(
        self,
        query: str,
        engine_model: str,
        vehicle_id: str,
        session_id: str | None,
        limit: int = 5,
        after: int = 1,
    ) -> RetrievalResponse: ...


@dataclass(frozen=True)
class TicketResult:
    ticket_id: str
    status: str


class TicketGateway(Protocol):
    async def submit(self, payload: dict[str, Any]) -> TicketResult: ...


class JsonVehicleRepository:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._vehicles: tuple[Vehicle, ...] | None = None

    def _load(self) -> tuple[Vehicle, ...]:
        if self._vehicles is not None:
            return self._vehicles
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            vehicles = tuple(
                Vehicle(
                    vehicle_id=item["vehicle_id"],
                    label=(
                        f"{item['make']} {item['model'] or item['vehicle_id']} "
                        f"({item['garage_no']})"
                    ),
                    model=item["model"],
                    engine_model=item["engine_model"],
                    fuel=item.get("fuel"),
                    checks=tuple(
                        CheckRef(
                            session_id=check["session_id"],
                            checked_at=check["checked_at"],
                        )
                        for check in item["sessions"]
                    ),
                )
                for item in raw["vehicles"]
            )
        except (OSError, ValueError, KeyError, TypeError, ValidationError) as exc:
            raise AppError(
                503,
                "DATA_UNAVAILABLE",
                "Данные машин и проверок временно недоступны.",
                retryable=True,
            ) from exc
        self._vehicles = vehicles
        return vehicles

    def list_vehicles(self) -> tuple[Vehicle, ...]:
        return self._load()

    def get_vehicle(self, vehicle_id: str) -> Vehicle:
        for vehicle in self._load():
            if vehicle.vehicle_id == vehicle_id:
                return vehicle
        raise AppError(404, "VEHICLE_NOT_FOUND", "Машина не найдена.")


class InMemoryVehicleRepository:
    def __init__(self, vehicles: tuple[Vehicle, ...]) -> None:
        self._vehicles = vehicles

    def list_vehicles(self) -> tuple[Vehicle, ...]:
        return self._vehicles

    def get_vehicle(self, vehicle_id: str) -> Vehicle:
        for vehicle in self._vehicles:
            if vehicle.vehicle_id == vehicle_id:
                return vehicle
        raise AppError(404, "VEHICLE_NOT_FOUND", "Машина не найдена.")


class MockMLAdapter:
    def __init__(self, diagnostics: tuple[Diagnostic, ...]) -> None:
        self._diagnostics = {
            (item.vehicle_id, item.session_id): item for item in diagnostics
        }
        self.calls: list[tuple[str, str]] = []

    async def diagnose(self, vehicle_id: str, session_id: str) -> Diagnostic:
        self.calls.append((vehicle_id, session_id))
        try:
            return self._diagnostics[(vehicle_id, session_id)]
        except KeyError as exc:
            raise AppError(404, "CHECK_NOT_FOUND", "Проверка не найдена у этой машины.") from exc


@dataclass(frozen=True)
class RecordedRetrievalRequest:
    query: str
    engine_model: str
    vehicle_id: str
    session_id: str | None
    limit: int


class MockRetrievalService:
    DOCUMENTS = {
        "ЯМЗ-236М2": "236.01.01 РК",
        "ЯМЗ-536": "536.01.02 РК",
        "ЗМЗ-5234.10": "Двигатели ЗМЗ-5234.10 со сцеплением. Руководство по ремонту",
        "ЗМЗ-40904.10": "Руководство по эксплуатации, техническому обслуживанию и ремонту",
        "ЗМЗ-40905.10": "Руководство по эксплуатации, техническому обслуживанию и ремонту",
    }

    def __init__(
        self,
        hits: tuple[RetrievalHit, ...] | None = None,
        index_build_id: str = "mock-index-v1",
    ) -> None:
        self._hits = hits
        self._index_build_id = index_build_id
        self.requests: list[RecordedRetrievalRequest] = []

    @property
    def index_build_id(self) -> str:
        return self._index_build_id

    async def search(
        self,
        query: str,
        engine_model: str,
        vehicle_id: str,
        session_id: str | None,
        limit: int = 5,
        after: int = 1,
    ) -> RetrievalResponse:
        self.requests.append(
            RecordedRetrievalRequest(query, engine_model, vehicle_id, session_id, limit)
        )
        hits = self._hits
        if hits is None:
            document = self.DOCUMENTS.get(engine_model, "mock-manual")
            hits = (
                RetrievalHit(
                    chunk_id=f"mock-{engine_model}-1",
                    text=(
                        f"Для двигателя {engine_model} проверьте указанный узел: {query}. "
                        "Выполните ремонт по процедуре руководства."
                    ),
                    document=document,
                    page=1,
                    engine_models=(engine_model,),
                    score=1.0,
                    extraction_method="text",
                ),
            )
        return RetrievalResponse(
            index_build_id=self._index_build_id,
            engine_model=engine_model,
            hits=hits[:limit],
            outcome="candidates" if hits else "no_candidates",
            search_config_id="mock-search-v1",
        )


class MockTicketGateway:
    def __init__(self) -> None:
        self.submissions: list[dict[str, Any]] = []

    async def submit(self, payload: dict[str, Any]) -> TicketResult:
        self.submissions.append(payload)
        return TicketResult(f"TKT-{len(self.submissions):04d}", "created")


class HttpMLAdapter:
    def __init__(self, base_url: str, timeout: float = 5.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout

    async def diagnose(self, vehicle_id: str, session_id: str) -> Diagnostic:
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(
                    f"{self._base_url}/diagnose",
                    json={"vehicle_id": vehicle_id, "session_id": session_id},
                )
        except httpx.TimeoutException as exc:
            raise AppError(
                504, "ML_TIMEOUT", "Сервис диагностики не ответил вовремя.", retryable=True
            ) from exc
        except httpx.RequestError as exc:
            raise AppError(
                503, "ML_UNAVAILABLE", "Сервис диагностики недоступен.", retryable=True
            ) from exc
        if response.status_code == 404:
            raise AppError(404, "CHECK_NOT_FOUND", "Проверка не найдена у этой машины.")
        if response.status_code != 200:
            raise AppError(
                502, "ML_BAD_RESPONSE", "Сервис диагностики вернул неожиданный ответ."
            )
        try:
            diagnostic = Diagnostic.model_validate(response.json())
        except (ValueError, ValidationError) as exc:
            raise AppError(
                502, "ML_BAD_RESPONSE", "Сервис диагностики вернул невалидные данные."
            ) from exc
        if diagnostic.vehicle_id != vehicle_id or diagnostic.session_id != session_id:
            raise AppError(
                502, "ML_BAD_RESPONSE", "Диагностика относится к другой машине или проверке."
            )
        if diagnostic.status == "anomaly" and (
            diagnostic.anomaly_type is None or not diagnostic.anomaly_title
        ):
            raise AppError(
                502, "ML_BAD_RESPONSE", "Для отклонения не указаны его код и название."
            )
        return diagnostic


class HttpTicketGateway:
    def __init__(self, base_url: str, timeout: float = 5.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout

    async def submit(self, payload: dict[str, Any]) -> TicketResult:
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(f"{self._base_url}/tickets", json=payload)
        except httpx.TimeoutException as exc:
            raise AppError(
                504,
                "TOIR_TIMEOUT",
                "Исход отправки неизвестен. Получите snapshot перед новым подтверждением.",
                retryable=True,
            ) from exc
        except httpx.RequestError as exc:
            raise AppError(
                503,
                "TOIR_UNAVAILABLE",
                "Исход отправки неизвестен. Получите snapshot перед новым подтверждением.",
                retryable=True,
            ) from exc
        if response.status_code == 422:
            raise AppError(
                422, "TICKET_VALIDATION_FAILED", "ТОиР отклонила схему заявки."
            )
        if response.status_code in {400, 404}:
            raise AppError(
                422,
                "TOIR_REJECTED",
                "ТОиР отклонила заявку до её создания; неизвестного исхода нет.",
            )
        if response.status_code != 201:
            raise AppError(
                502, "TOIR_BAD_RESPONSE", "ТОиР вернула неожиданный ответ.", retryable=True
            )
        try:
            data = response.json()
            result = TicketResult(ticket_id=data["ticket_id"], status=data["status"])
        except (ValueError, KeyError, TypeError) as exc:
            raise AppError(
                502,
                "TOIR_BAD_RESPONSE",
                "ТОиР вернула невалидный ответ; исход отправки неизвестен.",
                retryable=True,
            ) from exc
        if result.status != "created" or not result.ticket_id:
            raise AppError(
                502,
                "TOIR_BAD_RESPONSE",
                "ТОиР не подтвердила создание заявки; исход отправки неизвестен.",
                retryable=True,
            )
        return result
