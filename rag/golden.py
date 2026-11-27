from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import RetrievalRequest, SourceRef, normalize_quote
from .service import IndexedRAGService
from .validation import SourceValidator

DEFAULT_GOLDEN_SET = Path(__file__).resolve().parent / "golden_set.json"


def load_golden_set(path: str | Path = DEFAULT_GOLDEN_SET) -> dict[str, Any]:
    golden_set = json.loads(Path(path).read_text(encoding="utf-8"))
    case_ids = [case["case_id"] for case in golden_set["cases"]]
    if len(case_ids) != len(set(case_ids)):
        raise ValueError("golden case_id values must be unique")
    return golden_set


def evaluate_golden_set(
    service: IndexedRAGService,
    golden_set: dict[str, Any],
) -> dict[str, Any]:
    validator = SourceValidator(service)
    documents = {
        document["doc_id"]: document["document"]
        for document in service.manifest.get("documents", ())
    }
    results: list[dict[str, Any]] = []
    for case in golden_set["cases"]:
        request = RetrievalRequest(
            query=case["query"],
            engine_model=case["engine_model"],
            vehicle_id=f"golden-{case['case_id']}",
            limit=case["top_k"],
        )
        if case["case_type"] == "multi_page":
            response = service.retrieve_with_neighbors(request, before=2, after=2)
        else:
            response = service.retrieve(request)
        expected_pages = [
            (expected["doc_id"], page)
            for expected in case["expected"]
            for page in expected["pages"]
        ]
        matched_pages = [
            [doc_id, page]
            for doc_id, page in expected_pages
            if any(
                hit.document == documents.get(doc_id) and hit.page == page
                for hit in response.hits
            )
        ]
        page_recall = (
            len(matched_pages) / len(expected_pages) if expected_pages else None
        )
        evidence_results: list[dict[str, Any]] = []
        for evidence in case["evidence"]:
            document = documents.get(evidence["doc_id"])
            matching_hit = next(
                (
                    hit
                    for hit in response.hits
                    if hit.document == document
                    and hit.page == evidence["page"]
                    and normalize_quote(evidence["quote"]) in normalize_quote(hit.text)
                ),
                None,
            )
            if matching_hit is None:
                evidence_results.append(
                    {
                        "doc_id": evidence["doc_id"],
                        "page": evidence["page"],
                        "valid": False,
                        "issues": ["QUOTE_NOT_IN_RETURNED_PAGE_CHUNK"],
                    }
                )
                continue
            source = SourceRef(
                document=matching_hit.document,
                page=matching_hit.page,
                chunk_id=matching_hit.chunk_id,
                quote=evidence["quote"],
            )
            validation = validator.validate_evidence_reference(
                source,
                response,
                engine_model=case["engine_model"],
            )
            evidence_results.append(
                {
                    "doc_id": evidence["doc_id"],
                    "page": evidence["page"],
                    "chunk_id": matching_hit.chunk_id,
                    "quote": evidence["quote"],
                    "valid": validation.valid,
                    "issues": sorted(validation.issue_codes),
                }
            )
        expected_outcome = case.get("expected_outcome", "candidates")
        outcome_correct = response.outcome == expected_outcome
        references_valid = all(item["valid"] for item in evidence_results)
        retrieval_pass = outcome_correct
        if expected_pages:
            retrieval_pass = retrieval_pass and page_recall == 1.0
        if case["evidence"]:
            retrieval_pass = retrieval_pass and references_valid
        results.append(
            {
                "case_id": case["case_id"],
                "case_type": case["case_type"],
                "engine_model": case["engine_model"],
                "outcome": response.outcome,
                "outcome_correct": outcome_correct,
                "page_recall": page_recall,
                "matched_pages": matched_pages,
                "expected_pages": [list(item) for item in expected_pages],
                "references_valid": references_valid,
                "fact_support": references_valid if case["evidence"] else None,
                "declared_manual_semantic_support": case.get("manual_semantic_support"),
                "retrieval_pass": retrieval_pass,
                "evidence": evidence_results,
                "warnings": list(response.warnings),
                "hits": [
                    {
                        "chunk_id": hit.chunk_id,
                        "document": hit.document,
                        "page": hit.page,
                        "score": hit.score,
                        "extraction_method": hit.extraction_method,
                        "context_for": hit.context_for,
                    }
                    for hit in response.hits
                ],
            }
        )
    positive = [result for result in results if result["page_recall"] is not None]
    refusal = [result for result in results if result["case_type"] == "no_answer"]
    evidence = [item for result in results for item in result["evidence"]]
    semantic_values = [
        result["declared_manual_semantic_support"]
        for result in results
        if result["declared_manual_semantic_support"] is not None
    ]
    return {
        "golden_set_id": golden_set["golden_set_id"],
        "index_build_id": service.index_build_id,
        "evaluated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "case_count": len(results),
        "passed_cases": sum(result["retrieval_pass"] for result in results),
        "page_recall": (
            sum(result["page_recall"] for result in positive) / len(positive)
            if positive
            else None
        ),
        "fact_support_rate": (
            sum(item["valid"] for item in evidence) / len(evidence)
            if evidence
            else None
        ),
        "reference_validity_rate": (
            sum(item["valid"] for item in evidence) / len(evidence)
            if evidence
            else None
        ),
        "refusal_accuracy": (
            sum(result["outcome_correct"] for result in refusal) / len(refusal)
            if refusal
            else None
        ),
        "declared_manual_review_coverage": (
            len(semantic_values) / len(results) if results else None
        ),
        "declared_manual_review_note": (
            "Покрытие отражает лишь заранее заполненные ручные отметки, а не оценку "
            "фактического ответа Agent. Смысловая поддержка и применимость требуют "
            "отдельной проверки; fact_support измеряет только точные факты/цитаты "
            "в возвращённых чанках."
        ),
        "cases": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate the RAG golden set")
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--golden-set", type=Path, default=DEFAULT_GOLDEN_SET)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = args.output or args.index / "golden_report.json"
    service = IndexedRAGService.from_directory(args.index)
    report = evaluate_golden_set(service, load_golden_set(args.golden_set))
    output.write_text(
        json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {key: value for key, value in report.items() if key != "cases"},
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
