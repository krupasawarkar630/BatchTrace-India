-- BatchTrace India — Silver Data-Quality & Reconciliation SQL Checks
-- Status: NOT YET VERIFIED in a live Databricks Free Edition workspace.
--
-- Parameter-binding instructions:
-- - `${catalog}` and `${schema_silver}` are identifier template placeholders
--   only. Validate them strictly against ^[A-Za-z_][A-Za-z0-9_]*$ before
--   rendering this SQL template. Never substitute untrusted user input.
-- - `:batch_query` in Query 8 is a Databricks SQL NAMED BOUND PARAMETER
--   (never raw string interpolation). Pass it via Databricks SQL parameters
--   or the Databricks SQL Connector parameter dict.

-- 1. Reconciliation check for latest Silver run: total == valid + invalid + duplicates
SELECT
  silver_run_id,
  processed_at,
  execution_status,
  total,
  valid,
  invalid,
  duplicates,
  (valid + invalid + duplicates) AS reconciled_total,
  (total = valid + invalid + duplicates) AS overall_reconciled,
  (documents_total = documents_valid + documents_invalid + documents_duplicates) AS docs_reconciled,
  (pages_total = pages_valid + pages_invalid + pages_duplicates) AS pages_reconciled,
  (batches_total = batches_valid + batches_invalid + batches_duplicates) AS batches_reconciled,
  missing_source_url,
  missing_date,
  missing_date_valid_docs,
  extraction_failures,
  document_extraction_failures,
  page_extraction_failures,
  batch_extraction_failures,
  submitted_documents,
  submitted_document_aliases,
  submitted_pages,
  submitted_batches,
  submitted_quarantine,
  inserted_documents,
  inserted_document_aliases,
  inserted_pages,
  inserted_batches,
  inserted_quarantine
FROM `${catalog}`.`${schema_silver}`.`silver_quality_metrics`
ORDER BY processed_at DESC
LIMIT 10;

-- 2. Required-field null check on silver_documents (expect 0 rows)
SELECT document_id, source_id, source_url, retrieved_at, file_hash, file_type
FROM `${catalog}`.`${schema_silver}`.`silver_documents`
WHERE document_id IS NULL
   OR source_id IS NULL
   OR source_url IS NULL
   OR retrieved_at IS NULL
   OR original_filename IS NULL
   OR file_hash IS NULL
   OR file_type IS NULL;

-- 3. Duplicate document identity or content hash check (expect 0 rows)
SELECT 'document_id' AS key_type, document_id AS key_value, COUNT(*) AS cnt
FROM `${catalog}`.`${schema_silver}`.`silver_documents`
GROUP BY document_id
HAVING COUNT(*) > 1
UNION ALL
SELECT 'file_hash' AS key_type, file_hash AS key_value, COUNT(*) AS cnt
FROM `${catalog}`.`${schema_silver}`.`silver_documents`
GROUP BY file_hash
HAVING COUNT(*) > 1;

-- 4. Duplicate page identity or (document_id, page_number) check (expect 0 rows)
SELECT page_id, COUNT(*) AS cnt
FROM `${catalog}`.`${schema_silver}`.`silver_pages`
GROUP BY page_id
HAVING COUNT(*) > 1;

SELECT document_id, page_number, COUNT(*) AS cnt
FROM `${catalog}`.`${schema_silver}`.`silver_pages`
GROUP BY document_id, page_number
HAVING COUNT(*) > 1;

-- 5. Orphan page / batch / alias relationship checks (expect 0 rows)
SELECT p.page_id, p.document_id, p.page_number
FROM `${catalog}`.`${schema_silver}`.`silver_pages` p
LEFT ANTI JOIN `${catalog}`.`${schema_silver}`.`silver_documents` d
  ON p.document_id = d.document_id;

SELECT b.batch_record_id, b.document_id, b.page_number
FROM `${catalog}`.`${schema_silver}`.`silver_batches` b
LEFT ANTI JOIN `${catalog}`.`${schema_silver}`.`silver_documents` d
  ON b.document_id = d.document_id;

SELECT a.alias_id, a.alias_document_id, a.canonical_document_id
FROM `${catalog}`.`${schema_silver}`.`silver_document_aliases` a
LEFT ANTI JOIN `${catalog}`.`${schema_silver}`.`silver_documents` d
  ON a.canonical_document_id = d.document_id;

-- 6. Required-field check on silver_batches (expect 0 rows)
SELECT batch_record_id, product_name, batch_number_normalized, manufacturer, document_id, page_number
FROM `${catalog}`.`${schema_silver}`.`silver_batches`
WHERE batch_record_id IS NULL
   OR product_name IS NULL
   OR batch_number_normalized IS NULL
   OR manufacturer IS NULL
   OR document_id IS NULL
   OR page_number IS NULL
   OR page_number < 1;

-- 7. Shared batch numbers across manufacturers (INFORMATIONAL — allowed, NOT an error)
SELECT
  batch_number_normalized,
  COUNT(DISTINCT manufacturer) AS distinct_manufacturers,
  COUNT(*) AS batch_records
FROM `${catalog}`.`${schema_silver}`.`silver_batches`
GROUP BY batch_number_normalized
HAVING COUNT(DISTINCT manufacturer) > 1
ORDER BY distinct_manufacturers DESC, batch_number_normalized;

-- 8. Exact normalized batch-number lookup using bound parameter `:batch_query`
--    Matches `ingestion.batch_extractor.normalize_batch_number()`:
--    - strips whitespace and punctuation separators (`-`, `_`, `/`, `.`, `,`)
--    - uppercases
--    - returns 0 rows for blank, non-alphanumeric, or placeholder values
--      ('N/A', 'NA', 'NIL', 'NONE', 'NULL', 'UNKNOWN', 'NOT AVAILABLE',
--       'NOT MENTIONED', 'NOT KNOWN', 'NOT SPECIFIED', 'TBA', 'TBD', '?', '-', '--')
WITH normalized_query AS (
  SELECT
    CASE
      WHEN :batch_query IS NULL THEN NULL
      WHEN LOWER(REGEXP_REPLACE(TRIM(:batch_query), '\\s+', ' ')) IN (
        '', '-', '--', 'na', 'n/a', 'nil', 'none', 'null', 'unknown',
        'not available', 'not mentioned', 'not known', 'not specified',
        'tba', 'tbd', '?'
      ) THEN NULL
      WHEN REGEXP_REPLACE(UPPER(REGEXP_REPLACE(TRIM(:batch_query), '[\\s\\-_/.,]+', '')), '[^A-Z0-9]', '') = ''
        THEN NULL
      ELSE UPPER(REGEXP_REPLACE(TRIM(:batch_query), '[\\s\\-_/.,]+', ''))
    END AS norm_value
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
  b.page_number,
  b.is_synthetic,
  d.source_url,
  d.original_filename
FROM `${catalog}`.`${schema_silver}`.`silver_batches` b
CROSS JOIN normalized_query q
LEFT JOIN `${catalog}`.`${schema_silver}`.`silver_documents` d
  ON b.document_id = d.document_id
WHERE q.norm_value IS NOT NULL
  AND b.batch_number_normalized = q.norm_value
ORDER BY LOWER(b.manufacturer), LOWER(b.product_name), b.document_id, b.page_number, b.batch_record_id;

-- 9. Quarantine inspection summary by entity_type and rejection_code
SELECT
  entity_type,
  rejection_code,
  COUNT(*) AS quarantined_count,
  MAX(quarantined_at) AS latest_quarantined_at
FROM `${catalog}`.`${schema_silver}`.`silver_quarantine`
GROUP BY entity_type, rejection_code
ORDER BY entity_type, quarantined_count DESC;
