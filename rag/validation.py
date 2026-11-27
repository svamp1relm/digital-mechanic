from __future__ import annotations

from dataclasses import dataclass

from .models import RetrievalResponse, SourceRef, normalize_quote
from .service import IndexedRAGService, MockRAGService


@dataclass(frozen=True, slots=True)
class SourceIssue:
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class SourceValidationResult:
    metadata_valid: bool
    quote_valid: bool
    issues: tuple[SourceIssue, ...]

    @property
    def valid(self) -> bool:
        return self.metadata_valid and self.quote_valid and not self.issues

    @property
    def issue_codes(self) -> frozenset[str]:
        return frozenset(issue.code for issue in self.issues)


class SourceValidator:
    def __init__(self, service: MockRAGService | IndexedRAGService) -> None:
        self._service = service

    def validate(
        self,
        source: SourceRef,
        response: RetrievalResponse,
        *,
        engine_model: str,
        require_quote: bool,
    ) -> SourceValidationResult:
        issues: list[SourceIssue] = []
        metadata_valid = True
        quote_valid = True

        if response.index_build_id != self._service.index_build_id:
            metadata_valid = False
            issues.append(
                SourceIssue(
                    "INDEX_BUILD_MISMATCH", "Response belongs to another index build"
                )
            )
        if response.engine_model != engine_model:
            metadata_valid = False
            issues.append(
                SourceIssue(
                    "REQUEST_ENGINE_MISMATCH",
                    "Response engine filter differs from the vehicle engine",
                )
            )

        chunk = self._service.get_chunk(source.chunk_id)
        if chunk is None:
            issues.append(
                SourceIssue(
                    "UNKNOWN_CHUNK", "chunk_id is absent from the active index build"
                )
            )
            return SourceValidationResult(False, False, tuple(issues))

        if engine_model not in chunk.engine_models:
            metadata_valid = False
            issues.append(
                SourceIssue(
                    "ENGINE_MISMATCH",
                    "The chunk does not belong to the requested engine",
                )
            )
        if source.document != chunk.document:
            metadata_valid = False
            issues.append(
                SourceIssue("DOCUMENT_MISMATCH", "document differs from chunk metadata")
            )
        if source.page != chunk.page:
            metadata_valid = False
            issues.append(
                SourceIssue("PAGE_MISMATCH", "page differs from chunk metadata")
            )

        page_count = self._service.document_page_counts.get(chunk.doc_id)
        if page_count is None or not 1 <= source.page <= page_count:
            metadata_valid = False
            issues.append(
                SourceIssue("PAGE_OUT_OF_RANGE", "page is outside the source document")
            )

        returned_hit = next(
            (hit for hit in response.hits if hit.chunk_id == source.chunk_id),
            None,
        )
        if returned_hit is None:
            issues.append(
                SourceIssue(
                    "CHUNK_NOT_RETURNED",
                    "The chunk is absent from this retrieval response",
                )
            )
        elif (
            returned_hit.document != chunk.document
            or returned_hit.page != chunk.page
            or returned_hit.text != chunk.text
            or returned_hit.engine_models != chunk.engine_models
        ):
            metadata_valid = False
            issues.append(
                SourceIssue(
                    "HIT_METADATA_MISMATCH", "Returned hit differs from chunk metadata"
                )
            )

        if source.quote is None:
            if require_quote:
                quote_valid = False
                issues.append(
                    SourceIssue(
                        "QUOTE_REQUIRED", "EvidenceItem requires an exact quote"
                    )
                )
        else:
            normalized_quote = normalize_quote(source.quote)
            if not normalized_quote or normalized_quote not in normalize_quote(
                chunk.text
            ):
                quote_valid = False
                issues.append(
                    SourceIssue(
                        "QUOTE_MISMATCH", "quote is not a substring of this chunk"
                    )
                )

        return SourceValidationResult(metadata_valid, quote_valid, tuple(issues))

    def validate_chat_reference(
        self,
        source: SourceRef,
        response: RetrievalResponse,
        *,
        engine_model: str,
    ) -> SourceValidationResult:
        return self.validate(
            source, response, engine_model=engine_model, require_quote=False
        )

    def validate_evidence_reference(
        self,
        source: SourceRef,
        response: RetrievalResponse,
        *,
        engine_model: str,
    ) -> SourceValidationResult:
        return self.validate(
            source, response, engine_model=engine_model, require_quote=True
        )
