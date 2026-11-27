from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

GLOSSARY_INDEX_BUILD_ID = "general-knowledge-v1"
GLOSSARY_SEARCH_CONFIG_ID = "glossary-no-rag-v1"
LLM_VALIDATION_RETRY = "LLM_VALIDATION_RETRY"
LLM_VALIDATION_DETAILS = "LLM_VALIDATION_DETAILS"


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
    context_for: str | None = None


class RetrievalResponse(AgentModel):
    index_build_id: str = Field(min_length=1)
    engine_model: str = Field(min_length=1)
    hits: tuple[RetrievalHit, ...]
    outcome: Literal["candidates", "no_candidates"]
    search_config_id: str = Field(min_length=1)
    warnings: tuple[str, ...] = ()


class DiagnosticInput(AgentModel):
    anomaly_type: str = Field(pattern=r"^F(0[1-9]|1[0-4])$")
    anomaly_title: str = Field(min_length=1)
    description: str


class EvidenceItem(AgentModel):
    kind: Literal["conclusion", "procedure", "work", "part", "numeric"]
    subject: str = Field(min_length=1)
    sources: tuple[SourceRef, ...] = Field(min_length=1)


class ApplicabilityAssessment(AgentModel):
    node: str = Field(min_length=1)
    symptom: str = Field(min_length=1)
    action: str = Field(min_length=1)
    engine_model: str = Field(min_length=1)
    direct_procedure: bool
    sources: tuple[SourceRef, ...] = ()


class AgentResult(AgentModel):
    model_config = ConfigDict(
        json_schema_extra={
            "allOf": [
                {
                    "if": {
                        "properties": {"verdict": {"const": "applicable"}},
                        "required": ["verdict"],
                    },
                    "then": {"required": ["applicability"]},
                },
                {
                    "if": {
                        "properties": {
                            "verdict": {
                                "enum": [
                                    "general_only",
                                    "unrelated",
                                    "not_found",
                                    "uncertain",
                                ]
                            }
                        },
                        "required": ["verdict"],
                    },
                    "then": {
                        "properties": {
                            "conclusion": {"type": "null"},
                            "procedure": {"type": "null"},
                            "works": {"type": "array", "maxItems": 0},
                            "parts": {"type": "array", "maxItems": 0},
                            "evidence": {"type": "array", "maxItems": 0},
                        }
                    },
                },
            ]
        }
    )

    outcome: Literal["answer", "insufficient_evidence"]
    verdict: Literal["applicable", "general_only", "unrelated", "not_found", "uncertain"]
    answer: str = Field(min_length=1)
    applicability: ApplicabilityAssessment | None = None
    conclusion: str | None = None
    procedure: str | None = None
    works: tuple[str, ...] = ()
    parts: tuple[str, ...] = ()
    evidence: tuple[EvidenceItem, ...] = ()
    sources: tuple[SourceRef, ...] = ()

    @field_validator("answer")
    @classmethod
    def answer_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("answer must not be blank")
        return value

    @model_validator(mode="after")
    def ticket_content_requires_applicable_answer(self) -> AgentResult:
        has_ticket_content = any(
            (
                self.conclusion is not None,
                self.procedure is not None,
                self.works,
                self.parts,
                self.evidence,
            )
        )
        if self.outcome == "insufficient_evidence" and self.verdict == "applicable":
            raise ValueError("insufficient_evidence cannot be applicable")
        if self.verdict == "applicable" and self.applicability is None:
            raise ValueError("applicable answer requires applicability assessment")
        if (
            self.outcome == "insufficient_evidence" or self.verdict != "applicable"
        ) and has_ticket_content:
            raise ValueError("ticket content requires an applicable answer")
        return self
