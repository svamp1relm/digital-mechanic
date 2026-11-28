from datetime import datetime, timezone

from agent.models import (
    AgentResult,
    ApplicabilityAssessment,
    EvidenceItem,
    RetrievalHit,
    RetrievalResponse,
    SourceRef,
)
from backend.models import CheckRef, Diagnostic, Vehicle

VEHICLE_ID = "V-1"
ENGINE_MODEL = "ЯМЗ-236М2"
ANOMALY_CHECK = "S-ANOMALY"
NORMAL_CHECK = "S-NORMAL"
BAD_CHECK = "S-BAD"
LOW_CONFIDENCE_CHECK = "S-LOW"
MISSING_EVIDENCE_CHECK = "S-MISSING"
ANOMALY_TITLE = "Дизельная топливоподача"
CHECKED_AT = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)


def make_vehicle() -> Vehicle:
    return Vehicle(
        vehicle_id=VEHICLE_ID,
        label="Тестовая машина",
        model="Модель",
        engine_model=ENGINE_MODEL,
        checks=tuple(
            CheckRef(session_id=session_id, checked_at=CHECKED_AT)
            for session_id in (
                ANOMALY_CHECK,
                NORMAL_CHECK,
                BAD_CHECK,
                LOW_CONFIDENCE_CHECK,
                MISSING_EVIDENCE_CHECK,
            )
        ),
    )


def make_diagnostic(session_id: str = ANOMALY_CHECK, **changes) -> Diagnostic:
    values = {
        "vehicle_id": VEHICLE_ID,
        "session_id": session_id,
        "status": "anomaly",
        "anomaly_type": "F08",
        "anomaly_title": ANOMALY_TITLE,
        "anomaly_score": 0.76,
        "confidence": 0.73,
        "signal_quality": "good",
        "description": "Резкий стук и дымный выхлоп",
        "model_version": "mock-v1",
    }
    values.update(changes)
    return Diagnostic(**values)


def default_diagnostics() -> tuple[Diagnostic, ...]:
    return (
        make_diagnostic(),
        make_diagnostic(
            NORMAL_CHECK,
            status="normal",
            anomaly_type=None,
            anomaly_title=None,
            anomaly_score=0.05,
            description="Признаков неисправности нет",
        ),
        make_diagnostic(BAD_CHECK, signal_quality="bad"),
        make_diagnostic(
            LOW_CONFIDENCE_CHECK,
            confidence=0.49,
            signal_quality="warning",
        ),
        make_diagnostic(MISSING_EVIDENCE_CHECK),
    )


def make_hit(**changes) -> RetrievalHit:
    values = {
        "chunk_id": "chunk-1",
        "text": "Проверьте топливную аппаратуру и выполните ремонт по руководству.",
        "document": "236.01.01 РК",
        "page": 10,
        "engine_models": (ENGINE_MODEL,),
        "score": 0.9,
        "extraction_method": "text",
    }
    values.update(changes)
    return RetrievalHit(**values)


def make_retrieval(
    hits: tuple[RetrievalHit, ...] | None = None,
    **changes,
) -> RetrievalResponse:
    hits = (make_hit(),) if hits is None else hits
    values = {
        "index_build_id": "mock-index-v1",
        "engine_model": ENGINE_MODEL,
        "hits": hits,
        "outcome": "candidates" if hits else "no_candidates",
        "search_config_id": "mock-search-v1",
    }
    values.update(changes)
    return RetrievalResponse(**values)


def make_applicable_result(hit: RetrievalHit) -> AgentResult:
    source = SourceRef(
        document=hit.document,
        page=hit.page,
        chunk_id=hit.chunk_id,
        quote=hit.text,
    )
    conclusion = "Возможное отклонение узла; требуется проверка по руководству."
    procedure = "Проверить узел по руководству."
    work = "Выполнить проверку по руководству."
    return AgentResult(
        outcome="answer",
        verdict="applicable",
        answer="Отклонение подтверждено, применимая процедура найдена.",
        applicability=ApplicabilityAssessment(
            node=hit.text,
            symptom="Отклонение по данным проверки",
            action=procedure,
            engine_model=hit.engine_models[0],
            direct_procedure=True,
            sources=(source,),
        ),
        conclusion=conclusion,
        procedure=procedure,
        works=(work,),
        parts=(),
        evidence=(
            EvidenceItem(kind="conclusion", subject=conclusion, sources=(source,)),
            EvidenceItem(kind="procedure", subject=procedure, sources=(source,)),
            EvidenceItem(kind="work", subject=work, sources=(source,)),
        ),
        sources=(source,),
    )
