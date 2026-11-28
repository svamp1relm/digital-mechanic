import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from pydantic import ValidationError

from agent.models import AgentResult, DiagnosticInput, RetrievalResponse, SourceRef
from agent.orchestrator import (
    DeclarativeToolOrchestrator,
    EvidenceContext,
    Intent,
    Tool,
    ToolContext,
    ToolSelectionError,
)
from agent.service import AgentService, llm_call_context
from backend.adapters import (
    MLAdapter,
    RetrievalService,
    TicketGateway,
    VehicleRepository,
)
from backend.errors import AppError, invalid_state, stale_session
from backend.evidence import EvidenceValidator, InsufficientApplicability
from backend.models import (
    Diagnostic,
    DraftResponse,
    MessageResponse,
    SessionSnapshot,
    SubmitResponse,
    Vehicle,
)
from backend.policy import DiagnosticPolicy, DiagnosticSearchPolicy
from agent.models import LLM_VALIDATION_DETAILS, LLM_VALIDATION_RETRY
from backend.questions import (
    chat_retrieval_queries,
    glossary_retrieval,
    is_glossary_question,
    no_candidates_answer,
)
from backend.retrieval import merge_chat_responses, merge_diagnostic_responses
from backend.state import (
    Operation,
    SessionRecord,
    StoredDraft,
    VerifiedEvidence,
    is_angle_adjustment,
)
from backend.tickets import TicketService


@dataclass(frozen=True)
class DiagnosticOutcome:
    diagnostic: Diagnostic
    state: str
    explanation: str
    sources: tuple[SourceRef, ...]
    reasons: tuple[str, ...]
    retrieval: RetrievalResponse | None = None
    verified_evidence: VerifiedEvidence | None = None


class ApplicationService:
    def __init__(
        self,
        *,
        vehicles: VehicleRepository,
        ml: MLAdapter,
        retrieval: RetrievalService,
        agent: AgentService,
        tickets: TicketGateway,
        policy: DiagnosticPolicy | None = None,
        search_policy: DiagnosticSearchPolicy | None = None,
        validator: EvidenceValidator | None = None,
        orchestrator: DeclarativeToolOrchestrator | None = None,
        ticket_service: TicketService | None = None,
    ) -> None:
        self._vehicles = vehicles
        self._ml = ml
        self._retrieval = retrieval
        self._agent = agent
        self._tickets = tickets
        self._policy = policy or DiagnosticPolicy()
        self._search_policy = search_policy or DiagnosticSearchPolicy()
        self._validator = validator or EvidenceValidator()
        self._orchestrator = orchestrator or DeclarativeToolOrchestrator()
        self._ticket_service = ticket_service or TicketService()
        self._sessions: dict[str, SessionRecord] = {}
        self._validation_traces: list[dict] = []

    def validation_traces_for(self, conversation_id: str) -> tuple[dict, ...]:
        return tuple(
            dict(trace)
            for trace in self._validation_traces
            if trace["conversation_id"] == conversation_id
        )

    def _complete_validation_trace(self, trace: dict) -> None:
        metrics_for = getattr(self._agent, "metrics_for", None)
        usage_for = getattr(self._agent, "usage_for", None)
        if callable(metrics_for):
            trace["llm_metrics"] = metrics_for(trace["conversation_id"])
        if callable(usage_for):
            trace["usage"] = usage_for(trace["conversation_id"])

    def list_vehicles(self) -> tuple[Vehicle, ...]:
        return self._vehicles.list_vehicles()

    def create_conversation(self, vehicle_id: str) -> SessionSnapshot:
        vehicle = self._vehicles.get_vehicle(vehicle_id)
        record = SessionRecord(conversation_id=str(uuid4()), vehicle=vehicle)
        self._sessions[record.conversation_id] = record
        return record.snapshot()

    def get_snapshot(self, conversation_id: str) -> SessionSnapshot:
        return self._session(conversation_id).snapshot()

    async def diagnose(
        self, conversation_id: str, session_id: str, expected_revision: int
    ) -> SessionSnapshot:
        session = self._session(conversation_id)
        self._ensure_check(session.vehicle, session_id)
        async with session.lock:
            self._raise_if_busy(session, "diagnostics")
            if session.diagnostic_session_id == session_id and session.diagnostic is not None:
                return session.snapshot()
            self._check_revision(session, expected_revision)
            operation = Operation.new("diagnostics", expected_revision, session_id)
            session.active_operation = operation

        try:
            self._select(
                ToolContext(
                    Intent.DIAGNOSE,
                    session.state,
                    EvidenceContext(
                        has_evidence=session.verified_evidence is not None,
                        has_draft=session.active_draft is not None,
                    ),
                ),
                Tool.DIAGNOSE,
            )
            outcome = await self._load_diagnostic(
                session.vehicle, session_id, conversation_id
            )
            return await self._commit_diagnostic(session, operation, outcome)
        finally:
            await self._release(session, operation)

    async def create_draft(
        self, conversation_id: str, expected_revision: int
    ) -> DraftResponse:
        session = self._session(conversation_id)
        async with session.lock:
            self._raise_if_busy(session, "draft")
            self._check_revision(session, expected_revision)
            operation = Operation.new("draft", expected_revision)
            session.active_operation = operation
            try:
                evidence = session.verified_evidence
                self._select(
                    ToolContext(
                        Intent.PREPARE_TICKET,
                        session.state,
                        EvidenceContext(
                            has_evidence=evidence is not None,
                            evidence_current=self._evidence_is_current(evidence),
                        ),
                    ),
                    Tool.PREPARE_TICKET,
                )
                if evidence is None or session.diagnostic is None:
                    raise invalid_state("Проверенные доказательства отсутствуют.")
                if is_angle_adjustment(session.inspection_result, evidence.result):
                    raise invalid_state(
                        "Метки совпали. Заявка на регулировку угла не создаётся; "
                        "продолжите диагностику по другим причинам."
                    )
                references = self._validator.validate_diagnostic(
                    evidence.result,
                    evidence.retrieval,
                    session.vehicle.engine_model,
                    saved_draft=True,
                    anomaly_type=session.diagnostic.anomaly_type,
                )
                urgency, urgency_reason = self._policy.urgency(session.diagnostic)
                revision = session.revision + 1
                draft = self._ticket_service.create_draft(
                    conversation_id=conversation_id,
                    revision=revision,
                    vehicle=session.vehicle,
                    diagnostic=session.diagnostic,
                    evidence=evidence,
                    references=references,
                    urgency=urgency,
                    urgency_reason=urgency_reason,
                    created_at=datetime.now(timezone.utc),
                )
                session.active_draft = draft
                session.revision = revision
                session.state = "DRAFT_READY"
                return DraftResponse(draft=draft.view, session=session.snapshot())
            finally:
                if session.active_operation == operation:
                    session.active_operation = None

    async def record_inspection_result(
        self,
        conversation_id: str,
        result: str,
        expected_revision: int,
    ) -> SessionSnapshot:
        session = self._session(conversation_id)
        async with session.lock:
            self._raise_if_busy(session, "inspection")
            self._check_revision(session, expected_revision)
            if result not in {"matches", "mismatch"}:
                raise AppError(400, "VALIDATION_ERROR", "Неизвестный результат осмотра.")
            diagnostic = session.diagnostic
            if (
                diagnostic is None
                or diagnostic.anomaly_type != "F08"
                or session.vehicle.engine_model != "ЯМЗ-236М2"
                or session.state not in {"EVIDENCE_READY", "EVIDENCE_MISSING"}
            ):
                raise invalid_state(
                    "Осмотр установочных меток доступен только для F08 на ЯМЗ-236М2."
                )
            if session.inspection_result == result:
                return session.snapshot()
            self._select(
                ToolContext(
                    Intent.RECORD_INSPECTION,
                    session.state,
                    EvidenceContext(
                        has_evidence=session.verified_evidence is not None,
                        has_draft=session.active_draft is not None,
                    ),
                ),
                Tool.RECORD_INSPECTION_RESULT,
            )
            if session.active_draft is not None or session.ticket_number is not None:
                raise invalid_state(
                    "Результат осмотра нельзя изменить после создания проекта."
                )
            session.inspection_result = result
            return session.snapshot()

    async def update_urgency(
        self,
        conversation_id: str,
        draft_id: str,
        urgency: str,
        expected_revision: int,
    ) -> DraftResponse:
        session = self._session(conversation_id)
        async with session.lock:
            if session.state == "SUBMITTED" or session.ticket_number is not None:
                raise AppError(
                    409, "TICKET_ALREADY_SUBMITTED", "Этот проект уже отправлен."
                )
            self._raise_if_busy(session, "urgency")
            self._check_revision(session, expected_revision)
            draft = session.active_draft
            if draft is None or draft.view.draft_id != draft_id:
                raise AppError(404, "DRAFT_NOT_FOUND", "Проект заявки не найден.")
            if session.state != "DRAFT_READY":
                raise invalid_state("Приоритет можно изменить только у актуального проекта.")
            operation = Operation.new("urgency", expected_revision)
            session.active_operation = operation
            try:
                revision = session.revision + 1
                updated = self._ticket_service.update_urgency(draft, urgency, revision)
                session.active_draft = updated
                session.revision = revision
                return DraftResponse(draft=updated.view, session=session.snapshot())
            finally:
                if session.active_operation == operation:
                    session.active_operation = None

    async def send_message(
        self, conversation_id: str, text: str, expected_revision: int
    ) -> MessageResponse:
        session = self._session(conversation_id)
        async with session.lock:
            self._check_revision(session, expected_revision)
            self._select(
                ToolContext(
                    Intent.ASK,
                    session.state,
                    EvidenceContext(
                        has_evidence=session.verified_evidence is not None,
                        has_draft=session.active_draft is not None,
                    ),
                ),
                Tool.ANSWER_QUESTION,
            )
            revision = session.revision
            vehicle = session.vehicle
            diagnostic_session_id = session.diagnostic_session_id

        glossary = is_glossary_question(text)
        if glossary:
            retrieval = glossary_retrieval(vehicle.engine_model)
        else:
            responses: list[RetrievalResponse] = []
            last_response: RetrievalResponse | None = None
            for query in chat_retrieval_queries(text, vehicle.engine_model):
                response = await self._retrieval.search(
                    query=query,
                    engine_model=vehicle.engine_model,
                    vehicle_id=vehicle.vehicle_id,
                    session_id=diagnostic_session_id,
                    after=3,
                )
                response = self._validate_retrieval_response(response)
                self._validator.validate_retrieval(response, vehicle.engine_model)
                last_response = response
                if response.hits:
                    responses.append(response)
            if responses:
                retrieval = merge_chat_responses(tuple(responses))
            else:
                if last_response is None:
                    raise AppError(503, "RAG_UNAVAILABLE", "Поиск не выполнен.")
                retrieval = last_response
        result = await self._validated_agent_result(
            retrieval,
            vehicle.engine_model,
            lambda current: self._agent.answer(text, current),
            lambda result, current: self._validator.validate_chat(
                result, current, vehicle.engine_model, text
            ),
            conversation_id=conversation_id,
            operation="chat",
        )
        if not glossary and not retrieval.hits:
            result = result.model_copy(
                update={
                    "answer": no_candidates_answer(vehicle.engine_model),
                    "sources": (),
                }
            )

        async with session.lock:
            if session.revision != revision:
                raise stale_session()
            message_id = str(uuid4())
            session.messages.append({"role": "user", "text": text})
            session.messages.append({"role": "assistant", "text": result.answer})
            return MessageResponse(
                message_id=message_id,
                answer=result.answer,
                sources=result.sources,
                session=session.snapshot(),
            )

    async def submit(
        self, conversation_id: str, draft_id: str, revision: int, confirmed: bool
    ) -> SubmitResponse:
        session = self._session(conversation_id)
        async with session.lock:
            if session.state == "SUBMITTED" or session.ticket_number is not None:
                raise AppError(
                    409, "TICKET_ALREADY_SUBMITTED", "Этот проект уже отправлен."
                )
            self._raise_if_busy(session, "submit")
            self._check_revision(session, revision)
            draft = session.active_draft
            if draft is None or draft.view.draft_id != draft_id:
                raise AppError(404, "DRAFT_NOT_FOUND", "Проект заявки не найден.")
            if not confirmed:
                raise AppError(
                    400,
                    "CONFIRMATION_REQUIRED",
                    "Для отправки нужно явно подтвердить актуальный проект.",
                )
            if not self._evidence_is_current(draft.evidence):
                raise AppError(
                    422,
                    "EVIDENCE_INVALID",
                    "Сборка индекса изменилась; проект нужно подготовить заново.",
                )
            self._select(
                ToolContext(
                    Intent.SUBMIT_TICKET,
                    session.state,
                    EvidenceContext(
                        has_evidence=True,
                        has_draft=True,
                        evidence_current=True,
                        confirmed=confirmed,
                    ),
                ),
                Tool.SUBMIT_TICKET,
            )
            self._revalidate_draft(session, draft)
            operation = Operation.new("submit", revision)
            session.active_operation = operation

        try:
            result = await self._tickets.submit(self._ticket_service.external_payload(draft))
            async with session.lock:
                if session.active_operation != operation or session.revision != revision:
                    raise stale_session()
                if session.active_draft is not draft:
                    raise stale_session()
                submitted_at = datetime.now(timezone.utc)
                session.ticket_number = result.ticket_id
                session.submitted_at = submitted_at
                session.state = "SUBMITTED"
                draft.submit_outcome_unknown = False
                return SubmitResponse(
                    ticket_number=result.ticket_id,
                    submitted_at=submitted_at,
                    session=session.snapshot(),
                )
        except AppError as exc:
            if exc.code in {"TOIR_TIMEOUT", "TOIR_UNAVAILABLE", "TOIR_BAD_RESPONSE"}:
                async with session.lock:
                    if session.active_operation == operation and session.active_draft is draft:
                        draft.submit_outcome_unknown = True
            raise
        finally:
            await self._release(session, operation)

    async def _load_diagnostic(
        self, vehicle: Vehicle, session_id: str, conversation_id: str
    ) -> DiagnosticOutcome:
        diagnostic = await self._ml.diagnose(vehicle.vehicle_id, session_id)
        try:
            diagnostic = Diagnostic.model_validate(diagnostic)
        except (ValidationError, TypeError, ValueError) as exc:
            raise AppError(
                502, "ML_BAD_RESPONSE", "Сервис диагностики вернул невалидные данные."
            ) from exc
        if diagnostic.vehicle_id != vehicle.vehicle_id or diagnostic.session_id != session_id:
            raise AppError(
                502, "ML_BAD_RESPONSE", "Диагностика относится к другой машине или проверке."
            )
        if diagnostic.status == "anomaly" and (
            diagnostic.anomaly_type is None or not diagnostic.anomaly_title
        ):
            raise AppError(
                502, "ML_BAD_RESPONSE", "Для отклонения не указаны его код и название."
            )
        decision = self._policy.evaluate(diagnostic, vehicle)
        warning_prefix = (
            f"{decision.explanation}\n\n"
            if diagnostic.signal_quality == "warning"
            else ""
        )
        if not decision.requires_evidence:
            return DiagnosticOutcome(
                diagnostic,
                decision.state,
                decision.explanation,
                (),
                decision.reasons,
            )

        retrieval = await self._retrieve_diagnostic(vehicle, diagnostic)
        if not retrieval.hits:
            return DiagnosticOutcome(
                diagnostic,
                "EVIDENCE_MISSING",
                warning_prefix
                + "Применимая инструкция не найдена в доступном индексе. Рекомендована дефектовка.",
                (),
                decision.reasons + ("fixed_search_attempts_exhausted", "ticket_forbidden"),
                retrieval,
            )

        diagnostic_input = DiagnosticInput(
            anomaly_type=diagnostic.anomaly_type,
            anomaly_title=diagnostic.anomaly_title,
            description=diagnostic.description,
        )
        references: tuple[SourceRef, ...] = ()
        applicability_refusal: str | None = None

        def validate_result(result: AgentResult, current: RetrievalResponse) -> None:
            nonlocal references
            references = self._validator.validate_diagnostic(
                result,
                current,
                vehicle.engine_model,
                anomaly_type=diagnostic.anomaly_type,
            )

        def note_applicability_refusal(reason: str) -> None:
            nonlocal applicability_refusal
            applicability_refusal = reason

        result = await self._validated_agent_result(
            retrieval,
            vehicle.engine_model,
            lambda current: self._agent.diagnose(diagnostic_input, current),
            validate_result,
            conversation_id=conversation_id,
            operation="diagnostics",
            on_insufficient=note_applicability_refusal,
        )
        if result.outcome != "answer" or result.verdict != "applicable":
            refusal_reasons = (
                (f"applicability_refusal:{applicability_refusal}",)
                if applicability_refusal
                else ()
            )
            return DiagnosticOutcome(
                diagnostic,
                "EVIDENCE_MISSING",
                warning_prefix
                + (result.answer or "Применимая инструкция не подтверждена."),
                result.sources,
                decision.reasons
                + refusal_reasons
                + (f"verdict_{result.verdict}", "ticket_forbidden"),
                retrieval,
            )
        verified = VerifiedEvidence(
            diagnostic=diagnostic,
            result=result,
            retrieval=retrieval,
            engine_model=vehicle.engine_model,
        )
        explanation = warning_prefix + result.answer
        return DiagnosticOutcome(
            diagnostic,
            "EVIDENCE_READY",
            explanation,
            references,
            decision.reasons + ("applicable_procedure_validated",),
            retrieval,
            verified,
        )

    async def _retrieve_diagnostic(
        self, vehicle: Vehicle, diagnostic: Diagnostic
    ) -> RetrievalResponse:
        queries = self._search_policy.queries(diagnostic, vehicle.engine_model)
        responses: list[RetrievalResponse] = []
        last_response: RetrievalResponse | None = None
        for query in queries:
            response = await self._retrieval.search(
                query=query,
                engine_model=vehicle.engine_model,
                vehicle_id=vehicle.vehicle_id,
                session_id=diagnostic.session_id,
                after=1,
            )
            response = self._validate_retrieval_response(response)
            self._validator.validate_retrieval(response, vehicle.engine_model)
            last_response = response
            if response.hits:
                responses.append(response)
        if responses:
            return merge_diagnostic_responses(tuple(responses))
        if last_response is None:
            raise AppError(503, "RAG_UNAVAILABLE", "Поиск не выполнен.", retryable=True)
        return last_response

    async def _commit_diagnostic(
        self,
        session: SessionRecord,
        operation: Operation,
        outcome: DiagnosticOutcome,
    ) -> SessionSnapshot:
        async with session.lock:
            if (
                session.active_operation != operation
                or session.revision != operation.expected_revision
            ):
                raise stale_session()
            session.diagnostic_session_id = outcome.diagnostic.session_id
            session.diagnostic = outcome.diagnostic
            session.state = outcome.state
            session.explanation = outcome.explanation
            session.sources = outcome.sources
            session.decision_reasons = outcome.reasons
            session.warnings = outcome.retrieval.warnings if outcome.retrieval else ()
            session.verified_evidence = outcome.verified_evidence
            session.active_draft = None
            session.inspection_result = None
            session.index_build_id = (
                outcome.retrieval.index_build_id if outcome.retrieval else None
            )
            session.ticket_number = None
            session.submitted_at = None
            session.revision += 1
            return session.snapshot()

    def _revalidate_draft(self, session: SessionRecord, draft: StoredDraft) -> None:
        diagnostic = session.diagnostic
        evidence = draft.evidence
        if (
            diagnostic is None
            or diagnostic.session_id != draft.view.session_id
            or diagnostic != evidence.diagnostic
            or session.verified_evidence is not evidence
            or session.index_build_id != draft.index_build_id
            or not self._policy.evaluate(diagnostic, session.vehicle).requires_evidence
        ):
            raise AppError(
                422,
                "EVIDENCE_INVALID",
                "Диагностика или доказательства проекта больше не актуальны.",
            )
        references = self._validator.validate_diagnostic(
            evidence.result,
            evidence.retrieval,
            session.vehicle.engine_model,
            saved_draft=True,
            anomaly_type=diagnostic.anomaly_type,
        )
        if references != draft.view.references:
            raise AppError(
                422, "EVIDENCE_INVALID", "Содержание или источники проекта изменились."
            )

    async def _validated_agent_result(
        self,
        retrieval: RetrievalResponse,
        engine_model: str,
        call: Callable[[RetrievalResponse], Awaitable[AgentResult]],
        validate: Callable[[AgentResult, RetrievalResponse], object],
        *,
        conversation_id: str,
        operation: str,
        on_insufficient: Callable[[str], None] | None = None,
    ) -> AgentResult:
        current = retrieval
        trace = {
            "conversation_id": conversation_id,
            "operation": operation,
            "retrieval": {
                "index_build_id": retrieval.index_build_id,
                "search_config_id": retrieval.search_config_id,
                "hits": tuple(
                    {
                        "document": hit.document,
                        "page": hit.page,
                        "chunk_id": hit.chunk_id,
                    }
                    for hit in retrieval.hits
                ),
            },
            "attempts": [],
        }
        self._validation_traces.append(trace)
        for attempt in range(2):
            retry_warnings = [*retrieval.warnings, LLM_VALIDATION_RETRY]
            attempt_trace = {"attempt": attempt}
            trace["attempts"].append(attempt_trace)
            try:
                with llm_call_context(conversation_id, operation):
                    raw_result = self._validate_agent_result(await call(current))
                attempt_trace["raw_result"] = raw_result.model_dump(mode="json")
                result = self._validator.sanitize_diagnostic(
                    raw_result, current, engine_model
                )
                attempt_trace["sanitized_result"] = result.model_dump(mode="json")
                validate(result, current)
                attempt_trace["outcome"] = "success"
                trace["outcome"] = "success"
                self._complete_validation_trace(trace)
                return result
            except AppError as exc:
                attempt_trace["outcome"] = "error"
                attempt_trace["error"] = {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                }
                if exc.code != "LLM_BAD_RESPONSE" or attempt == 1:
                    trace["outcome"] = "error"
                    self._complete_validation_trace(trace)
                    raise
                retry_warnings.append(
                    f"{LLM_VALIDATION_DETAILS}:"
                    + json.dumps(exc.details, ensure_ascii=False, sort_keys=True)
                )
            except InsufficientApplicability as exc:
                attempt_trace["outcome"] = "insufficient_applicability"
                attempt_trace["error"] = {
                    "code": "InsufficientApplicability",
                    "reason": str(exc),
                }
                if on_insufficient is not None:
                    on_insufficient(str(exc))
                result = result.model_copy(
                    update={
                        "outcome": "insufficient_evidence",
                        "verdict": "uncertain",
                        "applicability": result.applicability.model_copy(
                            update={"direct_procedure": False}
                        ),
                        "conclusion": None,
                        "procedure": None,
                        "works": (),
                        "parts": (),
                        "evidence": (),
                        "sources": result.sources
                        or tuple(
                            dict.fromkeys(
                                source
                                for item in result.evidence
                                for source in item.sources
                            )
                        ),
                    }
                )
                trace["outcome"] = "insufficient_applicability"
                trace["refusal_reason"] = str(exc)
                self._complete_validation_trace(trace)
                return result
            current = retrieval.model_copy(update={"warnings": tuple(retry_warnings)})
        trace["outcome"] = "exhausted"
        self._complete_validation_trace(trace)
        raise AssertionError("bounded agent retry exhausted without a result")

    @staticmethod
    def _validate_agent_result(result: AgentResult) -> AgentResult:
        try:
            return AgentResult.model_validate(result)
        except (ValidationError, TypeError, ValueError) as exc:
            raise AppError(
                502, "LLM_BAD_RESPONSE", "Агент вернул невалидную структуру ответа."
            ) from exc

    @staticmethod
    def _validate_retrieval_response(response: RetrievalResponse) -> RetrievalResponse:
        try:
            return RetrievalResponse.model_validate(response)
        except (ValidationError, TypeError, ValueError) as exc:
            raise AppError(
                503,
                "RAG_UNAVAILABLE",
                "Поиск вернул невалидную структуру ответа.",
                retryable=True,
            ) from exc

    def _evidence_is_current(self, evidence: VerifiedEvidence | None) -> bool:
        return evidence is not None and evidence.index_build_id == self._retrieval.index_build_id

    def _ensure_check(self, vehicle: Vehicle, session_id: str) -> None:
        if all(check.session_id != session_id for check in vehicle.checks):
            raise AppError(404, "CHECK_NOT_FOUND", "Проверка не найдена у этой машины.")

    def _session(self, conversation_id: str) -> SessionRecord:
        try:
            return self._sessions[conversation_id]
        except KeyError as exc:
            raise AppError(404, "SESSION_NOT_FOUND", "Сессия не найдена.") from exc

    def _select(self, context: ToolContext, expected: Tool) -> None:
        try:
            selected = self._orchestrator.select(context)
        except ToolSelectionError as exc:
            raise invalid_state() from exc
        if selected != expected:
            raise invalid_state("Оркестратор выбрал недопустимый инструмент.")

    @staticmethod
    def _check_revision(session: SessionRecord, expected_revision: int) -> None:
        if session.revision != expected_revision:
            raise stale_session()

    @staticmethod
    def _raise_if_busy(session: SessionRecord, requested_kind: str) -> None:
        operation = session.active_operation
        if operation is None:
            return
        if requested_kind == "submit" and operation.kind == "submit":
            raise AppError(
                409,
                "SUBMIT_IN_PROGRESS",
                "Отправка уже выполняется; повторный вызов ТОиР запрещён.",
            )
        raise AppError(
            409,
            "OPERATION_IN_PROGRESS",
            "Другая изменяющая операция уже выполняется.",
            retryable=True,
        )

    @staticmethod
    async def _release(session: SessionRecord, operation: Operation) -> None:
        async with session.lock:
            if session.active_operation == operation:
                session.active_operation = None
