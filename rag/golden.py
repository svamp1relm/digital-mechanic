from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent.models import AgentResult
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


def load_agent_results(path: str | Path) -> dict[str, AgentResult]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("agent results must be a JSON object keyed by case_id")
    return {
        case_id: AgentResult.model_validate(result)
        for case_id, result in raw.items()
    }


def _evaluate_agent_case(
    case: dict[str, Any],
    result: AgentResult | None,
    response,
    validator: SourceValidator,
) -> dict[str, Any]:
    if result is None:
        return {"evaluated": False, "agent_pass": None}
    normalized_answer = normalize_quote(result.answer).casefold()
    missing_facts = [
        fact
        for fact in case["required_facts"]
        if normalize_quote(fact).casefold() not in normalized_answer
    ]
    source_results = []
    for source in result.sources:
        reference = SourceRef(
            document=source.document,
            page=source.page,
            chunk_id=source.chunk_id,
            quote=source.quote,
        )
        validation = validator.validate_evidence_reference(
            reference,
            response,
            engine_model=case["engine_model"],
        )
        source_results.append(
            {
                "chunk_id": source.chunk_id,
                "document": source.document,
                "page": source.page,
                "valid": validation.valid,
                "issues": sorted(validation.issue_codes),
            }
        )
    no_answer = case["case_type"] == "no_answer"
    references_valid = all(item["valid"] for item in source_results)
    references_complete = (
        not result.sources if no_answer else bool(result.sources) and references_valid
    )
    applicability_correct = result.verdict == case["expected_applicability"]
    return {
        "evaluated": True,
        "answer": result.answer,
        "verdict": result.verdict,
        "missing_required_facts": missing_facts,
        "applicability_correct": applicability_correct,
        "references": source_results,
        "references_valid": references_valid,
        "agent_pass": (
            not missing_facts and applicability_correct and references_complete
        ),
    }


def evaluate_golden_set(
    service: IndexedRAGService,
    golden_set: dict[str, Any],
    *,
    agent_results: Mapping[str, AgentResult] | None = None,
    agent_model: str | None = None,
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
                "agent": (
                    _evaluate_agent_case(
                        case,
                        agent_results.get(case["case_id"]),
                        response,
                        validator,
                    )
                    if agent_results is not None
                    else None
                ),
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
    agent_cases = [
        result["agent"]
        for result in results
        if result["agent"] is not None and result["agent"]["evaluated"]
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
        **(
            {
                "agent_evaluation": {
                    "model": agent_model,
                    "index_build_id": service.index_build_id,
                    "case_count": len(agent_cases),
                    "passed_cases": sum(case["agent_pass"] for case in agent_cases),
                    "pass_rate": (
                        sum(case["agent_pass"] for case in agent_cases) / len(agent_cases)
                        if agent_cases
                        else None
                    ),
                    "fact_support_rate": (
                        sum(not case["missing_required_facts"] for case in agent_cases)
                        / len(agent_cases)
                        if agent_cases
                        else None
                    ),
                    "applicability_accuracy": (
                        sum(case["applicability_correct"] for case in agent_cases)
                        / len(agent_cases)
                        if agent_cases
                        else None
                    ),
                }
            }
            if agent_results is not None
            else {}
        ),
        "cases": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate the RAG golden set")
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--golden-set", type=Path, default=DEFAULT_GOLDEN_SET)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--agent-results",
        type=Path,
        help="JSON object keyed by golden case_id with factual AgentResult values",
    )
    parser.add_argument("--agent-model")
    args = parser.parse_args()
    output = args.output or args.index / "golden_report.json"
    service = IndexedRAGService.from_directory(args.index)
    agent_results = load_agent_results(args.agent_results) if args.agent_results else None
    report = evaluate_golden_set(
        service,
        load_golden_set(args.golden_set),
        agent_results=agent_results,
        agent_model=args.agent_model,
    )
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
