from collections import Counter

from agent.models import AgentResult
from rag.golden import load_agent_results, load_golden_set


def test_first_golden_set_covers_every_engine_and_required_case_types():
    golden_set = load_golden_set()
    cases = golden_set["cases"]
    engines = Counter(case["engine_model"] for case in cases)
    case_types = {case["case_type"] for case in cases}

    assert len(cases) == 21
    assert engines == Counter(
        {
            "ЯМЗ-236М2": 7,
            "ЯМЗ-536": 5,
            "ЗМЗ-5234.10": 3,
            "ЗМЗ-40904.10": 3,
            "ЗМЗ-40905.10": 3,
        }
    )
    assert {"ocr", "table", "general_only", "no_answer", "multi_page", "conflict"} <= case_types


def test_golden_cases_have_traceable_pages_facts_and_evidence():
    for case in load_golden_set()["cases"]:
        assert case["case_id"]
        assert case["query"]
        assert 1 <= case["top_k"] <= 20
        assert "manual_semantic_support" in case
        if case["case_type"] == "no_answer":
            assert case["expected_outcome"] == "no_candidates"
            assert case["expected"] == []
            assert case["evidence"] == []
            continue
        assert case["expected"]
        assert case["required_facts"]
        assert case["evidence"]
        for expected in case["expected"]:
            assert expected["doc_id"]
            assert all(page >= 1 for page in expected["pages"])
        for evidence in case["evidence"]:
            assert evidence["doc_id"]
            assert evidence["page"] >= 1
            assert evidence["quote"].strip()


def test_multipage_case_requires_separate_page_quotes():
    case = next(
        case
        for case in load_golden_set()["cases"]
        if case["case_type"] == "multi_page"
    )

    pages = [evidence["page"] for evidence in case["evidence"]]

    assert pages == [269, 270, 271]
    assert len(set(pages)) == 3


def test_conflict_case_requires_operation_and_both_repair_pages():
    case = next(
        case
        for case in load_golden_set()["cases"]
        if case["case_id"] == "y236-cold-vs-15min"
    )

    expected = {(item["doc_id"], page) for item in case["expected"] for page in item["pages"]}
    assert expected == {
        ("yamz236-operation", 31),
        ("yamz236-repair", 269),
        ("yamz236-repair", 276),
    }
    assert case["manual_semantic_support"] is True


def test_oil_pressure_conflict_has_independent_contexts_and_safe_lower_bound():
    case = next(
        case
        for case in load_golden_set()["cases"]
        if case["case_id"] == "y236-oil-pressure-conflict"
    )

    expected = {(item["doc_id"], page) for item in case["expected"] for page in item["pages"]}
    assert expected == {
        ("yamz236-repair", 12),
        ("yamz236-repair", 267),
        ("yamz236-operation", 19),
    }
    assert "400-730" in case["evidence"][0]["quote"]
    assert all("400-700" in item["quote"] for item in case["evidence"][1:])
    assert case["manual_semantic_support"] is True


def test_main_bearing_conflict_separates_torques_and_tightening_steps():
    case = next(
        case
        for case in load_golden_set()["cases"]
        if case["case_id"] == "y236-main-bearing-torque-conflict"
    )

    expected = {(item["doc_id"], page) for item in case["expected"] for page in item["pages"]}
    assert expected == {
        ("yamz236-repair", 41),
        ("yamz236-repair", 248),
        ("yamz236-repair", 286),
        ("yamz236-operation", 68),
    }
    quotes = [item["quote"] for item in case["evidence"]]
    assert any("два приема" in quote for quote in quotes)
    assert any("три приема" in quote for quote in quotes)
    assert any("421" in quote and "461" in quote for quote in quotes)
    assert any("430-470" in quote for quote in quotes)
    assert any("42 до 46" in quote for quote in quotes)
    assert case["manual_semantic_support"] is True


def test_agent_results_loader_validates_factual_results(tmp_path):
    result = AgentResult(
        outcome="insufficient_evidence",
        verdict="not_found",
        answer="Ответ не найден в доступном индексе.",
    )
    path = tmp_path / "agent_results.json"
    path.write_text(
        f'{{"y236-cold-vs-15min": {result.model_dump_json()}}}',
        encoding="utf-8",
    )

    loaded = load_agent_results(path)

    assert loaded == {"y236-cold-vs-15min": result}
