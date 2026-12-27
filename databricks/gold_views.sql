-- BatchTrace India — Gold Layer Views & Analytics Model (Databricks SQL)
-- Status: NOT YET VERIFIED in a live Databricks Free Edition workspace.
--
-- Configuration / Parameter-binding instructions:
-- - `${catalog}`, `${schema_bronze}`, `${schema_silver}`, and `${schema_gold}`
--   are identifier template placeholders ONLY. Validate each strictly against
--   ^[A-Za-z_][A-Za-z0-9_]*$ before rendering. Never substitute untrusted input.
-- - `${max_snippet_chars}` is a positive integer template parameter (default: 300).
-- - `:batch_query` in the reference lookup query at the bottom is a Databricks
--   SQL NAMED BOUND PARAMETER (never raw string interpolation).
--
-- Data-honesty note:
-- - Absence of a record does NOT prove a medicine is safe, approved, or absent.
-- - Synthetic records (`is_synthetic = true`) are kept separate from real records.
-- - Timestamp sentinel literals (`TIMESTAMP '9999-12-31 00:00:00'`, `'0001-01-01 00:00:00'`)
--   assume a UTC SQL warehouse session.

CREATE SCHEMA IF NOT EXISTS `${catalog}`.`${schema_gold}`;

-- 1. document_search — Grain: 1 row per unique canonical document_id (bounded snippet)
CREATE OR REPLACE VIEW `${catalog}`.`${schema_gold}`.`document_search` AS
WITH unique_docs AS (
  SELECT
    *,
    ROW_NUMBER() OVER (
      PARTITION BY file_hash
      ORDER BY COALESCE(TRY_TO_TIMESTAMP(retrieved_at), TIMESTAMP '9999-12-31 00:00:00'), document_id
    ) AS _hash_rn
  FROM `${catalog}`.`${schema_silver}`.`silver_documents`
),
canon_docs AS (
  SELECT * FROM unique_docs WHERE _hash_rn = 1
),
page_stats AS (
  SELECT
    document_id,
    COUNT(*) AS page_count
  FROM `${catalog}`.`${schema_silver}`.`silver_pages`
  GROUP BY document_id
),
first_non_empty_page AS (
  SELECT
    document_id,
    page_number,
    REGEXP_REPLACE(TRIM(extracted_text), '\\s+', ' ') AS cleaned_text,
    ROW_NUMBER() OVER (PARTITION BY document_id ORDER BY page_number, page_id) AS _rn
  FROM `${catalog}`.`${schema_silver}`.`silver_pages`
  WHERE LENGTH(TRIM(COALESCE(extracted_text, ''))) > 0
),
batch_stats AS (
  SELECT
    document_id,
    COUNT(DISTINCT batch_record_id) AS batch_record_count
  FROM `${catalog}`.`${schema_silver}`.`silver_batches`
  GROUP BY document_id
),
freshness AS (
  SELECT
    COALESCE(
      (
        SELECT COALESCE(
          MAX_BY(processed_at, TRY_TO_TIMESTAMP(processed_at)),
          MAX(processed_at)
        )
        FROM `${catalog}`.`${schema_silver}`.`silver_quality_metrics`
      ),
      (
        SELECT COALESCE(
          MAX_BY(COALESCE(updated_at, retrieved_at), TRY_TO_TIMESTAMP(COALESCE(updated_at, retrieved_at))),
          MAX(COALESCE(updated_at, retrieved_at))
        )
        FROM canon_docs
      )
    ) AS data_freshness_at
)
SELECT
  d.document_id,
  d.source_document_id,
  d.source_id,
  d.title,
  d.agency,
  d.category,
  d.publication_date,
  CASE
    WHEN d.publication_date IS NOT NULL AND LENGTH(d.publication_date) >= 7
      THEN SUBSTRING(d.publication_date, 1, 7)
    ELSE 'UNKNOWN'
  END AS publication_period,
  d.source_url,
  d.retrieved_at,
  d.original_filename,
  d.file_hash,
  d.file_type,
  d.extraction_status,
  d.document_status,
  COALESCE(ps.page_count, 0) AS page_count,
  COALESCE(bs.batch_record_count, 0) AS batch_record_count,
  CASE
    WHEN fp.cleaned_text IS NULL THEN NULL
    WHEN LENGTH(fp.cleaned_text) > ${max_snippet_chars}
      THEN TRIM(SUBSTRING(fp.cleaned_text, 1, ${max_snippet_chars}))
    ELSE fp.cleaned_text
  END AS text_snippet,
  CASE
    WHEN fp.cleaned_text IS NOT NULL AND LENGTH(fp.cleaned_text) > ${max_snippet_chars}
      THEN TRUE
    ELSE FALSE
  END AS snippet_truncated,
  fp.page_number AS snippet_source_page,
  'gold_search_projection' AS content_origin,
  d.is_synthetic,
  f.data_freshness_at
FROM canon_docs d
CROSS JOIN freshness f
LEFT JOIN page_stats ps ON d.document_id = ps.document_id
LEFT JOIN batch_stats bs ON d.document_id = bs.document_id
LEFT JOIN first_non_empty_page fp ON d.document_id = fp.document_id AND fp._rn = 1;

-- 2. batch_search — Grain: 1 row per unique batch_record_id (separate from documents)
CREATE OR REPLACE VIEW `${catalog}`.`${schema_gold}`.`batch_search` AS
WITH unique_docs AS (
  SELECT
    *,
    ROW_NUMBER() OVER (
      PARTITION BY file_hash
      ORDER BY COALESCE(TRY_TO_TIMESTAMP(retrieved_at), TIMESTAMP '9999-12-31 00:00:00'), document_id
    ) AS _hash_rn
  FROM `${catalog}`.`${schema_silver}`.`silver_documents`
),
canon_docs AS (
  SELECT * FROM unique_docs WHERE _hash_rn = 1
),
freshness AS (
  SELECT
    COALESCE(
      (
        SELECT COALESCE(
          MAX_BY(processed_at, TRY_TO_TIMESTAMP(processed_at)),
          MAX(processed_at)
        )
        FROM `${catalog}`.`${schema_silver}`.`silver_quality_metrics`
      ),
      (
        SELECT COALESCE(
          MAX_BY(updated_at, TRY_TO_TIMESTAMP(updated_at)),
          MAX(updated_at)
        )
        FROM `${catalog}`.`${schema_silver}`.`silver_batches`
      )
    ) AS data_freshness_at
)
SELECT
  b.batch_record_id,
  b.product_name,
  b.batch_number_original,
  b.batch_number_normalized,
  b.manufacturer,
  b.manufacturing_date,
  b.expiry_date,
  b.failure_reason,
  b.reporting_lab,
  b.alert_month,
  b.list_type,
  b.document_id,
  b.original_document_id,
  d.source_id,
  d.source_url,
  d.original_filename,
  d.title AS document_title,
  d.agency AS document_agency,
  b.page_number,
  b.continued_on_pages,
  b.extraction_status,
  b.original_extracted_row,
  'gold_batch_projection' AS content_origin,
  b.is_synthetic,
  f.data_freshness_at
FROM `${catalog}`.`${schema_silver}`.`silver_batches` b
CROSS JOIN freshness f
LEFT JOIN canon_docs d
  ON b.document_id = d.document_id;

-- 3. agency_summary — Grain: (agency, time_period, is_synthetic)
CREATE OR REPLACE VIEW `${catalog}`.`${schema_gold}`.`agency_summary` AS
SELECT
  COALESCE(agency, 'UNSPECIFIED') AS agency,
  publication_period AS time_period,
  is_synthetic,
  COUNT(*) AS document_count,
  SUM(page_count) AS page_count,
  SUM(batch_record_count) AS batch_record_count,
  SUM(CASE WHEN publication_date IS NULL THEN 1 ELSE 0 END) AS missing_date_count,
  'aggregated_analytics' AS content_origin,
  MAX(data_freshness_at) AS data_freshness_at
FROM `${catalog}`.`${schema_gold}`.`document_search`
GROUP BY COALESCE(agency, 'UNSPECIFIED'), publication_period, is_synthetic;

-- 4. category_summary — Grain: (category, time_period, is_synthetic)
CREATE OR REPLACE VIEW `${catalog}`.`${schema_gold}`.`category_summary` AS
SELECT
  COALESCE(category, 'UNSPECIFIED') AS category,
  publication_period AS time_period,
  is_synthetic,
  COUNT(*) AS document_count,
  SUM(page_count) AS page_count,
  SUM(batch_record_count) AS batch_record_count,
  SUM(CASE WHEN publication_date IS NULL THEN 1 ELSE 0 END) AS missing_date_count,
  'aggregated_analytics' AS content_origin,
  MAX(data_freshness_at) AS data_freshness_at
FROM `${catalog}`.`${schema_gold}`.`document_search`
GROUP BY COALESCE(category, 'UNSPECIFIED'), publication_period, is_synthetic;

-- 5. pipeline_health — Grain: 1 row (latest Bronze & Silver run; NULL/UNKNOWN when absent)
CREATE OR REPLACE VIEW `${catalog}`.`${schema_gold}`.`pipeline_health` AS
WITH latest_bronze AS (
  SELECT
    bronze_ingestion_run_id,
    bronze_ingested_at,
    execution_status,
    discovered,
    accepted,
    duplicates,
    rejected,
    ROW_NUMBER() OVER (
      ORDER BY COALESCE(TRY_TO_TIMESTAMP(bronze_ingested_at), TIMESTAMP '0001-01-01 00:00:00') DESC,
               bronze_ingestion_run_id DESC
    ) AS _rn
  FROM `${catalog}`.`${schema_bronze}`.`bronze_pipeline_runs`
),
latest_silver AS (
  SELECT
    silver_run_id,
    processed_at,
    execution_status,
    total,
    valid,
    invalid,
    duplicates,
    missing_source_url,
    missing_date,
    missing_date_valid_docs,
    extraction_failures,
    document_extraction_failures,
    page_extraction_failures,
    batch_extraction_failures,
    submitted_documents,
    inserted_documents,
    submitted_batches,
    inserted_batches,
    ROW_NUMBER() OVER (
      ORDER BY COALESCE(TRY_TO_TIMESTAMP(processed_at), TIMESTAMP '0001-01-01 00:00:00') DESC,
               silver_run_id DESC
    ) AS _rn
  FROM `${catalog}`.`${schema_silver}`.`silver_quality_metrics`
),
quarantine_count AS (
  SELECT COUNT(*) AS cnt FROM `${catalog}`.`${schema_silver}`.`silver_quarantine`
),
latest_run_quarantine AS (
  SELECT
    s.silver_run_id,
    COUNT(q.quarantine_id) AS cnt
  FROM latest_silver s
  LEFT JOIN `${catalog}`.`${schema_silver}`.`silver_quarantine` q
    ON q.silver_run_id = s.silver_run_id
  WHERE s._rn = 1
  GROUP BY s.silver_run_id
),
anchor AS (
  SELECT 1 AS id
)
SELECT
  b.bronze_ingestion_run_id AS bronze_latest_run_id,
  b.bronze_ingested_at AS bronze_latest_ingested_at,
  COALESCE(b.execution_status, 'UNKNOWN') AS bronze_latest_status,
  b.discovered AS bronze_discovered,
  b.accepted AS bronze_accepted,
  b.duplicates AS bronze_duplicates,
  b.rejected AS bronze_rejected,
  s.silver_run_id AS silver_latest_run_id,
  s.processed_at AS silver_latest_processed_at,
  COALESCE(s.execution_status, 'UNKNOWN') AS silver_latest_status,
  s.total AS silver_total,
  s.valid AS silver_valid,
  s.invalid AS silver_invalid,
  s.duplicates AS silver_duplicates,
  s.missing_source_url AS silver_missing_source_url,
  s.missing_date AS silver_missing_date,
  s.missing_date_valid_docs AS silver_missing_date_valid_docs,
  s.extraction_failures AS silver_extraction_failures,
  s.document_extraction_failures AS silver_document_extraction_failures,
  s.page_extraction_failures AS silver_page_extraction_failures,
  s.batch_extraction_failures AS silver_batch_extraction_failures,
  COALESCE(q.cnt, 0) AS silver_quarantine_count,
  lq.cnt AS silver_latest_run_quarantine_count,
  s.submitted_documents AS silver_submitted_documents,
  s.inserted_documents AS silver_inserted_documents,
  s.submitted_batches AS silver_submitted_batches,
  s.inserted_batches AS silver_inserted_batches,
  CASE
    WHEN TRY_TO_TIMESTAMP(s.processed_at) IS NOT NULL
     AND TRY_TO_TIMESTAMP(b.bronze_ingested_at) IS NOT NULL
      THEN CASE
        WHEN TRY_TO_TIMESTAMP(s.processed_at) >= TRY_TO_TIMESTAMP(b.bronze_ingested_at)
          THEN s.processed_at
        ELSE b.bronze_ingested_at
      END
    WHEN TRY_TO_TIMESTAMP(s.processed_at) IS NOT NULL THEN s.processed_at
    WHEN TRY_TO_TIMESTAMP(b.bronze_ingested_at) IS NOT NULL THEN b.bronze_ingested_at
    ELSE COALESCE(s.processed_at, b.bronze_ingested_at)
  END AS data_freshness_at
FROM anchor a
LEFT JOIN latest_bronze b ON b._rn = 1
LEFT JOIN latest_silver s ON s._rn = 1
LEFT JOIN latest_run_quarantine lq ON lq.silver_run_id = s.silver_run_id
CROSS JOIN quarantine_count q;

-- 6. source_summary — Grain: (source_id, is_synthetic)
CREATE OR REPLACE VIEW `${catalog}`.`${schema_gold}`.`source_summary` AS
WITH doc_ver AS (
  SELECT
    COALESCE(d.source_id, 'UNSPECIFIED') AS source_id,
    d.is_synthetic,
    COUNT(DISTINCT d.source_verification_status) AS ver_cnt,
    MIN(d.source_verification_status) AS single_ver
  FROM `${catalog}`.`${schema_silver}`.`silver_documents` d
  INNER JOIN `${catalog}`.`${schema_gold}`.`document_search` ds_canon
    ON d.document_id = ds_canon.document_id
  GROUP BY COALESCE(d.source_id, 'UNSPECIFIED'), d.is_synthetic
)
SELECT
  COALESCE(ds.source_id, 'UNSPECIFIED') AS source_id,
  ds.is_synthetic,
  COUNT(*) AS document_count,
  SUM(ds.page_count) AS page_count,
  SUM(ds.batch_record_count) AS batch_record_count,
  SUM(CASE WHEN ds.publication_date IS NULL THEN 1 ELSE 0 END) AS missing_date_count,
  SUM(
    CASE
      WHEN UPPER(COALESCE(ds.extraction_status, '')) IN (
        'FAILED', 'CORRUPTED', 'ENCRYPTED', 'ERROR', 'SKIPPED_LIMIT_EXCEEDED'
      ) THEN 1
      ELSE 0
    END
  ) AS extraction_failure_count,
  COALESCE(
    MAX_BY(ds.retrieved_at, TRY_TO_TIMESTAMP(ds.retrieved_at)),
    MAX(ds.retrieved_at)
  ) AS latest_retrieved_at,
  MAX(ds.publication_date) AS latest_publication_date,
  CASE
    WHEN dv.ver_cnt = 1 THEN dv.single_ver
    WHEN dv.ver_cnt > 1 THEN 'MIXED'
    ELSE NULL
  END AS source_verification_status,
  'aggregated_analytics' AS content_origin,
  MAX(ds.data_freshness_at) AS data_freshness_at
FROM `${catalog}`.`${schema_gold}`.`document_search` ds
LEFT JOIN doc_ver dv
  ON COALESCE(ds.source_id, 'UNSPECIFIED') = dv.source_id
 AND ds.is_synthetic = dv.is_synthetic
GROUP BY COALESCE(ds.source_id, 'UNSPECIFIED'), ds.is_synthetic, dv.ver_cnt, dv.single_ver;

-- Reference parameterized lookup against gold.batch_search (exact first, then partial)
-- Execute with Databricks SQL named parameter `:batch_query`.
-- WITH normalized_query AS (
--   SELECT
--     CASE
--       WHEN :batch_query IS NULL THEN NULL
--       WHEN LOWER(REGEXP_REPLACE(TRIM(:batch_query), '\\s+', ' ')) IN (
--         '', '-', '--', 'na', 'n/a', 'nil', 'none', 'null', 'unknown',
--         'not available', 'not mentioned', 'not known', 'not specified',
--         'tba', 'tbd', '?'
--       ) THEN NULL
--       WHEN REGEXP_REPLACE(UPPER(REGEXP_REPLACE(TRIM(:batch_query), '[\\s\\-_/.,]+', '')), '[^A-Z0-9]', '') = ''
--         THEN NULL
--       ELSE UPPER(REGEXP_REPLACE(TRIM(:batch_query), '[\\s\\-_/.,]+', ''))
--     END AS norm_value
-- )
-- SELECT
--   b.batch_record_id,
--   b.product_name,
--   b.batch_number_original,
--   b.batch_number_normalized,
--   b.manufacturer,
--   b.document_id,
--   b.page_number,
--   b.source_url,
--   b.original_filename,
--   b.is_synthetic,
--   CASE WHEN b.batch_number_normalized = q.norm_value THEN 0 ELSE 1 END AS match_rank
-- FROM `${catalog}`.`${schema_gold}`.`batch_search` b
-- CROSS JOIN normalized_query q
-- WHERE q.norm_value IS NOT NULL
--   AND (b.batch_number_normalized = q.norm_value OR CONTAINS(b.batch_number_normalized, q.norm_value))
-- ORDER BY match_rank, LOWER(b.manufacturer), LOWER(b.product_name), b.document_id, b.page_number, b.batch_record_id;
