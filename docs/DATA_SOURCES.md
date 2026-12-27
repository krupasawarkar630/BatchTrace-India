# Official Data Source Register & Acquisition Policy

This document tracks **real** public regulatory data sources evaluated for **BatchTrace India**, their access/reuse conditions, and the safeguards governing manual import and future source adapters.

> **Honesty Rule:** Do **not** invent official URLs, APIs, reuse licenses, update frequencies, or permissions. Unverified or permission-required sources must **never** be automatically scraped.

---

## 1. Current Source Register Summary

Machine-readable source of truth: [`data/sources/source_register.json`](../data/sources/source_register.json)
Last checked: **2026-12-27** (reachability and policy pages only — **no regulatory alert PDFs were downloaded or ingested**).

| `source_id` | Regulator | Landing Page | Listing URL | Permitted Access | Formats | Pub. Date Availability | Update Frequency | Verification Status | Auto Ingestion |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | :---: |
| `cdsco_drug_alerts` | Central Drugs Standard Control Organization (CDSCO), MoHFW, Govt. of India | `https://cdsco.gov.in/opencms/opencms/en/Home/` (`HTTP 200`) | `https://cdsco.gov.in/opencms/opencms/en/Notifications/Alerts/` (`HTTP 200`) | `manual_only_pending_permission` | `PDF` *(1 link observed on listing check; full archive unverified)* | `NOT_VERIFIED` | `NOT_VERIFIED` | **`PERMISSION_REQUIRED`** | **No** |
| `ipc_pvpi` | Indian Pharmacopoeia Commission (IPC), Govt. of India | `https://ipc.gov.in/` (`HTTP 500`) | `null` (`NOT_VERIFIED`) | `none_excluded` | None verified | `NOT_VERIFIED` | `NOT_VERIFIED` | **`NOT_VERIFIED`** | **No** |

### Detailed Verification Notes

#### `cdsco_drug_alerts` — Excluded from Automatic Ingestion (`PERMISSION_REQUIRED`)
- **Official links directly observed on CDSCO homepage (`2026-12-27`):**
  - Landing page: `https://cdsco.gov.in/opencms/opencms/en/Home/` (`HTTP 200`)
  - Notifications/Alerts: `https://cdsco.gov.in/opencms/opencms/en/Notifications/Alerts/` (`HTTP 200`)
  - Latest Alerts (alternate link seen on homepage): `https://cdsco.gov.in/opencms/opencms/en/Latest-Alerts/` (`HTTP 200`)
  - Copyright Policy: `https://cdsco.gov.in/opencms/opencms/en/Copyright-Policy/` (`HTTP 200`)
  - Terms & Conditions: `https://cdsco.gov.in/opencms/opencms/en/terms_conditions/` (`HTTP 200`)
  - Contact Us: `https://cdsco.gov.in/opencms/opencms/en/About-us/contact-us/`
  - Help: `https://cdsco.gov.in/opencms/opencms/en/help/`
  - Disclaimer: `https://cdsco.gov.in/opencms/opencms/en/disclaimer/`
  - Hyper Linking Policy: `https://cdsco.gov.in/opencms/opencms/en/Hyperlink/`
  - Privacy Policy: `https://cdsco.gov.in/opencms/opencms/en/privacy-policy/`
- **Verbatim Copyright Policy finding:**
  > *"The contents of this website may not be reproduced partially or fully, without due permission from Central Drugs Standard Control Organization, Govt. of India. If referred to as a part of another publication, the source must be appropriately acknowledged. The contents of this website can not be used in any misleading or objectionable context."*
- **`robots.txt` check:** `https://cdsco.gov.in/robots.txt` returned **`HTTP 404 Not Found`** on `2026-12-27`. Absence of `robots.txt` does **not** grant permission for automated scraping.
- **Why excluded from automatic ingestion:** CDSCO's Copyright Policy explicitly states due permission is required before reproducing website contents partially or fully. Full Terms & Conditions and Disclaimer pages should also be manually reviewed by the project owner. Automatic scraping is **disabled**.
- **Manual import rule:** `ingestion/manual_import.py` blocks importing under `cdsco_drug_alerts` unless the caller supplies auditable permission evidence: `permission_confirmed=True`, a non-empty `permission_reference`, and a valid `YYYY-MM-DD` `permission_confirmed_date`. All three are persisted in the provenance sidecar.

#### `ipc_pvpi` — Excluded from Automatic Ingestion (`NOT_VERIFIED`)
- Both `https://ipc.gov.in/` and `https://ipc.gov.in/robots.txt` returned **`HTTP 500 Internal Server Error`** on `2026-12-27`.
- Because official pages, terms, reuse permissions, and contact links could not be inspected, this source is strictly **`NOT_VERIFIED`** and blocked from both automatic ingestion and manual import until directly verified.

---

## 2. Source Register Entry Template (For Future Official Sources)

Copy this template into `data/sources/source_register.json` **only** after verifying the official source directly:

```json
{
  "source_id": "<lowercase_snake_case_id>",
  "regulator": "<official regulator or organization name>",
  "official_landing_page_url": "https://<official-domain>/",
  "document_listing_url": "https://<official-domain>/<listing-path>",
  "permitted_access_method": "manual_only_pending_permission | manual_permitted | official_download | documented_api | none_excluded",
  "file_formats": ["PDF"],
  "publication_date_availability": "<documented format or NOT_VERIFIED>",
  "retrieval_date": "YYYY-MM-DD",
  "terms_license_reuse_notes": "<exact checked terms/license summary and URL>",
  "robots_access_restrictions": "<checked robots.txt status, rate limits, auth/CAPTCHA notes>",
  "update_frequency": "<officially documented frequency or NOT_VERIFIED>",
  "contact_help_page": "https://<official-domain>/<contact-or-help>",
  "verification_status": "VERIFIED | PERMISSION_REQUIRED | NOT_VERIFIED",
  "auto_ingestion_allowed": false
}
```

> **Fail-Closed Rule:** `ingestion/sources.py` rejects any record where `auto_ingestion_allowed` is `true` while `verification_status` is not `VERIFIED`.

---

## 3. Data Acquisition Methods (Prompt 5 Scope)

1. **Manual Permitted File Import (`ingestion/manual_import.py`)** — Reliable initial route:
   - Accepts an already-downloaded local file (`source_path`) with explicit provenance (`source_id`, original official `source_url`, UTC `retrieved_at`, optional `publication_date`, optional `source_document_id`, optional `notes`).
   - Enforces source-register lookup, safe `source_id` validation (`^[a-z0-9][a-z0-9_-]*$`), and fail-closed permission checks:
     - `VERIFIED`: manual import permitted (`permission_reference` and `permission_confirmed_date` remain `null` when omitted; if a date is supplied, it must be a valid `YYYY-MM-DD` calendar date).
     - `PERMISSION_REQUIRED`: blocked unless **all three** auditable fields are provided: `permission_confirmed=True`, a non-empty `permission_reference` (e.g., approval letter/email/ticket ID — never invented), and a valid `YYYY-MM-DD` `permission_confirmed_date`.
     - `NOT_VERIFIED` or `none_excluded`: unconditionally blocked with `SourcePermissionError`, even if all permission fields are supplied.
   - Validates `source_url` uses `http://` or `https://` and never fabricates missing dates, titles, or URLs.
   - Copies the file into `<destination_dir>/<source_id>/` without modifying or executing the original, rejects overwriting an existing file silently, and writes a JSON provenance sidecar (`<filename>.provenance.json`) with `"is_synthetic": false` and `"acquisition_method": "manual_import"`.
   - Keep real local downloads inside gitignored directories (e.g., `data/raw/`). Never mix synthetic demo records with real imports.

2. **Optional Source Adapter Interface (`ingestion/adapters.py`)** — Contract only:
   - Defines `SourceAdapter` (abstract base class) and `AcquiredDocument` provenance record for **future** verified official sources or documented APIs.
   - Enforces fail-closed invariants: `ensure_auto_acquisition_allowed(source)`, `respect_robots_txt = True`, `allow_auth_bypass = False`, `allow_captcha_bypass = False`, and configurable `min_request_interval_seconds`.
   - **No live scraper is implemented** in Prompt 5 because zero sources currently meet `VERIFIED` + `auto_ingestion_allowed=true`.

> **Boundary with Prompt 6:** SHA-256 content hashing, MIME/content-signature validation, configurable max file-size checks, duplicate-hash detection, read-only archival, and quarantine routing are scheduled for **Prompt 6** (`File Ingestion Engine`) and are not implemented here.

---

## 4. Access Compliance & Security Rules

- Never scrape unverified or permission-required websites.
- Never bypass authentication, CAPTCHA, rate limits, or access controls.
- Never execute macros, embedded scripts, or active content from imported files.
- Never store downloaded real regulatory PDFs in Git (`data/raw/` is gitignored).
- Never represent synthetic test fixtures or `DEMO` data as real regulatory records.

---

## 5. Owner Actions Required Before Real Data Acquisition

1. **CDSCO permission & full policy review:** Manually review CDSCO's full Terms & Conditions, Disclaimer, and Hyper Linking Policy pages, and determine whether formal written permission is needed before storing, processing, or redistributing CDSCO alert PDFs in a competition app or public repo.
2. **Identify additional open-license official sources (optional):** If desired, inspect official open-data portals or State Drug Control portals and verify their exact reuse license, `robots.txt`, and update frequency before adding them to `data/sources/source_register.json`.
3. **Re-check IPC availability:** Re-check `https://ipc.gov.in/` manually when the portal recovers from `HTTP 500`.
4. **Update `verification_status` honestly:** Change a source from `PERMISSION_REQUIRED` or `NOT_VERIFIED` to `VERIFIED` only after direct inspection and documented evidence.
