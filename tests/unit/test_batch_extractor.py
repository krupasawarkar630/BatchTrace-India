"""Unit tests for Prompt 8B medicine batch-level PDF table extraction.

Uses dynamically generated synthetic table PDFs inside pytest tmp_path only.
Synthetic data is NEVER represented as real regulatory drug-alert findings.
"""

from __future__ import annotations

from pathlib import Path

import pdfplumber
import pypdf
import pytest

from ingestion.batch_extractor import (
    BatchDocumentStatus,
    BatchExtractionConfig,
    BatchRecordStatus,
    _detect_header_map,
    batch_record_to_bronze_dict,
    extract_batch_records,
    normalize_batch_number,
)
from ingestion.validators import compute_sha256


def _escape_pdf_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _build_table_pdf(
    path: Path,
    pages_rows: list[list[list[str]]],
    col_widths: list[int],
    *,
    row_height: int = 28,
) -> Path:
    """Build a valid multi-page PDF 1.4 containing real ruled grid tables.

    Cells containing '\\n' render as multi-line wrapped text inside the cell.
    """
    objects: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog_id = add_obj(b"")
    pages_id = add_obj(b"")
    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    page_width = max(612, sum(col_widths) + 60)
    page_height = 792
    x_start = 30
    y_top = 750

    page_ids: list[int] = []
    for rows in pages_rows:
        cmds: list[bytes] = []
        if rows:
            total_w = sum(col_widths)
            # Compute dynamic row heights for wrapped lines.
            heights = [
                max(row_height, 14 * max(1, *(len(c.split("\n")) for c in row)) + 8)
                for row in rows
            ]
            y_positions = [y_top]
            for h in heights:
                y_positions.append(y_positions[-1] - h)
            y_bottom = y_positions[-1]

            cmds.append(b"0.5 w")
            # Horizontal rules
            for y in y_positions:
                cmds.append(f"{x_start} {y} m {x_start + total_w} {y} l S".encode("ascii"))
            # Vertical rules
            x = x_start
            cmds.append(f"{x} {y_top} m {x} {y_bottom} l S".encode("ascii"))
            for w in col_widths:
                x += w
                cmds.append(f"{x} {y_top} m {x} {y_bottom} l S".encode("ascii"))

            # Cell text
            for r_idx, row in enumerate(rows):
                x = x_start
                row_y_top = y_positions[r_idx]
                for c_idx, cell in enumerate(row):
                    lines = cell.split("\n") if cell else []
                    for l_idx, line in enumerate(lines):
                        if line.strip():
                            tx = x + 3
                            ty = row_y_top - 12 - (l_idx * 10)
                            esc = _escape_pdf_text(line).encode("latin-1")
                            cmds.append(
                                f"BT /F1 8 Tf {tx} {ty} Td (".encode("ascii")
                                + esc
                                + b") Tj ET"
                            )
                    x += col_widths[c_idx]

        content = b"\n".join(cmds)
        stream_id = add_obj(
            f"<< /Length {len(content)} >>\nstream\n".encode("ascii")
            + content
            + b"\nendstream"
        )
        page_id = add_obj(
            (
                f"<< /Type /Page /Parent {pages_id} 0 R "
                f"/MediaBox [0 0 {page_width} {page_height}] "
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
    offsets = [0]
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


_HEADERS = [
    "Sl No",
    "Product Name",
    "Batch No",
    "Mfg Date",
    "Exp Date",
    "Manufacturer",
    "Reason for Failure",
    "Reporting Lab",
]
_WIDTHS = [40, 125, 85, 65, 65, 130, 130, 95]


def test_normalize_batch_number_preserves_original_and_rejects_placeholders() -> None:
    assert normalize_batch_number("AB-12 34/c") == "AB1234C"
    assert normalize_batch_number("00123-X") == "00123X"
    assert normalize_batch_number("N/A") is None
    assert normalize_batch_number("NIL") is None
    assert normalize_batch_number("---") is None
    assert normalize_batch_number("") is None
    assert normalize_batch_number(None) is None


def test_extracts_wrapped_cross_page_and_shared_batch_numbers(tmp_path: Path) -> None:
    page1 = [
        _HEADERS,
        [
            "1",
            "Synthetic Tablet A\n500mg",
            "SYN-001",
            "01/2026",
            "12/2027",
            "Example Pharma One",
            "Assay",
            "Test Lab One",
        ],
        [
            "2",
            "Synthetic Syrup B",
            "SHARED-99",
            "02/2026",
            "01/2028",
            "Example Pharma Two",
            "Dissolution",
            "Test Lab Two",
        ],
    ]
    # Page 2 starts with continuation row for Sl No 2, plus a different manufacturer sharing SHARED-99!
    page2 = [
        [
            "",
            "100ml Bottle",
            "",
            "",
            "",
            "Industrial Area Unit 2",
            "Test Not Passed",
            "",
        ],
        [
            "3",
            "Synthetic Capsule C",
            "SHARED-99",
            "03/2026",
            "02/2028",
            "Completely Different Mfg",
            "Sterility",
            "Test Lab Three",
        ],
    ]
    pdf_path = _build_table_pdf(tmp_path / "synthetic_alert.pdf", [page1, page2], _WIDTHS)
    expected_hash = compute_sha256(pdf_path)

    result = extract_batch_records(
        pdf_path,
        document_id="doc_test_source_001",
        source_id="test_source",
        source_url="https://example.org/synthetic_alert.pdf",
        alert_month="2026-12",
        list_type="SYNTHETIC_NSQ_FIXTURE",
        is_synthetic=True,
    )

    assert result.extraction_status == BatchDocumentStatus.EXTRACTED.value
    assert result.sha256_hash == expected_hash
    assert result.parser_name == "pdfplumber"
    assert result.parser_version == pdfplumber.__version__
    assert result.content_origin == "machine_extracted_table"
    assert result.accepted_rows == 3
    assert result.quarantined_rows == 0
    assert result.rejected_rows == 0
    assert result.merged_continuations == 1
    assert result.extracted_rows == (
        result.accepted_rows + result.quarantined_rows + result.rejected_rows + result.merged_continuations
    )
    assert result.is_synthetic is True

    # Row 1: wrapped cell preserved and normalized batch distinct from original
    r1 = result.accepted_records[0]
    assert r1.product_name == "Synthetic Tablet A 500mg"
    assert r1.batch_number_original == "SYN-001"
    assert r1.batch_number_normalized == "SYN001"
    assert r1.page_number == 1
    assert r1.continued_on_pages == ()
    assert r1.alert_month == "2026-12"
    assert r1.list_type == "SYNTHETIC_NSQ_FIXTURE"
    assert "Synthetic Tablet A" in r1.raw_row_text

    # Row 2: cross-page continuation merged cleanly without losing start page 1
    r2 = result.accepted_records[1]
    assert r2.page_number == 1
    assert r2.continued_on_pages == (2,)
    assert "100ml Bottle" in (r2.product_name or "")
    assert "Industrial Area Unit 2" in (r2.manufacturer or "")
    assert "Test Not Passed" in (r2.failure_reason or "")
    assert r2.batch_number_normalized == "SHARED99"
    assert "||" in r2.raw_row_text

    # Row 3: same batch number from different manufacturer gets distinct record ID
    r3 = result.accepted_records[2]
    assert r3.batch_number_normalized == "SHARED99"
    assert r3.manufacturer == "Completely Different Mfg"
    assert r3.page_number == 2
    assert r3.batch_record_id != r2.batch_record_id

    # Original PDF remains untouched.
    assert compute_sha256(pdf_path) == expected_hash

    # Bronze JSONL serializer keeps provenance & page linkage intact.
    bronze_row = batch_record_to_bronze_dict(
        r2,
        source_id="test_source",
        source_filename="synthetic_alert.pdf",
        content_hash=expected_hash,
    )
    assert bronze_row["document_id"] == "doc_test_source_001"
    assert bronze_row["page_number"] == 1
    assert bronze_row["continued_on_pages"] == [2]
    assert bronze_row["content_hash"] == expected_hash
    assert bronze_row["is_synthetic"] is True


def test_quarantines_ambiguous_incomplete_and_unknown_header_rows(tmp_path: Path) -> None:
    page = [
        _HEADERS,
        ["1", "Synthetic Drug Valid", "VAL-10", "01/2026", "01/2028", "Valid Mfg", "Assay", "Lab A"],
        ["2", "Synthetic Drug NoBatch", "N/A", "01/2026", "01/2028", "Some Mfg", "Assay", "Lab A"],
        ["3", "", "NO-PROD-1", "01/2026", "01/2028", "Some Mfg", "Assay", "Lab A"],
        ["4", "Synthetic Drug NoMfg", "NO-MFG-1", "01/2026", "01/2028", "", "Assay", "Lab A"],
        ["", "", "", "", "", "", "", ""],  # empty row -> rejected
    ]
    pdf_path = _build_table_pdf(tmp_path / "ambiguous.pdf", [page], _WIDTHS)
    result = extract_batch_records(pdf_path, document_id="doc_amb", is_synthetic=True)

    assert result.extraction_status == BatchDocumentStatus.PARTIAL.value
    assert result.accepted_rows == 1
    assert result.quarantined_rows == 3
    assert result.rejected_rows == 1
    assert result.extracted_rows == 5
    reasons = [r.quarantine_reason or "" for r in result.quarantined_records]
    assert any("batch_number" in r for r in reasons)
    assert any("product_name" in r for r in reasons)
    assert any("manufacturer" in r for r in reasons)
    assert all(r.extraction_status == BatchRecordStatus.QUARANTINED.value for r in result.quarantined_records)

    # Unrecognized header table -> rows quarantined without guessing columns.
    unknown_pdf = _build_table_pdf(
        tmp_path / "unknown_header.pdf",
        [[["Col X", "Col Y"], ["foo", "bar"]]],
        [150, 150],
    )
    unknown_res = extract_batch_records(unknown_pdf, is_synthetic=True)
    assert unknown_res.accepted_rows == 0
    assert unknown_res.quarantined_rows == 2
    assert "Unrecognized table header" in (unknown_res.quarantined_records[0].quarantine_reason or "")


def test_no_tables_encrypted_corrupted_missing_and_limits(tmp_path: Path) -> None:
    blank_pdf = _build_table_pdf(tmp_path / "no_tables.pdf", [[]], _WIDTHS)
    no_tbl = extract_batch_records(blank_pdf, is_synthetic=True)
    assert no_tbl.extraction_status == BatchDocumentStatus.NO_TABLES_FOUND.value
    assert no_tbl.accepted_rows == 0

    encrypted = tmp_path / "encrypted.pdf"
    writer = pypdf.PdfWriter(clone_from=str(blank_pdf))
    writer.encrypt("unit-test-only-pw")
    with encrypted.open("wb") as handle:
        writer.write(handle)
    enc_res = extract_batch_records(encrypted, is_synthetic=True)
    assert enc_res.extraction_status == BatchDocumentStatus.ENCRYPTED.value

    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_text("not a pdf", encoding="utf-8")
    assert extract_batch_records(corrupt).extraction_status == BatchDocumentStatus.CORRUPTED.value

    assert extract_batch_records(tmp_path / "missing.pdf").extraction_status == BatchDocumentStatus.FAILED.value

    over_size = extract_batch_records(
        blank_pdf,
        config=BatchExtractionConfig(max_file_size_bytes=10),
    )
    assert over_size.extraction_status == BatchDocumentStatus.SKIPPED_LIMIT_EXCEEDED.value

    two_page = _build_table_pdf(tmp_path / "two_page.pdf", [[], []], _WIDTHS)
    over_pages = extract_batch_records(
        two_page,
        config=BatchExtractionConfig(max_pages=1),
    )
    assert over_pages.extraction_status == BatchDocumentStatus.SKIPPED_LIMIT_EXCEEDED.value
    assert over_pages.page_count == 2


def test_config_rejects_non_positive_limits() -> None:
    with pytest.raises(ValueError):
        BatchExtractionConfig(max_file_size_bytes=0)
    with pytest.raises(ValueError):
        BatchExtractionConfig(max_pages=0)
    with pytest.raises(ValueError):
        BatchExtractionConfig(max_tables_per_page=0)
    with pytest.raises(ValueError):
        BatchExtractionConfig(max_rows_per_table=0)


def test_header_detection_avoids_false_substrings_and_detects_duplicates() -> None:
    # Unrelated words containing 'sl', 'lab', 'exp' must NOT match.
    mapping, dup_err = _detect_header_map(
        ["Capsule", "Label Claim", "Dissolution", "Expiry Note"]
    )
    assert mapping is None
    assert dup_err is None

    # Ordinary prose/data row mentioning product/batch/manufacturer is NOT a header.
    prose_map, prose_err = _detect_header_map(
        [
            "1",
            "This product failed assay in batch ABC123 by Example Manufacturer",
            "01/2026",
            "More details",
        ]
    )
    assert prose_map is None
    assert prose_err is None

    # Reordered legitimate headers with optional columns omitted.
    reordered, reordered_err = _detect_header_map(
        ["Manufacturer", "Batch Number", "Name of Drug"]
    )
    assert reordered_err is None
    assert reordered == {
        "manufacturer": 0,
        "batch_number_original": 1,
        "product_name": 2,
    }

    # Duplicate semantic headers must be flagged as ambiguous.
    dup_map, dup_reason = _detect_header_map(
        ["Product Name", "Batch No", "Lot No", "Manufacturer"]
    )
    assert dup_map is None
    assert dup_reason is not None
    assert "batch_number_original" in dup_reason


def test_duplicate_header_table_and_missing_optional_columns(tmp_path: Path) -> None:
    dup_pdf = _build_table_pdf(
        tmp_path / "dup_header.pdf",
        [[["Product Name", "Batch No", "Lot No", "Manufacturer"], ["Drug A", "B1", "L1", "Mfg A"]]],
        [120, 90, 90, 120],
    )
    dup_res = extract_batch_records(dup_pdf, is_synthetic=True)
    assert dup_res.extraction_status == BatchDocumentStatus.PARTIAL.value
    assert dup_res.accepted_rows == 0
    assert dup_res.quarantined_rows == 2
    assert all("duplicate header" in (r.quarantine_reason or "").lower() for r in dup_res.quarantined_records)

    # Reordered minimal table (missing optional mfg/exp/reason/lab columns).
    minimal_pdf = _build_table_pdf(
        tmp_path / "minimal_cols.pdf",
        [[["Manufacturer", "Batch No", "Product Name"], ["Mfg Minimal", "MIN-01", "Drug Minimal"]]],
        [140, 100, 140],
    )
    min_res = extract_batch_records(minimal_pdf, is_synthetic=True)
    assert min_res.extraction_status == BatchDocumentStatus.EXTRACTED.value
    assert min_res.accepted_rows == 1
    rec = min_res.accepted_records[0]
    assert rec.product_name == "Drug Minimal"
    assert rec.batch_number_original == "MIN-01"
    assert rec.batch_number_normalized == "MIN01"
    assert rec.manufacturer == "Mfg Minimal"
    assert rec.manufacturing_date is None
    assert rec.expiry_date is None
    assert rec.failure_reason is None
    assert rec.reporting_lab is None


def test_orphan_and_conflicting_date_continuations_are_quarantined(tmp_path: Path) -> None:
    # Orphan continuation row immediately after header (no preceding record).
    orphan_pdf = _build_table_pdf(
        tmp_path / "orphan.pdf",
        [
            [
                _HEADERS,
                ["", "Continued Text", "", "", "", "Orphan Mfg", "", ""],
                ["1", "Valid Drug", "VAL-1", "01/2026", "01/2028", "Valid Mfg", "Assay", "Lab"],
            ]
        ],
        _WIDTHS,
    )
    orphan_res = extract_batch_records(orphan_pdf, is_synthetic=True)
    assert orphan_res.extraction_status == BatchDocumentStatus.PARTIAL.value
    assert orphan_res.accepted_rows == 1
    assert orphan_res.quarantined_rows == 1
    assert "orphan" in (orphan_res.quarantined_records[0].quarantine_reason or "").lower()

    # Conflicting manufacturing_date on continuation row must quarantine, not overwrite.
    conflict_pdf = _build_table_pdf(
        tmp_path / "conflict_dates.pdf",
        [
            [
                _HEADERS,
                ["1", "Valid Drug", "VAL-1", "01/2026", "01/2028", "Valid Mfg", "Assay", "Lab"],
                ["", "Extra Detail", "", "09/2026", "", "Second Addr", "", ""],
            ]
        ],
        _WIDTHS,
    )
    conflict_res = extract_batch_records(conflict_pdf, is_synthetic=True)
    assert conflict_res.extraction_status == BatchDocumentStatus.PARTIAL.value
    assert conflict_res.accepted_rows == 1
    assert conflict_res.quarantined_rows == 1
    assert conflict_res.accepted_records[0].manufacturing_date == "01/2026"
    assert "conflicting date" in (conflict_res.quarantined_records[0].quarantine_reason or "").lower()


def test_no_serial_column_does_not_merge_missing_batch_and_same_header_resets_state(
    tmp_path: Path,
) -> None:
    # No serial_no column: row 2 missing batch_no must QUARANTINE, never merge into row 1.
    no_serial_pdf = _build_table_pdf(
        tmp_path / "no_serial.pdf",
        [
            [
                ["Product Name", "Batch No", "Manufacturer"],
                ["Drug One", "B-001", "Mfg One"],
                ["Drug Two Unrelated", "", "Mfg Two"],
            ]
        ],
        [150, 100, 150],
    )
    no_serial_res = extract_batch_records(no_serial_pdf, is_synthetic=True)
    assert no_serial_res.extraction_status == BatchDocumentStatus.PARTIAL.value
    assert no_serial_res.accepted_rows == 1
    assert no_serial_res.quarantined_rows == 1
    assert no_serial_res.merged_continuations == 0
    assert no_serial_res.accepted_records[0].product_name == "Drug One"
    assert no_serial_res.quarantined_records[0].product_name == "Drug Two Unrelated"

    # Page 2 repeats the EXACT same header -> new table boundary, must NOT merge into page 1 row 1.
    same_header_pdf = _build_table_pdf(
        tmp_path / "same_header_p2.pdf",
        [
            [
                _HEADERS,
                ["1", "Drug Page One", "P1-01", "01/2026", "01/2028", "Mfg One", "Assay", "Lab"],
            ],
            [
                _HEADERS,
                ["", "Orphan On Table Two", "", "", "", "Mfg Two", "", ""],
            ],
        ],
        _WIDTHS,
    )
    sh_res = extract_batch_records(same_header_pdf, is_synthetic=True)
    assert sh_res.extraction_status == BatchDocumentStatus.PARTIAL.value
    assert sh_res.accepted_rows == 1
    assert sh_res.quarantined_rows == 1
    assert sh_res.merged_continuations == 0
    assert sh_res.accepted_records[0].continued_on_pages == ()
    assert "orphan" in (sh_res.quarantined_records[0].quarantine_reason or "").lower()


def test_table_and_row_truncation_and_empty_or_header_only_tables(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf_path = _build_table_pdf(
        tmp_path / "trunc.pdf",
        [
            [
                _HEADERS,
                ["1", "Drug A", "A-1", "01/2026", "01/2028", "Mfg A", "Assay", "Lab"],
                ["2", "Drug B", "B-2", "01/2026", "01/2028", "Mfg B", "Assay", "Lab"],
            ]
        ],
        _WIDTHS,
    )

    # max_rows_per_table truncates row 2 -> must report PARTIAL, not EXTRACTED.
    row_trunc = extract_batch_records(
        pdf_path,
        is_synthetic=True,
        config=BatchExtractionConfig(max_rows_per_table=2),
    )
    assert row_trunc.extraction_status == BatchDocumentStatus.PARTIAL.value
    assert row_trunc.accepted_rows == 1
    assert "exceeded" in (row_trunc.page_counts[0].error_detail or "").lower()

    # max_tables_per_page truncates second table -> must report PARTIAL.
    real_table = [
        _HEADERS,
        ["1", "Drug A", "A-1", "01/2026", "01/2028", "Mfg A", "Assay", "Lab"],
    ]

    class _FakePage:
        def extract_tables(self):
            return [real_table, real_table]

    class _FakePdf:
        pages = [_FakePage()]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

    monkeypatch.setattr(pdfplumber, "open", lambda *a, **kw: _FakePdf())
    tbl_trunc = extract_batch_records(
        pdf_path,
        is_synthetic=True,
        config=BatchExtractionConfig(max_tables_per_page=1),
    )
    assert tbl_trunc.extraction_status == BatchDocumentStatus.PARTIAL.value
    assert "processed first 1" in (tbl_trunc.page_counts[0].error_detail or "").lower()

    # All-empty-row and header-only tables must NOT report EXTRACTED.
    monkeypatch.undo()
    empty_rows_pdf = _build_table_pdf(
        tmp_path / "all_empty.pdf",
        [[["", "", ""], ["", "", ""]]],
        [100, 100, 100],
    )
    empty_res = extract_batch_records(empty_rows_pdf, is_synthetic=True)
    assert empty_res.extraction_status == BatchDocumentStatus.PARTIAL.value
    assert empty_res.accepted_rows == 0
    assert empty_res.rejected_rows == 2

    header_only_pdf = _build_table_pdf(tmp_path / "header_only.pdf", [[_HEADERS]], _WIDTHS)
    ho_res = extract_batch_records(header_only_pdf, is_synthetic=True)
    assert ho_res.extraction_status == BatchDocumentStatus.PARTIAL.value
    assert ho_res.accepted_rows == 0


def test_pdf_password_incorrect_zero_page_oserror_and_iteration_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf_path = _build_table_pdf(
        tmp_path / "sample.pdf",
        [[_HEADERS, ["1", "Drug A", "A-1", "01/2026", "01/2028", "Mfg A", "Assay", "Lab"]]],
        _WIDTHS,
    )

    # Exact file-size and page-count boundary equality allowed.
    exact_size = pdf_path.stat().st_size
    ok_res = extract_batch_records(
        pdf_path,
        is_synthetic=True,
        config=BatchExtractionConfig(max_file_size_bytes=exact_size, max_pages=1),
    )
    assert ok_res.extraction_status == BatchDocumentStatus.EXTRACTED.value

    # Zero-page PDF -> CORRUPTED.
    zero_page = tmp_path / "zero.pdf"
    writer = pypdf.PdfWriter()
    with zero_page.open("wb") as handle:
        writer.write(handle)
    zero_res = extract_batch_records(zero_page, is_synthetic=True)
    assert zero_res.extraction_status == BatchDocumentStatus.CORRUPTED.value
    assert zero_res.page_count == 0

    # PDFPasswordIncorrect with EMPTY exception message -> ENCRYPTED.
    class PDFPasswordIncorrect(Exception):
        pass

    monkeypatch.setattr(
        pdfplumber,
        "open",
        lambda *a, **kw: (_ for _ in ()).throw(PDFPasswordIncorrect("")),
    )
    enc_res = extract_batch_records(pdf_path, is_synthetic=True)
    assert enc_res.extraction_status == BatchDocumentStatus.ENCRYPTED.value

    # Context-manager __enter__ failure -> CORRUPTED.
    class _BadEnterCtx:
        def __enter__(self):
            raise RuntimeError("Corrupt open stream")

        def __exit__(self, *args):
            return None

    monkeypatch.setattr(pdfplumber, "open", lambda *a, **kw: _BadEnterCtx())
    enter_res = extract_batch_records(pdf_path, is_synthetic=True)
    assert enter_res.extraction_status == BatchDocumentStatus.CORRUPTED.value

    # Page iteration failure BEFORE any page -> CORRUPTED.
    class _FailBeforePages:
        def __len__(self) -> int:
            return 2

        def __iter__(self):
            raise RuntimeError("Broken page tree")

    class _FailBeforeCtx:
        pages = _FailBeforePages()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

    monkeypatch.setattr(pdfplumber, "open", lambda *a, **kw: _FailBeforeCtx())
    before_res = extract_batch_records(pdf_path, is_synthetic=True)
    assert before_res.extraction_status == BatchDocumentStatus.CORRUPTED.value
    assert before_res.accepted_rows == 0

    # Page iteration failure AFTER page 1 -> PARTIAL preserving page 1 records.
    class _GoodPage:
        def extract_tables(self):
            return [[_HEADERS, ["1", "Drug A", "A-1", "01/2026", "01/2028", "Mfg A", "Assay", "Lab"]]]

    class _FailAfterPages:
        def __len__(self) -> int:
            return 2

        def __iter__(self):
            yield _GoodPage()
            raise RuntimeError("Broken page 2 object")

    class _FailAfterCtx:
        pages = _FailAfterPages()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

    monkeypatch.setattr(pdfplumber, "open", lambda *a, **kw: _FailAfterCtx())
    after_res = extract_batch_records(pdf_path, is_synthetic=True)
    assert after_res.extraction_status == BatchDocumentStatus.PARTIAL.value
    assert after_res.accepted_rows == 1
    assert len(after_res.page_counts) == 1
    assert "interrupted" in (after_res.error_detail or "").lower()

    # OSError during stat and SHA-256 -> FAILED.
    orig_stat = Path.stat
    calls = {"n": 0}

    def _selective_stat(self, *args, **kwargs):
        if self == pdf_path:
            calls["n"] += 1
            if calls["n"] >= 3:
                raise OSError("Simulated stat failure")
        return orig_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", _selective_stat)
    stat_res = extract_batch_records(pdf_path, is_synthetic=True)
    assert stat_res.extraction_status == BatchDocumentStatus.FAILED.value
    monkeypatch.setattr(Path, "stat", orig_stat)

    monkeypatch.setattr(
        "ingestion.batch_extractor.compute_sha256",
        lambda *a, **kw: (_ for _ in ()).throw(OSError("Simulated hash read error")),
    )
    hash_res = extract_batch_records(pdf_path, is_synthetic=True)
    assert hash_res.extraction_status == BatchDocumentStatus.FAILED.value
    assert hash_res.sha256_hash is None
