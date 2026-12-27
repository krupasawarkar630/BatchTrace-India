# BatchTrace India

Public regulatory medicine-document discovery and evidence platform.

**Current Status:** Milestone 3 — Git, GitHub and Contribution Workflow (collaboration docs, issue/PR templates, hardened `.gitignore`, and GitHub Actions CI configuration).
Search, ingestion, PDF/batch extraction, analytics, and Databricks integration are not implemented yet.

## Scope & Product Safety Disclaimer

BatchTrace India is a public regulatory document discovery and evidence platform only. It is **not**:

- A medicine-safety decision engine.
- A medical advice tool.
- A product authentication service.
- A substitute for official regulator guidance.
- A system that decides whether a person should consume or use a medicine.

Search results reflect only the sources and documents currently indexed. Absence from the indexed dataset must never be treated as proof of safety, approval, or non-existence. Synthetic demonstration records (when added in later milestones) will be explicitly labeled and must never be represented as real regulatory findings.

## Features

**Implemented today (Milestones 1–3):**
- Modular-monolith repository skeleton (`app/`, `backend/`, `ingestion/`, `databricks/`, `data/demo/`, `tests/`).
- Safe environment-based configuration (`backend/core/config.py`) with `DEMO` vs `DATABRICKS` validation, `.env` parsing without overriding process env vars, and a safe cross-platform check CLI (`python -m backend.core.config`).
- Truthful service status module (`backend/core/status.py`) that never fakes Databricks connectivity or freshness.
- Minimal Streamlit entry point (`app/main.py`) showing product name, scope disclaimer, mode, and status.
- Unit and smoke tests (`pytest`) including Streamlit `AppTest` checks.
- Contribution docs, issue/PR templates, and Python 3.12 GitHub Actions CI workflow definition (CI status must be verified on GitHub after pushing).

**Planned (later milestones):**
- Official public data-source register and manual file-import pipeline.
- PDF page extraction and medicine batch-level table extraction.
- Databricks Lakehouse Bronze → Silver → Gold pipeline (PySpark + Delta Lake + Databricks SQL).
- Search, evidence, analytics, safe CSV export, and pipeline health services.
- Full multi-page Streamlit UI and verified deployment (subject to Databricks Free Edition capabilities).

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
docs/                   Project documentation
.github/
  ISSUE_TEMPLATE/       Bug report and feature request templates
  pull_request_template.md
  workflows/ci.yml      GitHub Actions CI workflow (Python 3.12)
screenshots/            Real application/workspace screenshots only
.env.example            Placeholder-only environment template (copy to `.env`, never commit `.env`)
CONTRIBUTING.md         Contribution workflow, branching, and commit conventions
CODE_OF_CONDUCT.md      Collaboration rules
SECURITY.md             Vulnerability reporting and secret-safety guidance
```

## Local Development Setup

Requires **Python 3.11+** (verified locally on **Python 3.12.10**, Windows; CI targets **Python 3.12**).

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
   python -m backend.core.config --no-dotenv
   ```
   *Note:* `--no-dotenv` intentionally skips loading the local `.env` file and validates process environment variables only (useful for isolated checks and CI). To load your local `.env`, run `python -m backend.core.config` without `--no-dotenv`.
6. **Run dependency, syntax, and automated tests:**
   ```powershell
   python -m pip check
   python -m compileall -q app backend ingestion tests
   pytest
   ```
7. **Run the Streamlit app (defaults to `DEMO` mode):**
   ```powershell
   streamlit run app/main.py
   ```
   To inspect `DATABRICKS` mode validation without connecting or falling back to `DEMO`:
   ```powershell
   $env:BATCHTRACE_MODE = "DATABRICKS"
   python -m backend.core.config --no-dotenv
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
   python -m backend.core.config --no-dotenv
   ```
   *Note:* `--no-dotenv` intentionally skips loading the local `.env` file and validates process environment variables only (useful for isolated checks and CI). To load your local `.env`, run `python -m backend.core.config` without `--no-dotenv`.
6. **Run dependency, syntax, and automated tests:**
   ```bash
   python -m pip check
   python -m compileall -q app backend ingestion tests
   pytest
   ```
7. **Run the Streamlit app (defaults to `DEMO` mode):**
   ```bash
   streamlit run app/main.py
   ```
   To inspect `DATABRICKS` mode validation without connecting or falling back to `DEMO`:
   ```bash
   BATCHTRACE_MODE=DATABRICKS python -m backend.core.config --no-dotenv
   BATCHTRACE_MODE=DATABRICKS streamlit run app/main.py
   ```

## Configuration & Modes

Configuration is loaded from process environment variables, with optional fallback to a local `.env` file (process environment variables always take precedence over `.env`). Secret tokens are intentionally excluded from `AppConfig` and never logged or displayed.

| Mode | Credentials Required | Behavior |
| --- | --- | --- |
| `DEMO` (default) | None | Starts locally with no Databricks connection. No real regulatory records are loaded yet. |
| `DATABRICKS` | `DATABRICKS_HOST`, `DATABRICKS_HTTP_PATH` | Fails validation with an actionable message if required variables are missing or contain placeholders. Never falls back to synthetic `DEMO` data and never claims connectivity is verified without a real query. |

See [`.env.example`](.env.example) for the complete placeholder list.

## Data Provenance & Licensing Approach

No official public regulatory data sources have been registered or ingested yet (scheduled for Milestone 5). Planned rules require documenting official URLs, reuse licenses/terms, access restrictions, retrieval timestamps, SHA-256 content hashes, and exact page references for every imported document. Synthetic demonstration records will remain clearly labeled.

## Testing & CI

- Local automated tests run via `pytest` (unit, smoke, config validation, and Streamlit `AppTest` checks).
- No formatter/linter (e.g., `ruff`) is configured in `requirements.txt` yet; `python -m compileall -q app backend ingestion tests` checks Python syntax.
- [`.github/workflows/ci.yml`](.github/workflows/ci.yml) defines GitHub Actions checks for `push` and `pull_request` on `main` using Python `3.12` and `permissions: contents: read` (`pip check`, `compileall`, `python -m backend.core.config --no-dotenv`, `pytest`). Remote CI execution is **not** confirmed until an actual run passes on GitHub.

## Deployment

Deployment is **not** implemented or verified yet. The planned target is Databricks Apps (subject to verified Databricks Free Edition availability, permissions, quotas, and sharing limits), with local `DEMO` mode as a fallback.

## Contributing, Security & Secret Hygiene

- See [CONTRIBUTING.md](CONTRIBUTING.md) for branch naming, Conventional Commits, and pull request workflow.
- See [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) and [SECURITY.md](SECURITY.md) for community and vulnerability reporting guidelines.
- Always stage explicit file paths and review `git diff --cached` before committing. Note that `.gitignore` rules and manual reviews do **not** replace GitHub Secret Scanning or Push Protection — enable those on GitHub where available.

### Git Repository Setup Reference (new clones / forks)

For a brand-new repository from scratch, use placeholder remotes:

```bash
git init
git add -- <explicit-file-paths>
git commit -m "chore: initial commit"
git branch -M main
git remote add origin <your-github-repo-url>
git push -u origin main
```

## Limitations (Milestone 3)

- Only repository foundation, local environment setup, configuration validation, collaboration/CI templates, truthful status reporting, minimal Streamlit shell, and unit/smoke tests exist.
- Live Databricks connectivity and Free Edition capabilities have **not** been tested or verified.
- GitHub Actions CI has **not** executed on GitHub yet for `.github/workflows/ci.yml`.
- No official public data sources have been registered or ingested yet.
- Repository-side GitHub settings (branch protection, Secret Scanning, Push Protection) must be checked and enabled in the GitHub UI.

## License

MIT License — see [LICENSE](LICENSE). Replace `<COPYRIGHT_HOLDER>` in `LICENSE` with your chosen copyright holder name before publishing.
