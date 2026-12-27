"""True end-to-end validation from synthetic PDF to Streamlit UI & CSV export (Prompt 21).

Executes the actual implemented production modules:
  ingest_file -> extract_pdf_pages -> extract_batch_records ->
  prepare_bronze_batch -> transform_to_silver -> build_gold_layer ->
  MockBatchTraceRepository -> Services -> Streamlit AppTest

All fixtures are strictly synthetic, created inside pytest `tmp_path`, and never
represented as real regulatory findings.
"""

from __future__ import annotations

import json
from pathlib import Path

from streamlit.testing.v1 import AppTest

from app.state import (
    KEY_EVIDENCE_MODE,
    KEY_NAV,
    KEY_SELECTED_DOC_ID,
    NAV_ANALYTICS,
    NAV_BATCHES,
    NAV_DOCUMENTS,
    NAV_EVIDENCE,
    NAV_OVERVIEW,
    ServiceBundle,
)
from backend.core.config import AppConfig, AppMode
from backend.repositories.contracts import (
    AgencySummaryRow,
    BatchSearchItem,
    CategorySummaryRow,
    DocumentSummary,
    PageEvidence,
    PipelineStatusRecord,
    SourceSummaryRow,
)
from backend.repositories.demo import DemoBatchTraceRepository
from backend.repositories.mock import MockBatchTraceRepository
from backend.services.analytics import AnalyticsService
from backend.services.evidence import EvidenceService
from backend.services.export import ExportService
from backend.services.pipeline_health import PipelineHealthService
from backend.services.search import BatchSearchFilters, DocumentSearchFilters, SearchService
from ingestion.batch_extractor import batch_record_to_bronze_dict, extract_batch_records
from ingestion.bronze import BronzeConfig, prepare_bronze_batch
from ingestion.engine import IngestionConfig, IngestionRequest, IngestionStatus, ingest_file
from ingestion.gold import GoldConfig, build_gold_layer
from ingestion.pdf_extractor import PdfExtractionRequest, extract_pdf_pages
from ingestion.silver import SilverConfig, transform_to_silver
from ingestion.sources import SourceRecord, SourceRegister, VerificationStatus
from ingestion.validators import compute_sha256
from tests.unit.test_batch_extractor import _build_table_pdf


def _build_synthetic_e2e_pdf(path: Path) -> Path:
    pages_rows = [
        [
            ["Sl No", "Product Name", "Batch No", "Manufacturer", "Mfg Date", "Exp Date", "Reason for Failure", "Lab"],
            ["1", "SynthPara 500 Tablet", "SYN-901", "Fictional Alpha Labs", "01/2026", "12/2027", "Assay variance (SYNTHETIC)", "Synth Lab A"],
            ["2", "SynthAmox 250\nCapsule", "SYN-902/A", "Fictional Beta Pharma", "02/2026", "01/2028", "Dissolution note", "Synth Lab B"],
            ["", "Wrapped Strength", "", "Fictional Beta Pharma", "", "", "(SYNTHETIC)", ""],
            ["3", "Ambiguous Synth Syrup", "", "Fictional Gamma Corp", "03/2026", "02/2028", "Missing batch (SYNTHETIC)", "Synth Lab C"],
        ],
        [
            ["Sl No", "Product Name", "Batch No", "Manufacturer", "Mfg Date", "Exp Date", "Reason for Failure", "Lab"],
            ["4", "SynthCip 500 Tablet", "SYN 901", "Fictional Delta Remedies", "04/2026", "03/2028", "Labeling note (SYNTHETIC)", "Synth Lab D"],
        ],
    ]
    col_widths = [40, 120, 75, 115, 55, 55, 125, 70]
    return _build_table_pdf(path, pages_rows, col_widths, row_height=28)


def _gold_to_mock_repo(gold, silver_res) -> MockBatchTraceRepository:
    docs = tuple(
        DocumentSummary(
            document_id=d["document_id"],
            source_document_id=d.get("source_document_id"),
            source_id=d["source_id"],
            title=d.get("title"),
            agency=d.get("agency"),
            category=d.get("category"),
            publication_date=d.get("publication_date"),
            publication_period=d["publication_period"],
            source_url=d["source_url"],
            retrieved_at=d["retrieved_at"],
            original_filename=d["original_filename"],
            file_hash=d["file_hash"],
            file_type=d["file_type"],
            extraction_status=d["extraction_status"],
            document_status=d["document_status"],
            page_count=d["page_count"],
            batch_record_count=d["batch_record_count"],
            text_snippet=d.get("text_snippet"),
            snippet_truncated=bool(d["snippet_truncated"]),
            snippet_source_page=d.get("snippet_source_page"),
            content_origin=d["content_origin"],
            is_synthetic=bool(d["is_synthetic"]),
            data_freshness_at=d.get("data_freshness_at"),
        )
        for d in gold.document_search
    )
    pages = tuple(
        PageEvidence(
            page_id=p["page_id"],
            document_id=p["document_id"],
            original_document_id=p["original_document_id"],
            page_number=p["page_number"],
            extracted_text=p["extracted_text"],
            char_count=p["char_count"],
            extraction_status=p["extraction_status"],
            parser_version=p["parser_version"],
            extracted_at=p["extracted_at"],
            content_origin=p["content_origin"],
            is_synthetic=bool(p["is_synthetic"]),
        )
        for p in silver_res.page_rows
    )
    batches = tuple(
        BatchSearchItem(
            batch_record_id=b["batch_record_id"],
            product_name=b["product_name"],
            batch_number_original=b["batch_number_original"],
            batch_number_normalized=b["batch_number_normalized"],
            manufacturer=b["manufacturer"],
            manufacturing_date=b.get("manufacturing_date"),
            expiry_date=b.get("expiry_date"),
            failure_reason=b.get("failure_reason"),
            reporting_lab=b.get("reporting_lab"),
            alert_month=b.get("alert_month"),
            list_type=b.get("list_type"),
            document_id=b["document_id"],
            original_document_id=b["original_document_id"],
            source_id=b.get("source_id"),
            source_url=b.get("source_url"),
            original_filename=b.get("original_filename"),
            document_title=b.get("document_title"),
            document_agency=b.get("document_agency"),
            page_number=b["page_number"],
            continued_on_pages=b.get("continued_on_pages"),
            extraction_status=b["extraction_status"],
            original_extracted_row=b["original_extracted_row"],
            content_origin=b["content_origin"],
            is_synthetic=bool(b["is_synthetic"]),
            data_freshness_at=b.get("data_freshness_at"),
        )
        for b in gold.batch_search
    )
    agencies = tuple(AgencySummaryRow(**a) for a in gold.agency_summary)
    cats = tuple(CategorySummaryRow(**c) for c in gold.category_summary)
    sources = tuple(SourceSummaryRow(**s) for s in gold.source_summary)
    ph = PipelineStatusRecord(**gold.pipeline_health)
    return MockBatchTraceRepository(
        documents=docs,
        pages=pages,
        batches=batches,
        agency_summary=agencies,
        category_summary=cats,
        source_summary=sources,
        pipeline_status=ph,
    )


def test_full_synthetic_pdf_to_ui_and_csv_end_to_end(tmp_path: Path) -> None:
    pdf_path = _build_synthetic_e2e_pdf(tmp_path / "synthetic_alert_e2e.pdf")
    expected_sha = compute_sha256(pdf_path)

    # 1. File ingestion + SHA-256 + manifest + duplicate detection.
    register = SourceRegister(
        (
            SourceRecord(
                source_id="synthetic_e2e_source",
                regulator="Synthetic Test Authority",
                official_landing_page_url="https://example.invalid/",
                document_listing_url="https://example.invalid/alerts",
                permitted_access_method="manual_permitted",
                file_formats=("PDF",),
                publication_date_availability="Included on document",
                retrieval_date="2026-12-27",
                terms_license_reuse_notes="Synthetic E2E test fixture only.",
                robots_access_restrictions="Synthetic E2E test fixture.",
                update_frequency="NOT_VERIFIED",
                contact_help_page="https://example.invalid/contact",
                verification_status=VerificationStatus.VERIFIED,
                auto_ingestion_allowed=False,
            ),
        )
    )
    ing_cfg = IngestionConfig(storage_root=tmp_path / "ingested", is_synthetic=True)
    req = IngestionRequest(
        file_path=pdf_path,
        source_id="synthetic_e2e_source",
        source_url="https://example.invalid/synthetic/e2e_alert.pdf",
        retrieved_at="2026-12-27T10:00:00+00:00",
        publication_date="2026-12-20",
        source_document_id="SYNTH-E2E-001",
    )
    ing_res = ingest_file(req, register, ing_cfg)
    assert ing_res.status == IngestionStatus.ACCEPTED.value
    assert ing_res.sha256_hash == expected_sha
    assert ing_res.stored_path is not None and Path(ing_res.stored_path).is_file()

    # Duplicate re-ingestion is detected cleanly.
    dup_res = ingest_file(req, register, ing_cfg)
    assert dup_res.status == IngestionStatus.DUPLICATE.value

    # 2. PDF page extraction.
    pdf_res = extract_pdf_pages(
        Path(ing_res.stored_path),
        document_id=ing_res.document_id,
        source_id="synthetic_e2e_source",
        source_url=ing_res.source_url,
        original_filename=ing_res.original_filename,
        is_synthetic=True,
    )
    assert pdf_res.page_count == 2
    assert len(pdf_res.pages) == 2
    assert [p.page_number for p in pdf_res.pages] == [1, 2]

    # 3. Medicine batch table extraction.
    batch_res = extract_batch_records(
        Path(ing_res.stored_path),
        document_id=ing_res.document_id,
        source_id="synthetic_e2e_source",
        source_url=ing_res.source_url,
        original_filename=ing_res.original_filename,
        is_synthetic=True,
    )
    accepted_batches = list(batch_res.accepted_records)
    quarantined_batches = list(batch_res.quarantined_records)
    assert len(accepted_batches) == 3  # SYN-901 (p1), SYN-902/A wrapped (p1), SYN 901 (p2)
    assert len(quarantined_batches) == 1  # Row 3 missing batch number

    # 4. Bronze preparation from actual manifest + batch JSONL lines.
    manifest_lines = ing_cfg.manifest_path.read_text(encoding="utf-8").splitlines()
    batch_lines = [
        json.dumps(
            batch_record_to_bronze_dict(
                r,
                source_id="synthetic_e2e_source",
                source_filename=ing_res.original_filename,
                content_hash=expected_sha,
            )
        )
        for r in (*accepted_batches, *quarantined_batches)
    ]
    bronze_res = prepare_bronze_batch(
        manifest_lines,
        config=BronzeConfig(catalog="test_cat", schema_bronze="test_bronze", volume_path="/Volumes/test_cat/test_bronze/raw"),
        raw_batch_lines=batch_lines,
        ingestion_run_id="e2e_bronze_run",
    )
    assert bronze_res.metrics.document_rows_written == 1
    assert bronze_res.metrics.batch_rows_written == 4
    assert bronze_res.metrics.rejected == 0

    # 5. Silver transformation & quarantine.
    page_dicts = [
        {
            "page_id": p.page_id,
            "document_id": p.document_id,
            "page_number": p.page_number,
            "extracted_text": p.extracted_text,
            "char_count": p.char_count,
            "extraction_status": p.extraction_status,
            "parser_version": p.parser_version,
            "extracted_at": p.extracted_at,
            "is_synthetic": True,
        }
        for p in pdf_res.pages
    ]
    silver_res = transform_to_silver(
        bronze_res.document_rows,
        config=SilverConfig(catalog="test_cat", schema_bronze="test_bronze", schema_silver="test_silver"),
        bronze_pages=page_dicts,
        bronze_batches=bronze_res.batch_rows,
        pages_is_synthetic=True,
        silver_run_id="e2e_silver_run",
    )
    assert len(silver_res.document_rows) == 1
    assert len(silver_res.page_rows) == 2
    assert len(silver_res.batch_rows) == 3
    assert len(silver_res.quarantine_rows) == 1  # Ambiguous row quarantined in Silver!

    # 6. Gold construction & reconciliation.
    gold_res = build_gold_layer(
        silver_documents=silver_res.document_rows,
        silver_pages=silver_res.page_rows,
        silver_batches=silver_res.batch_rows,
        silver_quarantine=silver_res.quarantine_rows,
        silver_quality_metrics=(silver_res.metrics_row,),
        bronze_pipeline_runs=(bronze_res.run_summary,),
        config=GoldConfig(catalog="test_cat", schema_bronze="test_bronze", schema_silver="test_silver", schema_gold="test_gold"),
    )
    assert len(gold_res.document_search) == 1
    assert len(gold_res.batch_search) == 3
    assert gold_res.reconciliation.all_reconciled is True
    assert gold_res.reconciliation.silver_unique_documents == gold_res.reconciliation.gold_document_search_count == 1
    assert gold_res.reconciliation.silver_unique_batches == gold_res.reconciliation.gold_batch_search_count == 3

    # 7. Repository -> Services -> Streamlit AppTest end-to-end.
    repo = _gold_to_mock_repo(gold_res, silver_res)
    search_svc = SearchService(repo, data_mode=AppMode.DEMO)
    evidence_svc = EvidenceService(repo, data_mode=AppMode.DEMO)
    export_svc = ExportService(search_svc)
    analytics_svc = AnalyticsService(repo, data_mode=AppMode.DEMO)
    health_svc = PipelineHealthService(repo, data_mode=AppMode.DEMO)

    # Exact & partial batch search preserves both SYN-901 manufacturers separately.
    b_res = search_svc.search_batches(BatchSearchFilters(batch_query="SYN-901"))
    assert b_res.total_count == 2
    assert {b.manufacturer for b in b_res.items} == {"Fictional Alpha Labs", "Fictional Delta Remedies"}
    assert {b.page_number for b in b_res.items} == {1, 2}

    # CSV export includes sanitized synthetic rows.
    csv_res = export_svc.export_batches(BatchSearchFilters(batch_query="SYN-901"))
    assert csv_res.exported_count == 2
    assert "Fictional Alpha Labs" in csv_res.csv_content
    assert "Fictional Delta Remedies" in csv_res.csv_content

    # Drive Streamlit UI with the real pipeline-produced ServiceBundle.
    bundle = ServiceBundle(
        search=search_svc,
        evidence=evidence_svc,
        export=export_svc,
        analytics=analytics_svc,
        pipeline_health=health_svc,
    )
    import tests.unit.test_ui as tu

    tu._TEST_CONFIG = AppConfig(app_name="BatchTrace India", mode=AppMode.DEMO)
    tu._TEST_SERVICES = bundle
    tu._TEST_INIT_STATE = {KEY_NAV: NAV_OVERVIEW}
    script = (
        "import streamlit as st\n"
        "from app.main import render_app\n"
        "import tests.unit.test_ui as _tu\n"
        "for _k, _v in _tu._TEST_INIT_STATE.items():\n"
        "    st.session_state.setdefault(_k, _v)\n"
        "render_app(config_override=_tu._TEST_CONFIG, services_override=_tu._TEST_SERVICES)\n"
    )
    at = AppTest.from_string(script, default_timeout=15).run()
    assert not at.exception
    md = "\n".join(m.value for m in at.markdown)
    assert "DEMO MODE" in md
    assert "SYNTHETIC DATA" in md
    assert ">1<" in md  # 1 document
    assert ">3<" in md  # 3 accepted batches


def test_demo_repository_service_workflows() -> None:
    """Verify the built-in DemoBatchTraceRepository through all services."""
    repo = DemoBatchTraceRepository()
    search_svc = SearchService(repo, data_mode=AppMode.DEMO)
    evidence_svc = EvidenceService(repo, data_mode=AppMode.DEMO)
    export_svc = ExportService(search_svc)
    analytics_svc = AnalyticsService(repo, data_mode=AppMode.DEMO)
    health_svc = PipelineHealthService(repo, data_mode=AppMode.DEMO)

    assert search_svc.search_documents(DocumentSearchFilters(query="demo_doc_001")).total_count == 1
    assert search_svc.search_batches(BatchSearchFilters(batch_query="SYN-402")).total_count == 4
    assert evidence_svc.get_document_details("demo_doc_001").found is True
    assert evidence_svc.get_batch_evidence("demo_batch_002").available is True
    assert analytics_svc.get_analytics_report().total_documents == 3
    assert health_svc.get_health_report().application_health.status == "HEALTHY"
    assert export_svc.export_documents(DocumentSearchFilters(query="demo_doc_001")).exported_count == 1
