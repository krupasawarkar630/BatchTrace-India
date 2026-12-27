## Summary
Describe what changed and why.

## Type of Change
- [ ] `feat`: New feature
- [ ] `fix`: Bug fix
- [ ] `docs`: Documentation
- [ ] `chore`: Tooling, CI, or housekeeping
- [ ] `test`: Tests
- [ ] `refactor`: Internal code refactor

## Verification
List exact commands run and actual results. Clearly distinguish local checks from checks requiring Databricks credentials or live deployment access.

- [ ] `python -m pip check`
- [ ] `python -m compileall -q app backend ingestion tests`
- [ ] `python -m backend.core.config --no-dotenv`
- [ ] `pytest`
- [ ] Databricks / live environment verification: *(state `NOT RUN` / `NOT VERIFIED` if unavailable)*

## Safety & Repository Checklist
- [ ] No `.env`, tokens, credentials, private workspace URLs, or personal data are included.
- [ ] No private local-only notes or ignored files are staged or included.
- [ ] `.env.example` contains placeholders only.
- [ ] Product scope disclaimer and `DEMO` vs `DATABRICKS` separation are preserved.
- [ ] No unverified Databricks execution, deployment, or CI results are claimed.
- [ ] Changes follow the modular-monolith architecture (no SQL in UI components).
