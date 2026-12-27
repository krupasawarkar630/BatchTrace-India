# BatchTrace India

Public regulatory medicine-document discovery and evidence platform.

**Current Status:** Milestone 1 — Zero-to-One Repository Foundation only.  
Search, ingestion, PDF/batch extraction, analytics, and Databricks integration are not implemented yet.

## Scope & Product Safety Disclaimer

BatchTrace India is a public regulatory document discovery and evidence platform only. It is **not**:

- A medicine-safety decision engine.
- A medical advice tool.
- A product authentication service.
- A substitute for official regulator guidance.
- A system that decides whether a person should consume or use a medicine.

Search results reflect only the sources and documents currently indexed. Absence from the indexed dataset must never be treated as proof of safety, approval, or non-existence. Synthetic demonstration records (when added in later milestones) will be explicitly labeled and must never be represented as real regulatory findings.

## Architecture

BatchTrace India follows a **modular-monolith** architecture:

```
Streamlit UI (app/)
    └── Python Services (backend/services/)       [planned]
            └── Repository Adapters (backend/repositories/)  [planned]
                    ├── Local DEMO Repository (synthetic)     [planned]
                    └── Databricks SQL Warehouse (Gold/Silver) [planned]
```

## Repository Structure

```text
app/                    Streamlit entry point (main.py)
  pages/                Application pages (later milestones)
  components/           Reusable UI components (later milestones)
backend/
  core/                 Configuration and truthful service status
  services/             Business/application services (later milestones)
  repositories/         Data repository adapters (later milestones)
ingestion/              Public document ingestion & extraction (later milestones)
databricks/             PySpark notebooks and SQL scripts (later milestones)
data/
  demo/                 Synthetic demo dataset (later milestones)
tests/
  unit/                 Unit and smoke tests
  integration/          Integration tests (later milestones)
  e2e/                  End-to-end tests (later milestones)
docs/                   Project playbook and documentation
.github/workflows/      CI workflows (later milestones)
screenshots/            Real application/workspace screenshots only
```

## Quick Start (Milestone 1)

Requires Python 3.11+ (tested locally on Python 3.12).

### Windows (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
pytest
streamlit run app/main.py
```

By default, the app starts in `DEMO` mode (no Databricks credentials required). To test `DATABRICKS` mode status reporting without faking a connection:

```powershell
$env:BATCHTRACE_MODE = "DATABRICKS"
streamlit run app/main.py
```

## Modes

- **DEMO (default):** Runs locally without Databricks credentials. No real regulatory records are loaded in Milestone 1.
- **DATABRICKS:** Requires explicit workspace configuration (`DATABRICKS_HOST`, `DATABRICKS_HTTP_PATH`). Never silently falls back to synthetic data and never reports a connection as verified until a live query succeeds.

## Limitations (Milestone 1)

- Only the repository skeleton, basic configuration, truthful status module, minimal Streamlit shell, and smoke tests exist.
- No Databricks Free Edition capabilities have been verified yet.
- No official public data sources have been registered or ingested yet.

## License

MIT License — see [LICENSE](LICENSE). Replace `<COPYRIGHT_HOLDER>` in `LICENSE` with your chosen copyright holder name before publishing.
