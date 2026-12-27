# Contributing to BatchTrace India

Thank you for contributing to **BatchTrace India**. Please keep every change small, verifiable, honest about what was executed, and aligned with the project's public-document discovery scope.

## Scope & Safety Rules

BatchTrace India is a public regulatory document discovery and evidence platform **only**. Contributions must **not**:

- Present the app as medical advice, a medicine-safety decision engine, or a product authentication tool.
- Treat absence from the indexed dataset as proof of safety, approval, or non-existence.
- Fabricate regulatory sources, metadata, page references, execution proof, benchmarks, or screenshots.
- Silently fall back to synthetic `DEMO` records when `DATABRICKS` mode is active.

## Branch Naming Convention

Create a short, lowercase, hyphen-separated branch from `main`:

- `feat/<short-topic>` — new feature or milestone capability (e.g., `feat/pdf-page-extraction`)
- `fix/<short-topic>` — bug fix (e.g., `fix/dotenv-cli-isolation`)
- `docs/<short-topic>` — documentation updates (e.g., `docs/contribution-workflow`)
- `chore/<short-topic>` — tooling, CI, dependencies, housekeeping (e.g., `chore/github-ci-workflow`)
- `test/<short-topic>` — test additions or refactors (e.g., `test/config-validation`)

## Commit Message Convention

Use Conventional Commits:

```text
<type>: <concise imperative summary>
```

Common types: `feat`, `fix`, `docs`, `chore`, `test`, `refactor`, `ci`. Keep the subject concise, lowercase after the colon, and without a trailing period.

## Local Workflow

1. Sync `main` and create a branch:
   ```powershell
   git checkout main
   git pull origin main
   git checkout -b feat/your-topic
   ```
   *(On macOS/Linux the Git commands are identical.)*

2. Make minimal, coherent changes following the modular-monolith architecture (`app/` → `backend/services/` → `backend/repositories/`). Do not place SQL directly inside UI components.

3. Run local checks before committing:
   ```powershell
   python -m pip check
   python -m compileall -q app backend ingestion tests
   python -m backend.core.config --no-dotenv
   pytest
   ```

4. Stage files explicitly and review what will be committed:
   ```powershell
   git status
   git add -- <explicit-file-paths>
   git diff --cached --name-only
   git diff --cached
   ```

5. Commit, push your branch, and open a Pull Request targeting `main`:
   ```powershell
   git commit -m "feat: describe your change"
   git push -u origin feat/your-topic
   ```

6. Wait for GitHub Actions CI checks to run and pass on the PR, review the diff carefully, then merge. After merging, delete the local branch and pull `main`.

## Secret-Safety Practices

- Never commit `.env` files, tokens, private keys, passwords, private workspace URLs, or personal data.
- Never paste credentials into issues, pull requests, commit messages, or screenshots.
- Keep `.env.example` limited to blank values and angle-bracket placeholders.
- Keep local raw downloads/exports inside gitignored folders (`data/raw/`, `data/processed/`, `data/quarantine/`, `data/exports/`, `data/uploads/`).
- Review `git diff --cached` before every commit.
- Note: Manual reviews and basic pattern checks are helpful reminders only — they do **not** replace dedicated tools such as GitHub Secret Scanning and Push Protection.

## Testing & Verification Honesty

- Clearly separate checks that actually ran locally from checks that require Databricks credentials or live deployment access.
- Mark unexecuted Databricks integration tests or workspace steps honestly as skipped, `NOT VERIFIED`, or `BLOCKED`.
- Add only real screenshots captured from an actual running environment to `screenshots/`.
- See [SECURITY.md](SECURITY.md) for reporting vulnerabilities and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) for collaboration standards.
