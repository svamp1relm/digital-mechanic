from backend.retrieval import merge_diagnostic_responses
from backend.tests.factories import make_hit, make_retrieval


def test_merge_diagnostic_responses_deduplicates_and_preserves_neighbors():
    unrelated = make_hit(chunk_id="unrelated", score=0.5, page=100)
    relevant = make_hit(chunk_id="relevant", score=0.9, page=28)
    neighbor = make_hit(chunk_id="neighbor", score=0, page=29, context_for="relevant")
    responses = (
        make_retrieval(hits=(unrelated,)),
        make_retrieval(hits=(relevant, relevant, neighbor), warnings=("warning", "warning")),
    )

    merged = merge_diagnostic_responses(responses)

    assert merged.outcome == "candidates"
    assert [hit.chunk_id for hit in merged.hits] == ["unrelated", "relevant", "neighbor"]
    assert merged.search_config_id == "merged-fixed-diagnostic-v3"
    assert merged.warnings == ("warning",)


def test_merge_diagnostic_responses_without_candidates_returns_no_candidates():
    response = make_retrieval(hits=())

    merged = merge_diagnostic_responses((response,))

    assert merged.outcome == "no_candidates"
    assert merged.hits == ()


def test_merge_preserves_equal_score_candidates_at_selection_boundary():
    hits = (
        make_hit(chunk_id="a", page=1, score=0.9),
        make_hit(chunk_id="b", page=2, score=0.8),
        make_hit(chunk_id="c", page=3, score=0.8),
        make_hit(chunk_id="d", page=4, score=0.7),
    )

    merged = merge_diagnostic_responses((make_retrieval(hits=hits),))

    assert [hit.chunk_id for hit in merged.hits] == ["a", "b", "c", "d"]


def test_merge_prefers_page_diversity_over_same_page_duplicate():
    hits = (
        make_hit(chunk_id="main", page=10, score=0.9),
        make_hit(chunk_id="same-page", page=10, score=0.85),
        make_hit(
            chunk_id="other-page",
            document="236-3902150-Б РЭ",
            page=11,
            score=0.8,
        ),
    )

    merged = merge_diagnostic_responses((make_retrieval(hits=hits),))

    assert [hit.chunk_id for hit in merged.hits] == ["main", "other-page"]
