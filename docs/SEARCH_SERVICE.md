# BatchTrace India — Search Service

**Live Databricks search status:** **`NOT YET VERIFIED`**
Local `DEMO` mode search and mocked `DATABRICKS` SQL repository calls are implemented and unit-tested. No live Databricks SQL Warehouse queries have been executed yet.

---

## 1. Architecture

```text
Streamlit UI
     ↓
backend/services/search.py (SearchService)
     ↓
Repository adapter
  ├── DEMO mode       → backend/repositories/demo.py (DemoBatchTraceRepository — synthetic only)
  └── DATABRICKS mode → backend/repositories/databricks.py (DatabricksRepository — Gold/Silver SQL)
```

`create_search_service(config)` strictly binds to `config.mode` and **never** falls back from `DATABRICKS` to `DEMO`.

---

## 2. Document Search (`DocumentSearchFilters`)

- **Free-text `query`:** Case-insensitive literal substring match across `title`, `agency`, `category`, `document_id`, `source_document_id`, and bounded `text_snippet`.
- **Filters:** `agency`, `category`, `source_id`, `extraction_status`, `document_status`, `published_from` (`YYYY-MM-DD`), `published_to` (`YYYY-MM-DD`). Rejects invalid dates and `published_from > published_to`.
- **Sort options (`sort_by`):** `document_id` (default), `publication_date_desc`, `publication_date_asc`, `title_asc` — always with `document_id` tie-breaker.
- **Empty-query guard:** Calling `search_documents()` with no query and no filters returns `query_executed=False` and `0` items without running a full-table scan.

---

## 3. Batch Search (`BatchSearchFilters`)

- **Batch number matching:** Uses `normalize_batch_number()` (preserving `batch_number_original` verbatim). Exact normalized matches (`match_rank = 0`) always appear before partial matches (`match_rank = 1`).
- **Placeholder rejection:** Queries such as `"N/A"`, `"NIL"`, `"TBA"`, or `"---"` return `query_executed=False` and `0` matches without querying SQL.
- **Additional filters:** `product_name`, `manufacturer`, `reporting_lab`, `alert_month` (`YYYY-MM`), `list_type`, `document_id` (matches canonical `document_id` or `original_document_id`).
- **Composite identity:** Batch numbers are **never** treated as globally unique. Different manufacturers (or distinct source rows for the same manufacturer and batch) remain separate records.
- **Sort options (`sort_by`):** `relevance` (default: `match_rank`, `manufacturer`, `product_name`, `document_id`, `page_number`, `batch_record_id`), `manufacturer_asc`, `product_asc`, `page_asc`.
- **Returned provenance:** Every batch result retains `product_name`, `manufacturer`, `batch_number_original`, `batch_number_normalized`, `document_id`, `original_document_id`, `source_url`, `original_filename`, exact 1-based `page_number`, `original_extracted_row`, `extraction_status`, and `is_synthetic`.

---

## 4. Parameterization, Wildcards & Pagination

- Databricks queries bind every user-controlled value via native `:param` placeholders and execute `COUNT(*)` and paginated `SELECT` using **identical** `WHERE` clauses and filter parameters.
- Substring matching uses literal `CONTAINS()`, so `%`, `_`, `\`, and `'` are matched literally and never act as wildcards or SQL syntax. (`escape_like_pattern()` is also exported for any future `LIKE` consumers.)
- Pagination uses bounded `PaginationParams` (`limit` in `[1, 100]`, `offset` in `[0, 100_000]`).

---

## 5. Indexed-Source Scope & Safety Notice

Every `DocumentSearchResult` and `BatchSearchResult` includes:

> *"Results cover only the indexed sources and documents currently available in BatchTrace India. Absence of a result does not mean a medicine is safe, approved, or non-existent, and does not replace official regulator information."*

DEMO results additionally include `DEMO_DATA_NOTICE` and `contains_synthetic=True`.
