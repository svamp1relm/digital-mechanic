import json
import re
import subprocess
from collections import Counter, defaultdict

import pytest

from agent.models import SourceRef as AgentSourceRef
from backend.models import Diagnostic
from backend.policy import DiagnosticSearchPolicy
from backend.questions import chat_retrieval_queries
from backend.retrieval import (
    IndexedRAGAdapter,
    merge_chat_responses,
    merge_diagnostic_responses,
)
from rag.build import (
    DEFAULT_TESSERACT,
    BuildConfig,
    _ocr_page,
    sha256_file,
)
from rag.golden import evaluate_golden_set, load_golden_set
from rag.models import RetrievalRequest, SourceRef, make_chunk_id, normalize_quote
from rag.service import CANDIDATE_THRESHOLD, IndexedRAGService
from rag.validation import SourceValidator
from tests.support.factories import make_applicable_result
from tests.support.real_services import REAL_INDEX_PATH, ROOT

EXPECTED_DOCUMENTS = {
    "yamz236-operation": ("236-3902150-Б РЭ", 172, ("ЯМЗ-236М2",)),
    "yamz236-repair": ("236.01.01 РК", 287, ("ЯМЗ-236М2",)),
    "yamz536-operation": ("536.3902150 РЭ", 285, ("ЯМЗ-536",)),
    "yamz536-repair": ("536.01.02 РК", 603, ("ЯМЗ-536",)),
    "zmz5234-repair": (
        "Двигатели ЗМЗ-5234.10 со сцеплением. Руководство по ремонту",
        158,
        ("ЗМЗ-5234.10",),
    ),
    "zmz40904-40905-rk": (
        "Руководство по эксплуатации, техническому обслуживанию и ремонту",
        238,
        ("ЗМЗ-40904.10", "ЗМЗ-40905.10"),
    ),
}


@pytest.fixture(scope="module")
def index_path():
    required = [
        REAL_INDEX_PATH / "manifest.json",
        REAL_INDEX_PATH / "pages.jsonl",
        REAL_INDEX_PATH / "chunks.jsonl",
    ]
    if not all(path.is_file() for path in required):
        pytest.skip("Для интеграционной проверки нужен собранный rag/.index")
    manifest = json.loads(required[0].read_text(encoding="utf-8"))
    missing_pdfs = [
        document["source_file"]
        for document in manifest["documents"]
        if not (ROOT / document["source_file"]).is_file()
    ]
    if missing_pdfs:
        pytest.skip(f"Не выданы исходные PDF: {missing_pdfs}")
    return REAL_INDEX_PATH


@pytest.fixture(scope="module")
def real_service(index_path):
    return IndexedRAGService.from_directory(index_path)


@pytest.fixture(scope="module")
def index_files(index_path):
    manifest = json.loads((index_path / "manifest.json").read_text(encoding="utf-8"))
    pages = [
        json.loads(line)
        for line in (index_path / "pages.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    chunks = [
        json.loads(line)
        for line in (index_path / "chunks.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return manifest, pages, chunks


def test_manifest_hashes_and_page_counts_match_all_six_real_pdfs(index_files):
    manifest, pages, _ = index_files
    documents = {document["doc_id"]: document for document in manifest["documents"]}

    assert set(documents) == set(EXPECTED_DOCUMENTS)
    assert manifest["document_count"] == 6
    assert manifest["page_count"] == 1743 == len(pages)
    assert manifest["search"]["candidate_threshold"] == 0.50
    assert manifest["search"]["score_is_probability"] is False
    for doc_id, (document_name, page_count, engine_models) in EXPECTED_DOCUMENTS.items():
        document = documents[doc_id]
        assert document["document"] == document_name
        assert document["page_count"] == page_count
        assert tuple(document["engine_models"]) == engine_models
        pdf_path = ROOT / document["source_file"]
        assert sha256_file(pdf_path) == document["source_sha256"]
        info = subprocess.run(
            ["pdfinfo", str(pdf_path)],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        match = re.search(r"^Pages:\s+(\d+)\s*$", info, flags=re.MULTILINE)
        assert match is not None
        assert int(match.group(1)) == page_count


def test_page_ledger_and_deterministic_chunks_match_manifest(index_files):
    manifest, pages, chunks = index_files
    documents = {document["doc_id"]: document for document in manifest["documents"]}
    pages_by_document = defaultdict(list)
    for page in pages:
        pages_by_document[page["doc_id"]].append(page)
        assert page["content_char_count"] >= 0
        assert page["extraction_method"] in {"text", "ocr", "mixed", "empty"}
        if page["extraction_method"] == "empty":
            assert page["content_char_count"] == 0

    for doc_id, document in documents.items():
        records = pages_by_document[doc_id]
        assert sorted(page["page"] for page in records) == list(
            range(1, document["page_count"] + 1)
        )
        statistics = Counter(page["extraction_method"] for page in records)
        assert dict(statistics) == document["page_statistics"]
        assert sum(statistics.values()) == document["page_count"]

    assert dict(Counter(page["extraction_method"] for page in pages)) == {
        method: count
        for method, count in manifest["page_statistics"].items()
        if count
    }
    assert len({chunk["chunk_id"] for chunk in chunks}) == len(chunks)
    assert len(chunks) == manifest["chunk_count"]
    assert manifest["build"]["chunking"]["page_boundaries"] == "never_crossed"
    for chunk in chunks:
        document = documents[chunk["doc_id"]]
        assert chunk["document"] == document["document"]
        assert chunk["doc_title"] == document["title"]
        assert tuple(chunk["engine_models"]) == tuple(document["engine_models"])
        assert 1 <= chunk["page"] <= document["page_count"]
        assert chunk["text"].strip()
        assert chunk["chunk_id"] == make_chunk_id(
            doc_id=chunk["doc_id"],
            source_sha256=document["source_sha256"],
            page=chunk["page"],
            chunk_index=chunk["chunk_index"],
            text=chunk["text"],
        )


def test_real_golden_set_rechecks_retrieval_facts_and_refusal(real_service):
    report = evaluate_golden_set(real_service, load_golden_set())

    assert report["case_count"] == 21
    assert report["passed_cases"] == 21
    assert report["page_recall"] == 1.0
    assert report["fact_support_rate"] == 1.0
    assert report["reference_validity_rate"] == 1.0
    assert report["refusal_accuracy"] == 1.0
    assert report["declared_manual_review_coverage"] == 3 / 21
    assert "semantic_support_rate" not in report


def test_real_queries_keep_engine_filter_threshold_and_explicit_warning(real_service):
    for case in load_golden_set()["cases"]:
        request = RetrievalRequest(
            query=case["query"],
            engine_model=case["engine_model"],
            vehicle_id=f"integration-{case['case_id']}",
            limit=case["top_k"],
        )
        response = (
            real_service.retrieve_with_neighbors(request, before=2, after=2)
            if case["case_type"] == "multi_page"
            else real_service.retrieve(request)
        )
        assert response.hits or case["case_type"] == "no_answer"
        assert all(case["engine_model"] in hit.engine_models for hit in response.hits)
        assert all(
            hit.score >= CANDIDATE_THRESHOLD
            for hit in response.hits
            if hit.context_for is None
        )
        assert any("не confidence" in warning for warning in response.warnings)
        assert any("0.50" in warning for warning in response.warnings)


def test_real_ocr_page_recovers_indexed_valve_order_and_procedure(
    index_files,
    tmp_path,
):
    manifest, pages, chunks = index_files
    page = next(
        page
        for page in pages
        if page["doc_id"] == "yamz236-repair" and page["page"] == 271
    )
    chunk = next(
        chunk
        for chunk in chunks
        if chunk["doc_id"] == "yamz236-repair" and chunk["page"] == 271
    )
    assert page["extraction_method"] == chunk["extraction_method"] == "mixed"
    assert page["ocr_attempted"] is True
    assert page["ocr_error"] is None
    assert "SHORT_TEXT_LAYER" in page["warnings"]
    assert chunk["text"].startswith("C\n\n")
    indexed_ocr = chunk["text"].split("\n\n", 1)[1]

    document = next(
        document
        for document in manifest["documents"]
        if document["doc_id"] == "yamz236-repair"
    )
    actual_ocr = _ocr_page(
        ROOT / document["source_file"],
        271,
        work_dir=tmp_path,
        pdftoppm="pdftoppm",
        tesseract=str(DEFAULT_TESSERACT),
        config=BuildConfig(),
    )

    assert actual_ocr == indexed_ocr
    assert "1-4-2-5-3-6" in actual_ocr
    assert normalize_quote(
        "После регулировки зазоров пустить двигатель и прослушать его работу."
    ) in normalize_quote(actual_ocr)


def test_multipage_evidence_uses_ordered_separate_quotes(real_service):
    case = next(
        case
        for case in load_golden_set()["cases"]
        if case["case_type"] == "multi_page"
    )
    response = real_service.retrieve_with_neighbors(
        RetrievalRequest(
            query=case["query"],
            engine_model=case["engine_model"],
            vehicle_id="integration-multipage",
            limit=case["top_k"],
        ),
        before=2,
        after=2,
    )
    documents = {
        document["doc_id"]: document["document"]
        for document in real_service.manifest["documents"]
    }
    validator = SourceValidator(real_service)
    references = []
    for evidence in case["evidence"]:
        hit = next(
            hit
            for hit in response.hits
            if hit.document == documents[evidence["doc_id"]]
            and hit.page == evidence["page"]
            and normalize_quote(evidence["quote"]) in normalize_quote(hit.text)
        )
        source = SourceRef(
            document=hit.document,
            page=hit.page,
            chunk_id=hit.chunk_id,
            quote=evidence["quote"],
        )
        validation = validator.validate_evidence_reference(
            source,
            response,
            engine_model=case["engine_model"],
        )
        assert validation.valid, validation.issues
        references.append(source)

    assert [source.page for source in references] == [269, 270, 271]
    assert len({source.chunk_id for source in references}) == 3
    combined_quote = " ".join(evidence["quote"] for evidence in case["evidence"])
    forged = references[0].__class__(
        document=references[0].document,
        page=references[0].page,
        chunk_id=references[0].chunk_id,
        quote=combined_quote,
    )
    validation = validator.validate_evidence_reference(
        forged,
        response,
        engine_model=case["engine_model"],
    )
    assert not validation.valid
    assert "QUOTE_MISMATCH" in validation.issue_codes


def test_existing_foreign_engine_chunk_is_rejected(real_service):
    allowed = real_service.retrieve(
        RetrievalRequest(
            query="Дизельная топливоподача",
            engine_model="ЯМЗ-236М2",
            vehicle_id="integration-source",
        )
    )
    foreign = real_service.retrieve(
        RetrievalRequest(
            query="турбокомпрессор перед остановкой",
            engine_model="ЯМЗ-536",
            vehicle_id="integration-source",
        )
    )
    hit = foreign.hits[0]
    source = SourceRef(
        document=hit.document,
        page=hit.page,
        chunk_id=hit.chunk_id,
        quote=hit.text,
    )

    validation = SourceValidator(real_service).validate_evidence_reference(
        source,
        allowed,
        engine_model="ЯМЗ-236М2",
    )

    assert not validation.valid
    assert {"ENGINE_MISMATCH", "CHUNK_NOT_RETURNED"} <= validation.issue_codes


@pytest.mark.anyio
async def test_backend_adapter_preserves_candidate_score_warning(real_service, index_path):
    adapter = IndexedRAGAdapter(index_path, service=real_service)

    response = await adapter.search(
        "тепловой зазор клапана",
        "ЯМЗ-236М2",
        "integration-warning",
        None,
    )

    assert response.hits
    assert any(
        "не confidence" in warning and "0.50" in warning
        for warning in response.model_dump().get("warnings", ())
    )


@pytest.mark.anyio
async def test_backend_adapter_preserves_multipage_context_markers(
    real_service,
    index_path,
):
    case = next(
        case
        for case in load_golden_set()["cases"]
        if case["case_type"] == "multi_page"
    )
    expanded = real_service.retrieve_with_neighbors(
        RetrievalRequest(
            query=case["query"],
            engine_model=case["engine_model"],
            vehicle_id="integration-context",
            limit=case["top_k"],
        ),
        before=1,
        after=1,
    )
    context_hit = next(hit for hit in expanded.hits if hit.context_for is not None)
    adapter = IndexedRAGAdapter(index_path, service=real_service)

    response = await adapter.search(
        case["query"],
        case["engine_model"],
        "integration-context",
        None,
        limit=case["top_k"],
    )
    adapted_hit = next(
        hit for hit in response.hits if hit.chunk_id == context_hit.chunk_id
    )

    assert adapted_hit.model_dump().get("context_for") == context_hit.context_for


@pytest.mark.anyio
async def test_f01_diagnostic_merge_preserves_both_conflict_sources(
    real_service,
    index_path,
):
    vehicles = json.loads((ROOT / "data" / "vehicles.json").read_text(encoding="utf-8"))[
        "vehicles"
    ]
    vehicle = next(vehicle for vehicle in vehicles if vehicle["vehicle_id"] == "B418HK98")
    raw = next(
        session for session in vehicle["sessions"] if session["session_id"] == "S-0008"
    )
    diagnostic = Diagnostic.model_validate(
        {key: value for key, value in raw.items() if key in Diagnostic.model_fields}
    )
    queries = DiagnosticSearchPolicy.queries(diagnostic, vehicle["engine_model"])
    adapter = IndexedRAGAdapter(index_path, service=real_service)
    responses = []
    for query in queries:
        response = await adapter.search(
            query,
            vehicle["engine_model"],
            diagnostic.vehicle_id,
            diagnostic.session_id,
        )
        if response.hits:
            responses.append(response)

    merged = merge_diagnostic_responses(tuple(responses))
    pages = {(hit.document, hit.page) for hit in merged.hits}

    assert "холодный двигатель" in queries[2]
    assert "15 минут" in queries[2]
    assert {
        ("236-3902150-Б РЭ", 31),
        ("236.01.01 РК", 43),
        ("236.01.01 РК", 269),
        ("236.01.01 РК", 276),
    } <= pages
    assert all("ЯМЗ-236М2" in hit.engine_models for hit in merged.hits)



@pytest.mark.anyio
async def test_procedure_suggestion_chat_retrieval_finds_complete_valve_procedure(
    real_service,
    index_path,
):
    question = (
        "Как проверить и отрегулировать тепловые зазоры клапанного механизма "
        "по руководству ЯМЗ-236М2?"
    )
    adapter = IndexedRAGAdapter(index_path, service=real_service)
    responses = []
    for query in chat_retrieval_queries(question, "ЯМЗ-236М2"):
        response = await adapter.search(
            query,
            "ЯМЗ-236М2",
            "integration-procedure-chat",
            None,
            after=3,
        )
        if response.hits:
            responses.append(response)

    merged = merge_chat_responses(tuple(responses))
    pages = {(hit.document, hit.page) for hit in merged.hits}

    assert len(chat_retrieval_queries(question, "ЯМЗ-236М2")) == 2
    assert {
        ("236-3902150-Б РЭ", 31),
        ("236.01.01 РК", 269),
        ("236.01.01 РК", 270),
        ("236.01.01 РК", 271),
    } <= pages
    assert all("ЯМЗ-236М2" in hit.engine_models for hit in merged.hits)



@pytest.mark.anyio
async def test_procedure_chat_merge_preserves_relevant_pages_for_every_engine(
    real_service,
    index_path,
):
    cases = {}
    for case in load_golden_set()["cases"]:
        if case["case_type"] in {"no_answer", "conflict", "multi_page"}:
            continue
        expected_pages = [
            (expected["doc_id"], page)
            for expected in case["expected"]
            for page in expected["pages"]
        ]
        if len(expected_pages) == 1:
            cases.setdefault(case["engine_model"], (case, expected_pages[0]))

    assert set(cases) == {
        engine
        for _, _, engines in EXPECTED_DOCUMENTS.values()
        for engine in engines
    }
    adapter = IndexedRAGAdapter(index_path, service=real_service)
    for engine_model, (case, (doc_id, page)) in cases.items():
        responses = []
        for query in chat_retrieval_queries(case["query"], engine_model):
            response = await adapter.search(
                query,
                engine_model,
                f"integration-procedure-{case['case_id']}",
                None,
                limit=case["top_k"],
            )
            if response.hits:
                responses.append(response)
        merged = merge_chat_responses(tuple(responses))

        assert (EXPECTED_DOCUMENTS[doc_id][0], page) in {
            (hit.document, hit.page) for hit in merged.hits
        }
        assert all(engine_model in hit.engine_models for hit in merged.hits)



@pytest.mark.anyio
async def test_belt_suggestion_chat_retrieval_finds_tension_procedure(
    real_service,
    index_path,
):
    question = (
        "Как проверить натяжение и состояние ремённого привода агрегатов "
        "по руководству ЯМЗ-236М2?"
    )
    adapter = IndexedRAGAdapter(index_path, service=real_service)
    responses = []
    for query in chat_retrieval_queries(question, "ЯМЗ-236М2"):
        response = await adapter.search(
            query,
            "ЯМЗ-236М2",
            "integration-belt-chat",
            None,
        )
        if response.hits:
            responses.append(response)

    merged = merge_chat_responses(tuple(responses))
    returned_pages = {(hit.document, hit.page) for hit in merged.hits}
    expected_pages = {
        ("236-3902150-Б РЭ", 28),
        ("236-3902150-Б РЭ", 30),
        ("236-3902150-Б РЭ", 138),
        ("236-3902150-Б РЭ", 139),
        ("236-3902150-Б РЭ", 140),
        ("236-3902150-Б РЭ", 156),
        ("236.01.01 РК", 259),
        ("236.01.01 РК", 260),
    }

    assert returned_pages & expected_pages
    assert all("ЯМЗ-236М2" in hit.engine_models for hit in merged.hits)



@pytest.mark.anyio
@pytest.mark.parametrize(
    ("question", "expected_pages"),
    [
        (
            "Какое давление масла показывать: 400–700 или 400–730 кПа?",
            {
                ("236.01.01 РК", 12),
                ("236.01.01 РК", 267),
                ("236-3902150-Б РЭ", 19),
            },
        ),
        (
            "Какой момент и число приёмов затяжки болтов коренных подшипников?",
            {
                ("236.01.01 РК", 41),
                ("236.01.01 РК", 248),
                ("236.01.01 РК", 286),
                ("236-3902150-Б РЭ", 68),
            },
        ),
    ],
)
async def test_conflict_chat_retrieval_preserves_all_required_sources(
    real_service, index_path, question, expected_pages
):
    adapter = IndexedRAGAdapter(index_path, service=real_service)
    responses = []
    for query in chat_retrieval_queries(question, "ЯМЗ-236М2"):
        response = await adapter.search(
            query,
            "ЯМЗ-236М2",
            "integration-conflict-chat",
            None,
            limit=20,
            after=3,
        )
        if response.hits:
            responses.append(response)

    merged = merge_chat_responses(tuple(responses))
    pages = {(hit.document, hit.page) for hit in merged.hits}

    assert len(chat_retrieval_queries(question, "ЯМЗ-236М2")) == 2
    assert expected_pages <= pages
    assert all("ЯМЗ-236М2" in hit.engine_models for hit in merged.hits)


def test_golden_agent_evaluation_checks_actual_answer_facts_verdict_and_sources(real_service):
    case = load_golden_set()["cases"][0]
    response = real_service.retrieve(
        RetrievalRequest(
            query=case["query"],
            engine_model=case["engine_model"],
            vehicle_id="golden-agent-evaluation",
            limit=case["top_k"],
        )
    )
    evidence = case["evidence"][0]
    hit = next(
        hit
        for hit in response.hits
        if hit.page == evidence["page"]
        and normalize_quote(evidence["quote"]) in normalize_quote(hit.text)
    )
    result = make_applicable_result(hit).model_copy(
        update={
            "answer": case["required_facts"][0],
            "sources": (
                AgentSourceRef(
                    document=hit.document,
                    page=hit.page,
                    chunk_id=hit.chunk_id,
                    quote=evidence["quote"],
                ),
            ),
        }
    )

    report = evaluate_golden_set(
        real_service,
        load_golden_set(),
        agent_results={case["case_id"]: result},
        agent_model="controlled-test",
    )

    agent_case = report["cases"][0]["agent"]
    assert agent_case["agent_pass"] is True
    assert report["agent_evaluation"]["case_count"] == 1
    assert report["agent_evaluation"]["passed_cases"] == 1

    incomplete = result.model_copy(update={"answer": "Неполный ответ."})
    report = evaluate_golden_set(
        real_service,
        load_golden_set(),
        agent_results={case["case_id"]: incomplete},
    )
    assert report["cases"][0]["agent"]["missing_required_facts"] == case["required_facts"]
    assert report["cases"][0]["agent"]["agent_pass"] is False
