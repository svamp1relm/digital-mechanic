from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from typing import Any

DEFAULT_LIMIT = 5
MAX_LIMIT = 20
SEARCH_CONFIG_ID = "mock-token-overlap-v1"
SCORE_DIRECTION = "higher_is_better"
SCORE_RANGE = (0.0, 1.0)


def _non_empty(value: str, field_name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")


def make_chunk_id(
    *,
    doc_id: str,
    source_sha256: str,
    page: int,
    chunk_index: int,
    text: str,
) -> str:
    canonical = json.dumps(
        {
            "doc_id": doc_id,
            "source_sha256": source_sha256,
            "page": page,
            "chunk_index": chunk_index,
            "text": text,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def normalize_quote(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("quote must be a string")
    return " ".join(value.replace("\u00a0", " ").split())


@dataclass(frozen=True, slots=True)
class SourceRef:
    document: str
    page: int
    chunk_id: str
    quote: str | None = None

    def __post_init__(self) -> None:
        _non_empty(self.document, "document")
        _non_empty(self.chunk_id, "chunk_id")
        if (
            isinstance(self.page, bool)
            or not isinstance(self.page, int)
            or self.page < 1
        ):
            raise ValueError("page must be an integer greater than zero")
        if self.quote is not None and not isinstance(self.quote, str):
            raise TypeError("quote must be a string or None")

    def to_dict(self) -> dict[str, Any]:
        return {
            "document": self.document,
            "page": self.page,
            "chunk_id": self.chunk_id,
            "quote": self.quote,
        }


@dataclass(frozen=True, slots=True)
class RetrievalHit:
    chunk_id: str
    text: str
    document: str
    page: int
    engine_models: tuple[str, ...]
    score: float
    extraction_method: str
    context_for: str | None = None

    def __post_init__(self) -> None:
        _non_empty(self.chunk_id, "chunk_id")
        _non_empty(self.document, "document")
        if not isinstance(self.text, str):
            raise TypeError("text must be a string")
        object.__setattr__(self, "engine_models", tuple(self.engine_models))
        if not self.engine_models or any(
            not model.strip() for model in self.engine_models
        ):
            raise ValueError("engine_models must not be empty")
        if (
            isinstance(self.page, bool)
            or not isinstance(self.page, int)
            or self.page < 1
        ):
            raise ValueError("page must be an integer greater than zero")
        if not isinstance(self.score, (int, float)) or not math.isfinite(self.score):
            raise ValueError("score must be finite")
        object.__setattr__(self, "score", float(self.score))
        if self.extraction_method not in {"text", "ocr", "mixed"}:
            raise ValueError("unsupported extraction_method")
        if self.context_for is not None:
            _non_empty(self.context_for, "context_for")

    def to_dict(self) -> dict[str, Any]:
        result = {
            "chunk_id": self.chunk_id,
            "text": self.text,
            "document": self.document,
            "page": self.page,
            "engine_models": list(self.engine_models),
            "score": self.score,
            "extraction_method": self.extraction_method,
        }
        if self.context_for is not None:
            result["context_for"] = self.context_for
        return result


@dataclass(frozen=True, slots=True)
class RetrievalRequest:
    query: str
    engine_model: str
    vehicle_id: str
    session_id: str | None = None
    limit: int = DEFAULT_LIMIT

    def __post_init__(self) -> None:
        _non_empty(self.query, "query")
        _non_empty(self.engine_model, "engine_model")
        _non_empty(self.vehicle_id, "vehicle_id")
        if self.session_id is not None:
            _non_empty(self.session_id, "session_id")
        if (
            isinstance(self.limit, bool)
            or not isinstance(self.limit, int)
            or not 1 <= self.limit <= MAX_LIMIT
        ):
            raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")


@dataclass(frozen=True, slots=True)
class RetrievalResponse:
    index_build_id: str
    engine_model: str
    hits: tuple[RetrievalHit, ...]
    outcome: str
    search_config_id: str
    limit: int
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _non_empty(self.index_build_id, "index_build_id")
        _non_empty(self.engine_model, "engine_model")
        _non_empty(self.search_config_id, "search_config_id")
        object.__setattr__(self, "hits", tuple(self.hits))
        object.__setattr__(self, "warnings", tuple(self.warnings))
        if any(
            not isinstance(warning, str) or not warning.strip()
            for warning in self.warnings
        ):
            raise ValueError("warnings must contain non-empty strings")
        expected_outcome = "candidates" if self.hits else "no_candidates"
        if self.outcome != expected_outcome:
            raise ValueError(f"outcome must be {expected_outcome}")
        if self.limit != DEFAULT_LIMIT and not 1 <= self.limit <= MAX_LIMIT:
            raise ValueError("invalid limit")

    def to_dict(self) -> dict[str, Any]:
        result = {
            "index_build_id": self.index_build_id,
            "engine_model": self.engine_model,
            "hits": [hit.to_dict() for hit in self.hits],
            "outcome": self.outcome,
            "search_config_id": self.search_config_id,
            "limit": self.limit,
        }
        if self.warnings:
            result["warnings"] = list(self.warnings)
        return result


@dataclass(frozen=True, slots=True)
class Chunk:
    chunk_id: str
    text: str
    doc_id: str
    document: str
    doc_title: str
    page: int
    engine_models: tuple[str, ...]
    extraction_method: str
    chunk_index: int
    section_path: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _non_empty(self.chunk_id, "chunk_id")
        _non_empty(self.doc_id, "doc_id")
        _non_empty(self.document, "document")
        _non_empty(self.doc_title, "doc_title")
        if not isinstance(self.text, str):
            raise TypeError("text must be a string")
        object.__setattr__(self, "engine_models", tuple(self.engine_models))
        object.__setattr__(self, "section_path", tuple(self.section_path))
        if not self.engine_models or any(
            not model.strip() for model in self.engine_models
        ):
            raise ValueError("engine_models must not be empty")
        if (
            isinstance(self.page, bool)
            or not isinstance(self.page, int)
            or self.page < 1
        ):
            raise ValueError("page must be an integer greater than zero")
        if (
            isinstance(self.chunk_index, bool)
            or not isinstance(self.chunk_index, int)
            or self.chunk_index < 0
        ):
            raise ValueError("chunk_index must be a non-negative integer")
        if self.extraction_method not in {"text", "ocr", "mixed"}:
            raise ValueError("unsupported extraction_method")

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "text": self.text,
            "doc_id": self.doc_id,
            "document": self.document,
            "doc_title": self.doc_title,
            "page": self.page,
            "engine_models": list(self.engine_models),
            "extraction_method": self.extraction_method,
            "chunk_index": self.chunk_index,
            "section_path": list(self.section_path),
        }

    def to_hit(self, score: float) -> RetrievalHit:
        return RetrievalHit(
            chunk_id=self.chunk_id,
            text=self.text,
            document=self.document,
            page=self.page,
            engine_models=self.engine_models,
            score=score,
            extraction_method=self.extraction_method,
        )


@dataclass(frozen=True, slots=True)
class DiagnosticContext:
    session_id: str
    anomaly_type: str
    anomaly_title: str
    signal_quality: str
    description: str

    def __post_init__(self) -> None:
        _non_empty(self.session_id, "session_id")
        _non_empty(self.anomaly_title, "anomaly_title")
        _non_empty(self.signal_quality, "signal_quality")
        _non_empty(self.description, "description")
        if not re.fullmatch(r"F(?:0[1-9]|1[0-4])", self.anomaly_type):
            raise ValueError("anomaly_type must be F01-F14")
