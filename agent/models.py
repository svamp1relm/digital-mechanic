from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AgentModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SourceRef(AgentModel):
    document: str = Field(min_length=1)
    page: int = Field(ge=1)
    chunk_id: str = Field(min_length=1)
    quote: str | None = None


class RetrievalHit(AgentModel):
    chunk_id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    document: str = Field(min_length=1)
    page: int = Field(ge=1)
    engine_models: tuple[str, ...] = Field(min_length=1)
    score: float
    extraction_method: Literal["text", "ocr", "mixed"]


class RetrievalResponse(AgentModel):
    index_build_id: str = Field(min_length=1)
    engine_model: str = Field(min_length=1)
    hits: tuple[RetrievalHit, ...]
    outcome: Literal["candidates", "no_candidates"]
    search_config_id: str = Field(min_length=1)


class DiagnosticInput(AgentModel):
    anomaly_type: str = Field(pattern=r"^F(0[1-9]|1[0-4])$")
    anomaly_title: str = Field(min_length=1)
    description: str


class EvidenceItem(AgentModel):
    kind: Literal["conclusion", "procedure", "work", "part", "numeric"]
    subject: str = Field(min_length=1)
    sources: tuple[SourceRef, ...] = Field(min_length=1)


class AgentResult(AgentModel):
    outcome: Literal["answer", "insufficient_evidence"]
    verdict: Literal["applicable", "general_only", "unrelated", "not_found", "uncertain"]
    answer: str
    conclusion: str | None = None
    procedure: str | None = None
    works: tuple[str, ...] = ()
    parts: tuple[str, ...] = ()
    evidence: tuple[EvidenceItem, ...] = ()
    sources: tuple[SourceRef, ...] = ()
