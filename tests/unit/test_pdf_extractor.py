"""Unit tests for Prompt 8 PDF text and page extraction.

All PDF fixtures are synthetic and generated dynamically inside pytest tmp_path.
Synthetic content is NEVER represented as real regulatory records.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pypdf
import pytest

from ingestion.pdf_extractor import (
    DocumentExtractionStatus,
    PageExtractionStatus,
    PdfExtractionConfig,
    PdfExtractionRequest,
    extract_pdf_batch,
    extract_pdf_pages,
)
from ingestion.validators import compute_sha256


def _escape_pdf_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _build_synthetic_pdf(path: Path, page_texts: list[Optional[str]]) -> Path:
    """Build a minimal valid multi-page PDF 1.4 with optional text per page.

    Pass None for a blank (image-only/empty-text) page.
    """
    objects: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog_id = add_obj(b"")  # placeholder
    pages_id = add_obj(b"")  # placeholder
    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    page_ids: list[int] = []
    for text in page_texts:
        if text is None:
            content_bytes = b""
        else:
            escaped = _escape_pdf_text(text).encode("latin-1")
            content_bytes = b"BT /F1 12 Tf 72 720 Td (" + escaped + b") Tj ET"
        stream_id = add_obj(
            f"<< /Length {len(content_bytes)} >>\nstream\n".encode("ascii")
            + content_bytes
            + b"\nendstream"
        )
        page_id = add_obj(
            (
                f"<< /Type /Page /Parent {pages_id} 0 R "
                f"/MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 {font_id} 0 R >> >> "
                f"/Contents {stream_id} 0 R >>"
            ).encode("ascii")
        )
        page_ids.append(page_id)

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")
    objects[pages_id - 1] = (
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    )

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for idx, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")

    xref_offset = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))

    out.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    path.write_bytes(bytes(out))
    return path


def test_extracts_multipage_text_pdf_with_provenance(tmp_path: Path) -> None:
    pdf_path = _build_synthetic_pdf(
        tmp_path / "synthetic_notice.pdf",
        [
            "Synthetic Unit Test Page One - public document discovery fixture.",
            "Synthetic Unit Test Page Two - batch reference example only.",
        ],
    )
    expected_hash = compute_sha256(pdf_path)

    result = extract_pdf_pages(
        pdf_path,
        document_id="doc_test_source_123456",
        source_id="test_source",
        source_url="https://example.org/synthetic_notice.pdf",
        is_synthetic=True,
    )

    assert result.extraction_status == DocumentExtractionStatus.EXTRACTED.value
    assert result.document_id == "doc_test_source_123456"
    assert result.source_id == "test_source"
    assert result.source_url == "https://example.org/synthetic_notice.pdf"
    assert result.original_filename == "synthetic_notice.pdf"
    assert result.sha256_hash == expected_hash
    assert result.page_count == 2
    assert result.extracted_pages == 2
    assert result.empty_pages == 0
    assert result.near_empty_pages == 0
    assert result.error_pages == 0
    assert result.content_origin == "machine_extracted_text"
    assert result.parser_name == "pypdf"
    assert result.parser_version == pypdf.__version__
    assert result.is_synthetic is True

    assert [p.page_number for p in result.pages] == [1, 2]
    assert result.pages[0].page_id == "doc_test_source_123456_p0001"
    assert result.pages[1].page_id == "doc_test_source_123456_p0002"
    assert "Page One" in result.pages[0].extracted_text
    assert "Page Two" in result.pages[1].extracted_text
    assert all(p.content_origin == "machine_extracted_text" for p in result.pages)
    # Original PDF untouched.
    assert compute_sha256(pdf_path) == expected_hash


def test_empty_and_near_empty_pages_marked_ocr_pending_without_fabricating_text(
    tmp_path: Path,
) -> None:
    pdf_path = _build_synthetic_pdf(
        tmp_path / "scanned_like.pdf",
        [None, "Hi"],
    )
    result = extract_pdf_pages(
        pdf_path,
        document_id="doc_scan_test",
        is_synthetic=True,
        config=PdfExtractionConfig(near_empty_char_threshold=20),
    )

    assert result.extraction_status == DocumentExtractionStatus.OCR_PENDING.value
    assert result.empty_pages == 1
    assert result.near_empty_pages == 1
    assert result.extracted_pages == 0
    assert result.pages[0].extraction_status == PageExtractionStatus.EMPTY.value
    assert result.pages[0].extracted_text == ""
    assert result.pages[1].extraction_status == PageExtractionStatus.NEAR_EMPTY.value
    assert result.pages[1].page_number == 2


def test_mixed_text_and_empty_page_marked_partial(tmp_path: Path) -> None:
    pdf_path = _build_synthetic_pdf(
        tmp_path / "mixed.pdf",
        [
            "Synthetic text content that exceeds the near-empty threshold cleanly.",
            None,
        ],
    )
    result = extract_pdf_pages(pdf_path, is_synthetic=True)

    assert result.extraction_status == DocumentExtractionStatus.PARTIAL.value
    assert result.extracted_pages == 1
    assert result.empty_pages == 1
    assert result.pages[0].extraction_status == PageExtractionStatus.EXTRACTED.value
    assert result.pages[1].extraction_status == PageExtractionStatus.EMPTY.value


def test_encrypted_pdf_handled_safely_without_crashing(tmp_path: Path) -> None:
    plain = _build_synthetic_pdf(
        tmp_path / "plain.pdf",
        ["Synthetic protected content fixture for encryption test."],
    )
    encrypted = tmp_path / "encrypted.pdf"
    writer = pypdf.PdfWriter(clone_from=str(plain))
    writer.encrypt("unit-test-only-pw")
    with encrypted.open("wb") as handle:
        writer.write(handle)

    result = extract_pdf_pages(encrypted, is_synthetic=True)
    assert result.extraction_status == DocumentExtractionStatus.ENCRYPTED.value
    assert result.sha256_hash == compute_sha256(encrypted)
    assert result.pages == ()


def test_corrupted_empty_missing_and_spoofed_pdfs_handled_safely(tmp_path: Path) -> None:
    spoofed = tmp_path / "spoofed.pdf"
    spoofed.write_text("not a pdf at all", encoding="utf-8")

    corrupted = tmp_path / "corrupt.pdf"
    corrupted.write_bytes(b"%PDF-1.4\n1 0 obj << broken garbage bytes")

    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")

    missing = tmp_path / "missing.pdf"

    assert extract_pdf_pages(spoofed).extraction_status == DocumentExtractionStatus.CORRUPTED.value
    assert extract_pdf_pages(corrupted).extraction_status == DocumentExtractionStatus.CORRUPTED.value
    assert extract_pdf_pages(empty).extraction_status == DocumentExtractionStatus.CORRUPTED.value
    assert extract_pdf_pages(missing).extraction_status == DocumentExtractionStatus.FAILED.value


def test_respects_max_file_size_and_max_pages_and_char_cap(tmp_path: Path) -> None:
    pdf_path = _build_synthetic_pdf(
        tmp_path / "three_pages.pdf",
        [
            "Synthetic page one text content exceeding threshold easily.",
            "Synthetic page two text content exceeding threshold easily.",
            "Synthetic page three text content exceeding threshold easily.",
        ],
    )

    over_size = extract_pdf_pages(
        pdf_path,
        config=PdfExtractionConfig(max_file_size_bytes=10),
    )
    assert over_size.extraction_status == DocumentExtractionStatus.SKIPPED_LIMIT_EXCEEDED.value
    assert over_size.sha256_hash is None

    over_pages = extract_pdf_pages(
        pdf_path,
        config=PdfExtractionConfig(max_pages=2),
    )
    assert over_pages.extraction_status == DocumentExtractionStatus.SKIPPED_LIMIT_EXCEEDED.value
    assert over_pages.page_count == 3
    assert over_pages.pages == ()

    capped = extract_pdf_pages(
        pdf_path,
        config=PdfExtractionConfig(max_chars_per_page=15, near_empty_char_threshold=5),
    )
    assert capped.extraction_status == DocumentExtractionStatus.EXTRACTED.value
    assert capped.pages[0].truncated is True
    assert len(capped.pages[0].extracted_text) == 15


def test_batch_continues_after_error_and_handles_single_page_exception(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    good_pdf = _build_synthetic_pdf(
        tmp_path / "good.pdf",
        ["Synthetic valid page content for batch continuation test."],
    )
    bad_pdf = tmp_path / "bad.pdf"
    bad_pdf.write_text("not a pdf", encoding="utf-8")

    results = extract_pdf_batch(
        [
            PdfExtractionRequest(pdf_path=bad_pdf, is_synthetic=True),
            PdfExtractionRequest(pdf_path=good_pdf, document_id="doc_good", is_synthetic=True),
        ]
    )
    assert results[0].extraction_status == DocumentExtractionStatus.CORRUPTED.value
    assert results[1].extraction_status == DocumentExtractionStatus.EXTRACTED.value

    # Simulate a per-page exception on page 1 only; page 2 still extracts.
    two_page = _build_synthetic_pdf(
        tmp_path / "page_err.pdf",
        [
            "Synthetic page one content that will raise.",
            "Synthetic page two content that extracts successfully.",
        ],
    )
    real_extract = pypdf.PageObject.extract_text
    calls = {"n": 0}

    def _flaky_extract(self, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("Simulated page stream error")
        return real_extract(self, *args, **kwargs)

    monkeypatch.setattr(pypdf.PageObject, "extract_text", _flaky_extract)
    partial = extract_pdf_pages(two_page, is_synthetic=True)
    assert partial.extraction_status == DocumentExtractionStatus.PARTIAL.value
    assert partial.error_pages == 1
    assert partial.extracted_pages == 1
    assert partial.pages[0].extraction_status == PageExtractionStatus.ERROR.value
    assert "Simulated page stream error" in (partial.pages[0].error_detail or "")
    assert partial.pages[1].extraction_status == PageExtractionStatus.EXTRACTED.value


def test_config_rejects_non_positive_limits() -> None:
    with pytest.raises(ValueError):
        PdfExtractionConfig(max_pages=0)
    with pytest.raises(ValueError):
        PdfExtractionConfig(max_file_size_bytes=-1)
    with pytest.raises(ValueError):
        PdfExtractionConfig(near_empty_char_threshold=0)
    with pytest.raises(ValueError):
        PdfExtractionConfig(max_chars_per_page=0)


def test_exact_size_and_page_count_limits_are_allowed(tmp_path: Path) -> None:
    pdf_path = _build_synthetic_pdf(
        tmp_path / "exact_bounds.pdf",
        [
            "Synthetic page one content for exact boundary check.",
            "Synthetic page two content for exact boundary check.",
        ],
    )
    exact_size = pdf_path.stat().st_size
    result = extract_pdf_pages(
        pdf_path,
        is_synthetic=True,
        config=PdfExtractionConfig(max_file_size_bytes=exact_size, max_pages=2),
    )
    assert result.extraction_status == DocumentExtractionStatus.EXTRACTED.value
    assert result.page_count == 2
    assert result.file_size_bytes == exact_size


def test_zero_page_pdf_marked_corrupted(tmp_path: Path) -> None:
    zero_page = tmp_path / "zero_pages.pdf"
    writer = pypdf.PdfWriter()
    with zero_page.open("wb") as handle:
        writer.write(handle)

    result = extract_pdf_pages(zero_page, is_synthetic=True)
    assert result.extraction_status == DocumentExtractionStatus.CORRUPTED.value
    assert result.page_count == 0
    assert result.pages == ()


def test_all_pages_failing_extraction_returns_failed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf_path = _build_synthetic_pdf(
        tmp_path / "all_fail.pdf",
        ["Synthetic page one text.", "Synthetic page two text."],
    )

    def _always_fail(self, *args, **kwargs):
        raise RuntimeError("Simulated total page error")

    monkeypatch.setattr(pypdf.PageObject, "extract_text", _always_fail)
    result = extract_pdf_pages(pdf_path, is_synthetic=True)
    assert result.extraction_status == DocumentExtractionStatus.FAILED.value
    assert result.error_pages == 2
    assert result.extracted_pages == 0
    assert all(p.extraction_status == PageExtractionStatus.ERROR.value for p in result.pages)


def test_whitespace_only_page_stays_empty_and_not_truncated(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf_path = _build_synthetic_pdf(tmp_path / "ws_page.pdf", [None])
    monkeypatch.setattr(pypdf.PageObject, "extract_text", lambda self, *a, **kw: "   \n\t  " * 20)

    result = extract_pdf_pages(
        pdf_path,
        is_synthetic=True,
        config=PdfExtractionConfig(max_chars_per_page=10, near_empty_char_threshold=5),
    )
    assert result.extraction_status == DocumentExtractionStatus.OCR_PENDING.value
    assert result.empty_pages == 1
    assert result.pages[0].extraction_status == PageExtractionStatus.EMPTY.value
    assert result.pages[0].extracted_text == ""
    assert result.pages[0].char_count == 0
    assert result.pages[0].truncated is False


def test_oserror_during_stat_and_sha256_returns_failed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf_path = _build_synthetic_pdf(tmp_path / "io_err.pdf", ["Synthetic page content."])

    orig_stat = Path.stat

    def _selective_stat(self, *args, **kwargs):
        if self == pdf_path:
            # Allow exists()/is_file() checks to pass, then raise on extract's stat call.
            calls["n"] += 1
            if calls["n"] >= 3:
                raise OSError("Simulated stat failure")
        return orig_stat(self, *args, **kwargs)

    calls = {"n": 0}
    monkeypatch.setattr(Path, "stat", _selective_stat)
    stat_res = extract_pdf_pages(pdf_path, is_synthetic=True)
    assert stat_res.extraction_status == DocumentExtractionStatus.FAILED.value
    assert "stat" in (stat_res.error_detail or "").lower()

    monkeypatch.setattr(Path, "stat", orig_stat)

    def _hash_fail(path: Path, *args, **kwargs):
        raise OSError("Simulated hash read failure")

    monkeypatch.setattr("ingestion.pdf_extractor.compute_sha256", _hash_fail)
    hash_res = extract_pdf_pages(pdf_path, is_synthetic=True)
    assert hash_res.extraction_status == DocumentExtractionStatus.FAILED.value
    assert hash_res.sha256_hash is None
    assert "sha-256" in (hash_res.error_detail or "").lower()


def test_encryption_check_exception_returns_corrupted_without_decryption(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf_path = _build_synthetic_pdf(tmp_path / "enc_err.pdf", ["Synthetic page content."])

    class _BadEncryptionReader:
        @property
        def is_encrypted(self) -> bool:
            raise pypdf.errors.PdfReadError("Simulated corrupt encryption trailer")

    monkeypatch.setattr(pypdf, "PdfReader", lambda *a, **kw: _BadEncryptionReader())
    result = extract_pdf_pages(pdf_path, is_synthetic=True)
    assert result.extraction_status == DocumentExtractionStatus.CORRUPTED.value
    assert "encryption" in (result.error_detail or "").lower()
    assert result.pages == ()


def test_page_iteration_failure_before_first_page_and_after_extracted_page(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf_path = _build_synthetic_pdf(
        tmp_path / "iter_err.pdf",
        [
            "Synthetic page one content exceeding threshold cleanly.",
            "Synthetic page two content exceeding threshold cleanly.",
        ],
    )
    real_reader = pypdf.PdfReader(str(pdf_path))
    real_page_one = real_reader.pages[0]

    class _FailImmediatelyPages:
        def __len__(self) -> int:
            return 2

        def __iter__(self):
            raise pypdf.errors.PdfReadError("Broken page tree root")

    class _FailImmediatelyReader:
        is_encrypted = False
        pages = _FailImmediatelyPages()

    monkeypatch.setattr(pypdf, "PdfReader", lambda *a, **kw: _FailImmediatelyReader())
    before_res = extract_pdf_pages(pdf_path, is_synthetic=True)
    assert before_res.extraction_status == DocumentExtractionStatus.CORRUPTED.value
    assert before_res.pages == ()
    assert "iteration" in (before_res.error_detail or "").lower()

    class _FailAfterOnePages:
        def __len__(self) -> int:
            return 2

        def __iter__(self):
            yield real_page_one
            raise pypdf.errors.PdfReadError("Broken indirect page 2 reference")

    class _FailAfterOneReader:
        is_encrypted = False
        pages = _FailAfterOnePages()

    monkeypatch.setattr(pypdf, "PdfReader", lambda *a, **kw: _FailAfterOneReader())
    after_res = extract_pdf_pages(pdf_path, document_id="doc_iter", is_synthetic=True)
    assert after_res.extraction_status == DocumentExtractionStatus.PARTIAL.value
    assert after_res.extracted_pages == 1
    assert len(after_res.pages) == 1
    assert after_res.pages[0].page_number == 1
    assert "Page one" in after_res.pages[0].extracted_text or "page one" in after_res.pages[0].extracted_text.lower()
    assert "interrupted" in (after_res.error_detail or "").lower()
