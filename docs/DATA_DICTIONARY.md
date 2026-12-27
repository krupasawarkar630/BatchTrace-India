# BatchTrace India — Data Dictionary

Canonical models implemented in [`backend/core/models.py`](../backend/core/models.py) and normalization rules implemented in [`backend/core/normalization.py`](../backend/core/normalization.py).

> **Data Honesty Rules:**
> - Missing optional metadata (`title`, `agency`, `category`, `publication_date`, `source_document_id`, dates, lab, failure reason) stays `null` — **never fabricated**.
> - Original extracted strings are preserved separately whenever normalization changes formatting or fails.
> - Four information layers are distinguished via `content_origin`: original source content, `machine_extracted_text`, `machine_extracted_table`, and `normalized_metadata`.
> - Synthetic/demo records always carry `is_synthetic = true` and must never be presented as real regulatory findings.
> - Different manufacturers can share the same batch number — batch number alone is **never** a globally unique key.

---

## 1. `DocumentRecord` (Document Grain)

One row per accepted regulatory document.

| Field | Type | Nullable | Key / Constraint | Description |
| --- | --- | :---: | --- | --- |
| `document_id` | `str` | No | **PK** (unique) | Stable internal ID (`doc_<source_id>_<sha256[:24]>` from Prompt 6) |
| `source_document_id` | `str` | Yes | — | Regulator-provided identifier, preserved untouched |
| `source_id` | `str` | No | FK → Source Register | Registered `source_id` (`^[a-z0-9][a-z0-9_-]*$`) |
| `title` | `str` | Yes | — | Normalized document title (nullable; never invented) |
| `agency` | `str` | Yes | — | Regulator / agency name (nullable; never invented) |
| `category` | `str` | Yes | — | Document category (nullable; never invented) |
| `publication_date` | `str` | Yes | `YYYY-MM-DD` or `YYYY-MM` | Normalized date when unambiguously parseable; else `null` |
| `publication_date_original` | `str` | Yes | — | Exact raw publication date text before normalization |
| `publication_date_parse_error` | `str` | Yes | — | Explicit reason if parsing failed or format was ambiguous |
| `source_url` | `str` | No | `http://` or `https://` | Official source URL (never fabricated) |
| `retrieved_at` | `str` | No | ISO-8601 UTC | Retrieval timestamp |
| `original_filename` | `str` | No | — | Original imported basename |
| `file_hash` | `str` | No | 64-char lowercase hex | SHA-256 content digest |
| `file_type` | `str` | No | `pdf` \| `csv` \| `xlsx` | Validated file type |
| `extraction_status` | `str` | No | — | Prompt 8 extraction status |
| `document_status` | `str` | No | — | Document lifecycle status (e.g., `ACCEPTED`) |
| `created_at` | `str` | No | ISO-8601 UTC | Record creation timestamp |
| `updated_at` | `str` | No | ISO-8601 UTC | Record update timestamp |
| `is_synthetic` | `bool` | No | Default `false` | Explicitly labels synthetic/demo records |
| `content_origin` | `str` | No | `"normalized_metadata"` | Provenance layer tag |

---

## 2. `PageRecord` (Page Grain)

One row per 1-based page extracted from a document (Prompt 8 bridge: `page_from_extraction()`).

| Field | Type | Nullable | Key / Constraint | Description |
| --- | --- | :---: | --- | --- |
| `page_id` | `str` | No | **PK** (unique) | Deterministic ID (`<document_id>_p<page_number:04d>`) |
| `document_id` | `str` | No | **FK** → `DocumentRecord` | Parent document ID; `(document_id, page_number)` is unique |
| `page_number` | `int` | No | `>= 1` | Exact 1-based page number |
| `extracted_text` | `str` | No | `""` when empty/error | Machine-extracted text (never fabricated) |
| `extraction_status` | `str` | No | — | `EXTRACTED`, `EMPTY`, `NEAR_EMPTY`, or `ERROR` |
| `parser_version` | `str` | No | — | Exact parser library version (e.g., `pypdf` version) |
| `extracted_at` | `str` | No | ISO-8601 UTC | Extraction timestamp |
| `content_origin` | `str` | No | `"machine_extracted_text"` | Distinguishes extracted text from original source content |
| `is_synthetic` | `bool` | No | Default `false` | Explicitly labels synthetic/demo records |

---

## 3. `BatchModelRecord` (Medicine Batch Grain)

One row per extracted medicine batch record (Prompt 8B bridge: `batch_from_extracted()`).

| Field | Type | Nullable | Key / Constraint | Description |
| --- | --- | :---: | --- | --- |
| `batch_record_id` | `str` | No | **PK** (unique) | Stable row hash (`batch_<sha256[:24]>`) — **not** batch number alone |
| `product_name` | `str` | Yes | — | Whitespace-normalized product name |
| `batch_number_original` | `str` | Yes | — | Exact original batch number string |
| `batch_number_normalized` | `str` | Yes | Search key (non-unique) | Uppercase compact alphanumeric value from Prompt 8B normalizer |
| `manufacturer` | `str` | Yes | — | Whitespace-normalized manufacturer name/address |
| `manufacturing_date` | `str` | Yes | `YYYY-MM-DD` or `YYYY-MM` | Normalized date when unambiguous; else `null` |
| `manufacturing_date_original` | `str` | Yes | — | Exact original manufacturing date string |
| `manufacturing_date_parse_error` | `str` | Yes | — | Parse/ambiguity reason when normalization fails |
| `expiry_date` | `str` | Yes | `YYYY-MM-DD` or `YYYY-MM` | Normalized date when unambiguous; else `null` |
| `expiry_date_original` | `str` | Yes | — | Exact original expiry date string |
| `expiry_date_parse_error` | `str` | Yes | — | Parse/ambiguity reason when normalization fails |
| `failure_reason` | `str` | Yes | — | Source-stated failure reason (whitespace-normalized) |
| `reporting_lab` | `str` | Yes | — | Reporting/testing laboratory (when stated) |
| `alert_month` | `str` | Yes | `YYYY-MM` | Normalized alert month (when unambiguous) |
| `alert_month_original` | `str` | Yes | — | Exact original alert month string |
| `alert_month_parse_error` | `str` | Yes | — | Parse/ambiguity reason when normalization fails |
| `list_type` | `str` | Yes | — | Source list classification (nullable; never invented) |
| `document_id` | `str` | No | **FK** → `DocumentRecord` | Parent document ID |
| `page_number` | `int` | No | `>= 1` | Exact 1-based starting page number |
| `continued_on_pages` | `tuple[int, ...]` | No | Entries `>= 1` | Subsequent page numbers when a row spans pages |
| `extraction_status` | `str` | No | — | `ACCEPTED`, `QUARANTINED`, or `REJECTED` |
| `original_extracted_row` | `str` | No | — | Verbatim audit row text (`raw_row_text` from Prompt 8B) |
| `quarantine_reason` | `str` | Yes | — | Reason when row was quarantined |
| `created_at` | `str` | No | ISO-8601 UTC | Record creation timestamp |
| `updated_at` | `str` | No | ISO-8601 UTC | Record update timestamp |
| `content_origin` | `str` | No | `"machine_extracted_table"` | Provenance layer tag |
| `is_synthetic` | `bool` | No | Default `false` | Explicitly labels synthetic/demo records |

---

## 4. Normalization & Uniqueness Rules

### 4.1 Safe Date Normalization (`normalize_date`, `normalize_alert_month`)
- **Accepted unambiguous formats:** `YYYY-MM-DD`, `YYYY/MM/DD`, `DD-Mon-YYYY`, `DD Mon YYYY`, `DD Month YYYY`, `DD/MM/YYYY` or `DD-MM-YYYY` (when first > 12 and second ≤ 12, e.g., `25/12/2026` → `2026-12-25`), `MM/DD/YYYY` or `MM-DD-YYYY` (when second > 12 and first ≤ 12, e.g., `12/25/2026` → `2026-12-25`), `YYYY-MM`, `YYYY/MM`, `MM/YYYY`, `MM-YYYY`, `Mon YYYY`, `Month YYYY`.
- **Ambiguous numeric dates** (e.g., `03/04/2026` where both parts ≤ 12) return `normalized = null` with an explicit `parse_error`, preserving `original`.
- **Invalid calendar dates** (e.g., `2026-02-30`, `31/02/2026`, `02/31/2026`, `25/25/2026`, `13/2026`) return `normalized = null` with an explicit `parse_error`, preserving `original`.

### 4.2 Batch Number Normalization & Matching
- Reuses `ingestion.batch_extractor.normalize_batch_number()` (single source of truth): strips whitespace/punctuation separators (`-`, `_`, `/`, `.`, `,`) and uppercases; placeholders (`N/A`, `NIL`, `TBA`, `---`, etc.) become `null`.
- **`match_batch_records()` ordering rule:**
  1. **Exact matches** on `batch_number_normalized` first.
  2. **Partial matches** (`norm_query in batch_number_normalized`) second.
  3. Deterministic tie-breaking by `(manufacturer, product_name, document_id, page_number, batch_record_id)`.
  4. Blank or placeholder queries return `[]`.
- Always display `product_name`, `manufacturer`, `document_id` (source document), and `page_number` alongside batch search results.

### 4.3 Uniqueness Constraints
- `DocumentRecord`: unique `document_id`.
- `PageRecord`: unique `page_id` **and** unique `(document_id, page_number)`.
- `BatchModelRecord`: unique `batch_record_id` **only** (multiple distinct records may share `batch_number_normalized`).
