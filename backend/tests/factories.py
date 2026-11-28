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


CHECKED_AT = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)


def make_vehicle() -> Vehicle:
    return Vehicle(
        vehicle_id="V-1",
        label="Тестовая машина",
        model="Модель",
        engine_model="ЯМЗ-236М2",
        checks=tuple(
            CheckRef(session_id=session_id, checked_at=CHECKED_AT)
            for session_id in ("S-ANOMALY", "S-NORMAL", "S-BAD", "S-LOW")
        ),
    )


def make_diagnostic(session_id: str = "S-ANOMALY", **changes) -> Diagnostic:
    values = {
        "vehicle_id": "V-1",
        "session_id": session_id,
        "status": "anomaly",
        "anomaly_type": "F08",
        "anomaly_title": "Дизельная топливоподача",
        "anomaly_score": 0.76,
        "confidence": 0.73,
        "signal_quality": "good",
        "description": "Резкий стук и дымный выхлоп",
        "model_version": "mock-v1",
    }
    values.update(changes)
    return Diagnostic(**values)


def make_hit(**changes) -> RetrievalHit:
    values = {
        "chunk_id": "chunk-1",
        "text": "Проверьте топливную аппаратуру и выполните ремонт по руководству.",
        "document": "236.01.01 РК",
        "page": 10,
        "engine_models": ("ЯМЗ-236М2",),
        "score": 0.9,
        "extraction_method": "text",
    }
    values.update(changes)
    return RetrievalHit(**values)


def make_retrieval(
    hits: tuple[RetrievalHit, ...] | None = None, **changes
) -> RetrievalResponse:
    hits = (make_hit(),) if hits is None else hits
    values = {
        "index_build_id": "mock-index-v1",
        "engine_model": "ЯМЗ-236М2",
        "hits": hits,
        "outcome": "candidates" if hits else "no_candidates",
        "search_config_id": "mock-search-v1",
    }
    values.update(changes)
    return RetrievalResponse(**values)


def make_applicable_result(hit: RetrievalHit | None = None) -> AgentResult:
    hit = hit or make_hit()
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
        answer="Отклонение подтверждено, процедура найдена.",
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
        evidence=(
            EvidenceItem(kind="conclusion", subject=conclusion, sources=(source,)),
            EvidenceItem(kind="procedure", subject=procedure, sources=(source,)),
            EvidenceItem(kind="work", subject=work, sources=(source,)),
        ),
        sources=(source,),
    )
