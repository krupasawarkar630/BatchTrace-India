# BatchTrace India — Local DEMO Deployment Guide

> **DEMO MODE — SYNTHETIC DATA ONLY**
>
> - All records displayed in `DEMO` mode are **fictional synthetic fixtures** (`is_synthetic=True`, `example.invalid` URLs).
> - `DEMO` mode **does not** query Databricks and **does not** require Databricks credentials.
> - `DEMO` mode **does not** establish live regulatory data connectivity and is **not** a deployed Databricks application.
> - `DEMO` mode never silently substitutes for `DATABRICKS` mode.

---

## 1. Prerequisites (Windows PowerShell)

- Python 3.11+ (verified locally on Python `3.12.10`).
- Local clone of `BatchTrace-India`.

## 2. Virtual Environment & Dependency Installation

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## 3. Configure `DEMO` Mode

`DEMO` is the safe default when `BATCHTRACE_MODE` is unset or set to `DEMO`:

```powershell
$env:BATCHTRACE_MODE = "DEMO"
```

Verify configuration safely without loading secrets:

```powershell
.\.venv\Scripts\python.exe -m backend.core.config --no-dotenv
```

## 4. Start the Streamlit Application

```powershell
.\.venv\Scripts\streamlit.exe run app/main.py
```

Open the local URL printed by Streamlit (typically `http://localhost:8501`).

## 5. Local Smoke-Test Checklist (`VERIFIED LOCALLY` via `pytest` & `AppTest`)

1. Application starts cleanly in `DEMO` mode with the persistent scope disclaimer visible.
2. `DEMO MODE` and `SYNTHETIC DATA` banners appear in the sidebar and main header.
3. **Overview** displays `3` synthetic documents, `2` represented sources, `5` batch records, charts, and `DEMO_ONLY` warehouse status.
4. **Document Explorer** searches and filters `demo_doc_001`–`demo_doc_003` cleanly.
5. **Batch Search** searches `SYN-402` and preserves all 4 distinct manufacturer/document rows.
6. **Document Details / Evidence** navigates pages 1–3, marks `example.invalid` as `RESERVED DEMO HOST (UNVERIFIED)`, and links batch-to-document evidence.
7. **Analytics** renders distributions and discloses `1` excluded missing-date document.
8. **CSV Export** downloads formula-injection-sanitized UTF-8 CSVs.
9. No Databricks credentials are required.

Run the automated local test suite anytime:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

## 6. Troubleshooting

- **Module import errors:** Run `streamlit run app/main.py` from the repository root with `.venv` activated.
- **Accidental `DATABRICKS` mode error:** Check `$env:BATCHTRACE_MODE` or a local `.env` file; set `$env:BATCHTRACE_MODE = "DEMO"` for local synthetic testing.
