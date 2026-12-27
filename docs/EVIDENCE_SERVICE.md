# BatchTrace India — Evidence & Document Details Service

**Live Databricks verification status:** **`NOT YET VERIFIED`**
Implemented in [`backend/services/evidence.py`](../backend/services/evidence.py). Tested against `DemoBatchTraceRepository` and mocked `DatabricksRepository` calls only.

---

## 1. Architecture

```text
Streamlit UI (Prompts 16–18)
     ↓
backend/services/evidence.py (EvidenceService / create_evidence_service)
     ↓
Repository Adapter
  ├── DEMO mode       → DemoBatchTraceRepository (synthetic only)
  └── DATABRICKS mode → DatabricksRepository (Gold views + silver_pages)
```

`create_evidence_service()` strictly binds to `config.mode` and **never** falls back from `DATABRICKS` to `DEMO`.

---

## 2. Capabilities & Repository Dependencies

- **`get_document_details(document_id)`** → calls `get_document_detail(document_id)` on Gold `document_search`. Returns `DocumentDetailsResult` preserving nullable fields honestly and validating `source_url`.
- **`get_page_evidence(document_id, page_number)`** → validates 1-based integer `page_number >= 1`, confirms the document exists, then calls `get_page_evidence(document_id, page_number=...)` on Silver `silver_pages`. Returns `available=False` with reason when missing — **never** returns a different page or fabricates text.
- **`get_batch_evidence(batch_record_id)`** → resolves the exact record by unique `batch_record_id` (via `get_batch_record()` on Gold `batch_search`, **never** by batch number alone), fetches parent document metadata, and fetches the exact 1-based page from `silver_pages`. If the page is missing, returns batch metadata with `page_available=False` and `page_reason`.

---

## 3. Page Numbering, Extracted Text & Source Links

- **1-based page numbering:** Only positive integers (`>= 1`, non-boolean) are accepted.
- **Extracted text disclaimer:** Every page and batch evidence response sets `is_source_quotation = False` and carries `EXTRACTED_TEXT_DISCLAIMER` noting that machine-extracted text may contain OCR/layout/table-parsing errors and is not a verified verbatim PDF quotation.
- **Source URL validation (`validate_source_url()`):**
  - `MISSING`: null or blank URL (`url=None`).
  - `INVALID`: whitespace, control chars, embedded username/password credentials, missing host/authority, or unsafe scheme such as `javascript:`, `data:`, `file:`, or `ftp:` (`url=None` so unsafe links cannot be rendered).
  - `VALID`: `http://` or `https://` URL preserved verbatim. `is_official_source_confirmed` defaults to `False` and is set `True` **only** on an exact hostname match against an explicitly supplied verified-host register (`agency` metadata alone and URL prefixes never confirm ownership; `example.invalid` and its subdomains are always unverified). Currently no verified official-host register is wired, so all URLs remain unconfirmed (`False`).

---

## 4. Known Limitations

- **Live Databricks retrieval remains `NOT VERIFIED`.**
- In `DEMO` mode, all documents, pages, and batches carry `is_synthetic=True`, `demo_*` IDs, `example.invalid` URLs, and `DEMO_DATA_NOTICE`.
- Batch evidence relies on `silver_pages` being readable with least-privilege `SELECT` grants in `DATABRICKS` mode.
