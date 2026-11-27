from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .models import Chunk, make_chunk_id
from .service import CANDIDATE_THRESHOLD, REAL_SEARCH_CONFIG_ID

EXTRACTION_VERSION = "pdf-text-ocr-chunks-v1"
INDEX_SCHEMA_VERSION = "rag-index-v1"
DEFAULT_SOURCE_ROOT = Path(__file__).resolve().parent.parent / "data" / "manuals"
DEFAULT_OUTPUT = Path(__file__).resolve().parent / ".index"
DEFAULT_TESSERACT = (
    Path(__file__).resolve().parent.parent / "data" / "ocr-env" / "bin" / "tesseract"
)


@dataclass(frozen=True, slots=True)
class DocumentSpec:
    doc_id: str
    document: str
    title: str
    engine_models: tuple[str, ...]
    source_file: str
    page_count: int

    @property
    def filename(self) -> str:
        return Path(self.source_file).name


DOCUMENT_SPECS = (
    DocumentSpec(
        doc_id="yamz236-operation",
        document="236-3902150-Б РЭ",
        title="Руководство по эксплуатации двигателей ЯМЗ-236М2",
        engine_models=("ЯМЗ-236М2",),
        source_file="data/manuals/ЯМЗ_236_руководство по эксплуатации.pdf",
        page_count=172,
    ),
    DocumentSpec(
        doc_id="yamz236-repair",
        document="236.01.01 РК",
        title="Руководство по ремонту двигателей ЯМЗ-236М2",
        engine_models=("ЯМЗ-236М2",),
        source_file="data/manuals/ЯМЗ_236_руководство по РЕМОНТУ.pdf",
        page_count=287,
    ),
    DocumentSpec(
        doc_id="yamz536-operation",
        document="536.3902150 РЭ",
        title="Руководство по эксплуатации двигателей ЯМЗ-536",
        engine_models=("ЯМЗ-536",),
        source_file="data/manuals/yamz-536_re_2016.pdf",
        page_count=285,
    ),
    DocumentSpec(
        doc_id="yamz536-repair",
        document="536.01.02 РК",
        title="Руководство по ремонту двигателей ЯМЗ-536",
        engine_models=("ЯМЗ-536",),
        source_file="data/manuals/yamz-536_rk_2013.pdf",
        page_count=603,
    ),
    DocumentSpec(
        doc_id="zmz5234-repair",
        document="Двигатели ЗМЗ-5234.10 со сцеплением. Руководство по ремонту",
        title="Двигатели ЗМЗ-5234.10 со сцеплением. Руководство по ремонту",
        engine_models=("ЗМЗ-5234.10",),
        source_file="data/manuals/zmz-5234_rk_2025.pdf",
        page_count=158,
    ),
    DocumentSpec(
        doc_id="zmz40904-40905-rk",
        document="Руководство по эксплуатации, техническому обслуживанию и ремонту",
        title=(
            "Руководство по эксплуатации, техническому обслуживанию и ремонту "
            "ЗМЗ-40904.10 и ЗМЗ-40905.10"
        ),
        engine_models=("ЗМЗ-40904.10", "ЗМЗ-40905.10"),
        source_file="data/manuals/zmz-40904-40905_rk_2025.pdf",
        page_count=238,
    ),
)


@dataclass(frozen=True, slots=True)
class BuildConfig:
    max_chunk_chars: int = 1800
    chunk_overlap_chars: int = 250
    short_page_threshold: int = 100
    ocr_dpi: int = 200
    ocr_language: str = "rus+eng"
    ocr_psm: int = 3

    def __post_init__(self) -> None:
        if self.max_chunk_chars < 200:
            raise ValueError("max_chunk_chars must be at least 200")
        if not 0 <= self.chunk_overlap_chars < self.max_chunk_chars // 2:
            raise ValueError("chunk_overlap_chars must be less than half a chunk")
        if self.short_page_threshold < 0:
            raise ValueError("short_page_threshold must be non-negative")
        if not 72 <= self.ocr_dpi <= 600:
            raise ValueError("ocr_dpi must be between 72 and 600")
        if not self.ocr_language.strip():
            raise ValueError("ocr_language must be non-empty")

    def to_dict(self) -> dict[str, Any]:
        return {
            "extraction_version": EXTRACTION_VERSION,
            "chunking": {
                "max_chars": self.max_chunk_chars,
                "overlap_chars": self.chunk_overlap_chars,
                "page_boundaries": "never_crossed",
            },
            "normalization": {
                "unicode": "NFC",
                "line_endings": "LF",
                "dehyphenation": "Cyrillic letter-hyphen-newline-Cyrillic letter",
                "trailing_whitespace": "stripped",
            },
            "ocr": {
                "language": self.ocr_language,
                "dpi": self.ocr_dpi,
                "psm": self.ocr_psm,
                "short_page_threshold_non_whitespace": self.short_page_threshold,
                "omp_thread_limit": 1,
            },
        }


class BuildError(RuntimeError):
    pass


def normalize_extracted_text(value: str) -> str:
    import unicodedata

    value = unicodedata.normalize(
        "NFC", value.replace("\r\n", "\n").replace("\r", "\n")
    )
    value = value.replace("\u00a0", " ").replace("\f", "")
    value = "".join(
        character
        for character in value
        if character in "\n\t" or unicodedata.category(character) != "Cc"
    )
    value = re.sub(r"([А-Яа-яЁё])-[ \t]*\n[ \t]*([А-Яа-яЁё])", r"\1\2", value)
    lines = [re.sub(r"[ \t]+$", "", line) for line in value.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def chunk_page_text(
    text: str,
    *,
    max_chars: int = 1800,
    overlap_chars: int = 250,
) -> tuple[str, ...]:
    if not text:
        return ()
    if len(text) <= max_chars:
        return (text,)
    chunks: list[str] = []
    start = 0
    while start < len(text):
        hard_end = min(len(text), start + max_chars)
        if hard_end == len(text):
            end = hard_end
        else:
            minimum_boundary = start + max_chars // 2
            candidates = (
                text.rfind("\n\n", minimum_boundary, hard_end),
                text.rfind(". ", minimum_boundary, hard_end),
                text.rfind("\n", minimum_boundary, hard_end),
                text.rfind(" ", minimum_boundary, hard_end),
            )
            boundary = max(candidates)
            end = hard_end if boundary < 0 else boundary + 1
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        next_start = max(start + 1, end - overlap_chars)
        if overlap_chars:
            whitespace = re.search(r"\s", text[next_start:end])
            if whitespace:
                next_start += whitespace.end()
        if next_start <= start:
            next_start = end
        start = next_start
    return tuple(chunks)


def make_page_chunks(
    spec: DocumentSpec,
    *,
    source_sha256: str,
    page: int,
    extraction_method: str,
    text: str,
    config: BuildConfig = BuildConfig(),
) -> tuple[Chunk, ...]:
    pieces = chunk_page_text(
        text,
        max_chars=config.max_chunk_chars,
        overlap_chars=config.chunk_overlap_chars,
    )
    return tuple(
        Chunk(
            chunk_id=make_chunk_id(
                doc_id=spec.doc_id,
                source_sha256=source_sha256,
                page=page,
                chunk_index=chunk_index,
                text=piece,
            ),
            text=piece,
            doc_id=spec.doc_id,
            document=spec.document,
            doc_title=spec.title,
            page=page,
            engine_models=spec.engine_models,
            extraction_method=extraction_method,
            chunk_index=chunk_index,
        )
        for chunk_index, piece in enumerate(pieces)
    )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(command, check=True, capture_output=True, **kwargs)
    except FileNotFoundError as error:
        raise BuildError(f"required executable not found: {command[0]}") from error
    except subprocess.CalledProcessError as error:
        stderr = error.stderr.decode("utf-8", errors="replace").strip()
        raise BuildError(f"command failed: {command[0]}: {stderr}") from error


def _tool_version(executable: str, argument: str = "--version") -> str:
    result = _run([executable, argument])
    output = result.stdout.decode("utf-8", errors="replace")
    if not output.strip():
        output = result.stderr.decode("utf-8", errors="replace")
    return output.splitlines()[0].strip()


def _pdf_page_count(pdfinfo: str, path: Path) -> int:
    result = _run([pdfinfo, str(path)])
    match = re.search(
        r"^Pages:\s+(\d+)\s*$",
        result.stdout.decode("utf-8", errors="replace"),
        flags=re.MULTILINE,
    )
    if not match:
        raise BuildError(f"pdfinfo returned no page count for {path.name}")
    return int(match.group(1))


def _pdf_text_pages(pdftotext: str, path: Path, page_count: int) -> list[str]:
    result = _run([pdftotext, "-layout", "-enc", "UTF-8", str(path), "-"])
    pages = result.stdout.decode("utf-8").split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    if len(pages) != page_count:
        raise BuildError(
            f"pdftotext returned {len(pages)} pages for {path.name}, "
            f"expected {page_count}"
        )
    return [normalize_extracted_text(page) for page in pages]


def _ocr_page(
    path: Path,
    page: int,
    *,
    work_dir: Path,
    pdftoppm: str,
    tesseract: str,
    config: BuildConfig,
) -> str:
    prefix = work_dir / "page"
    image_path = prefix.with_suffix(".png")
    try:
        _run(
            [
                pdftoppm,
                "-f",
                str(page),
                "-l",
                str(page),
                "-r",
                str(config.ocr_dpi),
                "-png",
                "-singlefile",
                str(path),
                str(prefix),
            ]
        )
        image = image_path.read_bytes()
        environment = dict(os.environ)
        environment["OMP_THREAD_LIMIT"] = "1"
        result = _run(
            [
                tesseract,
                "stdin",
                "stdout",
                "-l",
                config.ocr_language,
                "--psm",
                str(config.ocr_psm),
            ],
            input=image,
            env=environment,
            timeout=180,
        )
        return normalize_extracted_text(result.stdout.decode("utf-8", errors="replace"))
    finally:
        image_path.unlink(missing_ok=True)


def _non_whitespace(value: str) -> int:
    return len(re.sub(r"\s+", "", value))


def _page_record(
    spec: DocumentSpec,
    page: int,
    text: str,
    ocr_text: str,
    *,
    ocr_attempted: bool,
    ocr_error: str | None,
    config: BuildConfig,
) -> tuple[dict[str, Any], str, str]:
    warnings: list[str] = []
    short = _non_whitespace(text) < config.short_page_threshold
    if short:
        warnings.append("SHORT_TEXT_LAYER")
    if ocr_error:
        warnings.append("OCR_ERROR")
    if ocr_attempted and not ocr_text and not ocr_error:
        warnings.append("OCR_EMPTY")
    if "\ufffd" in text or "\ufffd" in ocr_text:
        warnings.append("REPLACEMENT_CHARACTER")
    if text and ocr_text:
        extraction_method = "mixed"
        combined = f"{text}\n\n{ocr_text}"
    elif ocr_text:
        extraction_method = "ocr"
        combined = ocr_text
    elif text:
        extraction_method = "text"
        combined = text
    else:
        extraction_method = "empty"
        combined = ""
        warnings.append("EMPTY_PAGE")
    record = {
        "doc_id": spec.doc_id,
        "page": page,
        "extraction_method": extraction_method,
        "text_layer_char_count": len(text),
        "text_layer_non_whitespace_count": _non_whitespace(text),
        "ocr_char_count": len(ocr_text),
        "ocr_non_whitespace_count": _non_whitespace(ocr_text),
        "content_char_count": len(combined),
        "ocr_attempted": ocr_attempted,
        "ocr_error": ocr_error,
        "warnings": warnings,
        "needs_manual_review": bool(warnings),
    }
    return record, combined, extraction_method


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def _write_jsonl(path: Path, values: Iterable[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as output:
        for value in values:
            output.write(_canonical(value).decode("utf-8") + "\n")


def build_index(
    *,
    source_root: Path = DEFAULT_SOURCE_ROOT,
    output_dir: Path = DEFAULT_OUTPUT,
    pdftotext: str = "pdftotext",
    pdftoppm: str = "pdftoppm",
    pdfinfo: str = "pdfinfo",
    tesseract: str = str(DEFAULT_TESSERACT),
    config: BuildConfig = BuildConfig(),
    specs: tuple[DocumentSpec, ...] = DOCUMENT_SPECS,
    created_at: str | None = None,
) -> dict[str, Any]:
    if output_dir.exists():
        raise BuildError(f"output directory already exists: {output_dir}")
    output_dir.mkdir(parents=True)
    work_dir = output_dir / ".work"
    work_dir.mkdir()
    try:
        tool_versions = {
            "pdftotext": _tool_version(pdftotext, "-v"),
            "pdftoppm": _tool_version(pdftoppm, "-v"),
            "pdfinfo": _tool_version(pdfinfo, "-v"),
            "tesseract": _tool_version(tesseract),
        }
        documents: list[dict[str, Any]] = []
        page_records: list[dict[str, Any]] = []
        chunks: list[Chunk] = []
        for spec in specs:
            path = source_root / spec.filename
            if not path.is_file():
                raise BuildError(f"source PDF not found: {path}")
            actual_page_count = _pdf_page_count(pdfinfo, path)
            if actual_page_count != spec.page_count:
                raise BuildError(
                    f"{path.name} has {actual_page_count} pages, "
                    f"expected {spec.page_count}"
                )
            source_sha256 = sha256_file(path)
            text_pages = _pdf_text_pages(pdftotext, path, actual_page_count)
            document_pages: list[dict[str, Any]] = []
            document_chunk_count = 0
            for page, text in enumerate(text_pages, start=1):
                ocr_attempted = _non_whitespace(text) < config.short_page_threshold
                ocr_text = ""
                ocr_error = None
                if ocr_attempted:
                    try:
                        ocr_text = _ocr_page(
                            path,
                            page,
                            work_dir=work_dir,
                            pdftoppm=pdftoppm,
                            tesseract=tesseract,
                            config=config,
                        )
                    except (BuildError, subprocess.TimeoutExpired) as error:
                        ocr_error = str(error)
                record, combined, extraction_method = _page_record(
                    spec,
                    page,
                    text,
                    ocr_text,
                    ocr_attempted=ocr_attempted,
                    ocr_error=ocr_error,
                    config=config,
                )
                document_pages.append(record)
                page_records.append(record)
                if combined:
                    page_chunks = make_page_chunks(
                        spec,
                        source_sha256=source_sha256,
                        page=page,
                        extraction_method=extraction_method,
                        text=combined,
                        config=config,
                    )
                    chunks.extend(page_chunks)
                    document_chunk_count += len(page_chunks)
            statistics = Counter(page["extraction_method"] for page in document_pages)
            documents.append(
                {
                    "doc_id": spec.doc_id,
                    "document": spec.document,
                    "title": spec.title,
                    "engine_models": list(spec.engine_models),
                    "source_file": spec.source_file,
                    "source_sha256": source_sha256,
                    "page_count": spec.page_count,
                    "extraction_version": EXTRACTION_VERSION,
                    "chunk_count": document_chunk_count,
                    "page_statistics": dict(sorted(statistics.items())),
                    "empty_pages": [
                        page["page"]
                        for page in document_pages
                        if page["extraction_method"] == "empty"
                    ],
                    "suspicious_pages": [
                        {"page": page["page"], "warnings": page["warnings"]}
                        for page in document_pages
                        if page["needs_manual_review"]
                    ],
                }
            )
        fingerprint_payload = {
            "schema_version": INDEX_SCHEMA_VERSION,
            "documents": documents,
            "pages": page_records,
            "chunks": [chunk.to_dict() for chunk in chunks],
            "build": config.to_dict(),
            "tool_versions": tool_versions,
            "search": {
                "search_config_id": REAL_SEARCH_CONFIG_ID,
                "candidate_threshold": CANDIDATE_THRESHOLD,
            },
        }
        index_build_id = (
            "rag-"
            + hashlib.sha256(_canonical(fingerprint_payload)).hexdigest()[:24]
        )
        page_statistics = Counter(page["extraction_method"] for page in page_records)
        manifest = {
            "schema_version": INDEX_SCHEMA_VERSION,
            "index_build_id": index_build_id,
            "created_at": created_at
            or datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "documents": documents,
            "document_count": len(documents),
            "page_count": len(page_records),
            "chunk_count": len(chunks),
            "page_statistics": {
                method: page_statistics.get(method, 0)
                for method in ("text", "ocr", "mixed", "empty")
            },
            "empty_pages": [
                {"doc_id": page["doc_id"], "page": page["page"]}
                for page in page_records
                if page["extraction_method"] == "empty"
            ],
            "suspicious_pages": [
                {
                    "doc_id": page["doc_id"],
                    "page": page["page"],
                    "warnings": page["warnings"],
                }
                for page in page_records
                if page["needs_manual_review"]
            ],
            "build": config.to_dict(),
            "tool_versions": tool_versions,
            "ocr": {
                **config.to_dict()["ocr"],
                "engine": "tesseract",
                "version": tool_versions["tesseract"],
            },
            "embedding_model": {"name": "none", "version": "not-applicable"},
            "index": {
                "type": "deterministic-idf-token-coverage",
                "tokenization": (
                    "Unicode words, casefold, fixed Russian suffix normalization"
                ),
                "score_direction": "higher_is_better",
                "score_range": [0.0, 1.0],
            },
            "search": {
                "search_config_id": REAL_SEARCH_CONFIG_ID,
                "default_limit": 5,
                "maximum_limit": 20,
                "candidate_threshold": CANDIDATE_THRESHOLD,
                "score_is_probability": False,
            },
            "files": {
                "pages": "pages.jsonl",
                "chunks": "chunks.jsonl",
            },
        }
        _write_jsonl(output_dir / "pages.jsonl", page_records)
        _write_jsonl(output_dir / "chunks.jsonl", (chunk.to_dict() for chunk in chunks))
        _write_json(output_dir / "manifest.json", manifest)
        return manifest
    except Exception:
        shutil.rmtree(output_dir)
        raise
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build the deterministic PDF/OCR RAG index"
    )
    parser.add_argument("--source-root", type=Path, default=DEFAULT_SOURCE_ROOT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--pdftotext", default="pdftotext")
    parser.add_argument("--pdftoppm", default="pdftoppm")
    parser.add_argument("--pdfinfo", default="pdfinfo")
    parser.add_argument("--tesseract", default=str(DEFAULT_TESSERACT))
    parser.add_argument("--ocr-dpi", type=int, default=200)
    args = parser.parse_args()
    manifest = build_index(
        source_root=args.source_root,
        output_dir=args.output,
        pdftotext=args.pdftotext,
        pdftoppm=args.pdftoppm,
        pdfinfo=args.pdfinfo,
        tesseract=args.tesseract,
        config=BuildConfig(ocr_dpi=args.ocr_dpi),
    )
    print(
        json.dumps(
            {
                "index_build_id": manifest["index_build_id"],
                "output": str(args.output),
                "documents": manifest["document_count"],
                "pages": manifest["page_count"],
                "chunks": manifest["chunk_count"],
                "page_statistics": manifest["page_statistics"],
                "empty_pages": len(manifest["empty_pages"]),
                "suspicious_pages": len(manifest["suspicious_pages"]),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
