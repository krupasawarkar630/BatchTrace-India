# BatchTrace India

Public regulatory medicine-document discovery and evidence platform.

**Current Status:** Milestone 2 — Local Development Environment (reproducible local setup and safe configuration validation).  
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

```text
Streamlit UI (app/)
    └── Python Services (backend/services/)       [planned]
            └── Repository Adapters (backend/repositories/)  [planned]
                    ├── Local DEMO Repository (synthetic)     [planned]
                    └── Databricks SQL Warehouse (Gold/Silver) [planned]
```

Docker is **not** required for local development.

## Repository Structure

```text
app/                    Streamlit entry point (main.py)
  pages/                Application pages (later milestones)
  components/           Reusable UI components (later milestones)
backend/
  core/                 Configuration loading, validation, and truthful service status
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
.env.example            Placeholder-only environment template (copy to `.env`, never commit `.env`)
```

## Local Development Setup

Requires **Python 3.11+** (verified locally on **Python 3.12.10**, Windows).

### Windows (PowerShell)

1. **Check Python version:**
   ```powershell
   python --version
   ```
2. **Create and activate a virtual environment:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
   *(If PowerShell blocks activation scripts, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` or invoke `.\.venv\Scripts\python.exe` directly.)*
3. **Install dependencies:**
   ```powershell
   python -m pip install --upgrade pip
   python -m pip install -r requirements.txt
   ```
4. **Create your local `.env` from the placeholder template (optional for `DEMO` mode):**
   ```powershell
   Copy-Item .env.example .env
   ```
   `.env` is ignored by Git. Never commit `.env` or real credentials.
5. **Run the safe configuration check (does not print secrets or verify live Databricks connectivity):**
   ```powershell
   python -m backend.core.config
   ```
6. **Run automated tests:**
   ```powershell
   pytest
   ```
7. **Run formatting / lint / syntax checks:**
   No formatter or linter package is configured in `requirements.txt` yet. Verify Python syntax with the standard library:
   ```powershell
   python -m compileall -q app backend ingestion tests
   ```
8. **Run the Streamlit app (defaults to `DEMO` mode):**
   ```powershell
   streamlit run app/main.py
   ```
   To inspect `DATABRICKS` mode validation without connecting or falling back to `DEMO`:
   ```powershell
   $env:BATCHTRACE_MODE = "DATABRICKS"
   python -m backend.core.config
   streamlit run app/main.py
   ```
   Reset back to `DEMO` in the same shell:
   ```powershell
   $env:BATCHTRACE_MODE = "DEMO"
   ```

### macOS / Linux (Bash / Zsh)

1. **Check Python version:**
   ```bash
   python3 --version
   ```
2. **Create and activate a virtual environment:**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```
3. **Install dependencies:**
   ```bash
   python -m pip install --upgrade pip
   python -m pip install -r requirements.txt
   ```
4. **Create your local `.env` from the placeholder template (optional for `DEMO` mode):**
   ```bash
   cp .env.example .env
   ```
   `.env` is ignored by Git. Never commit `.env` or real credentials.
5. **Run the safe configuration check (does not print secrets or verify live Databricks connectivity):**
   ```bash
   python -m backend.core.config
   ```
6. **Run automated tests:**
   ```bash
   pytest
   ```
7. **Run formatting / lint / syntax checks:**
   No formatter or linter package is configured in `requirements.txt` yet. Verify Python syntax with the standard library:
   ```bash
   python -m compileall -q app backend ingestion tests
   ```
8. **Run the Streamlit app (defaults to `DEMO` mode):**
   ```bash
   streamlit run app/main.py
   ```
   To inspect `DATABRICKS` mode validation without connecting or falling back to `DEMO`:
   ```bash
   BATCHTRACE_MODE=DATABRICKS python -m backend.core.config
   BATCHTRACE_MODE=DATABRICKS streamlit run app/main.py
   ```

## Configuration & Modes

Configuration is loaded from process environment variables, with optional fallback to a local `.env` file (process environment variables always take precedence over `.env`). Secret tokens are intentionally excluded from `AppConfig` and never logged or displayed.

| Mode | Credentials Required | Behavior |
| --- | --- | --- |
| `DEMO` (default) | None | Starts locally with no Databricks connection. No real regulatory records are loaded yet. |
| `DATABRICKS` | `DATABRICKS_HOST`, `DATABRICKS_HTTP_PATH` | Fails validation with an actionable message if required variables are missing or contain placeholders. Never falls back to synthetic `DEMO` data and never claims connectivity is verified without a real query. |

See [`.env.example`](.env.example) for the complete placeholder list.

## Limitations (Milestone 2)

- Only repository foundation, local environment setup, safe configuration validation, truthful status reporting, minimal Streamlit shell, and unit/smoke tests exist.
- Live Databricks connectivity has **not** been tested or verified.
- No Databricks Free Edition capabilities have been verified yet.
- No official public data sources have been registered or ingested yet.
- No formatter/linter (e.g., `ruff`) or CI workflow is configured yet (scheduled for later milestones).

## License

MIT License — see [LICENSE](LICENSE). Replace `<COPYRIGHT_HOLDER>` in `LICENSE` with your chosen copyright holder name before publishing.
