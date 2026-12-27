# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability, accidental secret exposure, or unsafe handling of untrusted documents in **BatchTrace India**, please **do not** open a public issue containing exploit details, credentials, or private workspace URLs.

Instead, report it privately to the repository maintainer via GitHub's private security advisory feature (if enabled on the repository) or directly to the project owner. Include:

- A concise description of the issue and affected file(s) or workflow(s).
- Steps to reproduce using **synthetic or non-sensitive** data only.
- Potential impact and any suggested remediation.

If a real token or credential is ever accidentally pushed to Git, **revoke and rotate it immediately** first — deleting it in a later commit does not remove it from Git history.

## Security Principles for This Project

- **No secrets in Git:** Never commit `.env` files, Databricks tokens, private keys, passwords, or private workspace identifiers.
- **Least privilege:** Use minimal required Databricks permissions and read-only GitHub Actions permissions (`contents: read`).
- **Parameterized SQL:** Never interpolate user input directly into SQL strings when database queries are introduced.
- **Untrusted external documents:** Treat uploaded/imported PDFs, CSVs, and spreadsheets as untrusted data. Never execute macros, embedded scripts, or active content.
- **Safe exports:** Guard CSV exports against spreadsheet formula injection and enforce row limits when export features are added.
- **No fabricated security guarantees:** Basic local checks and `.gitignore` rules reduce risk, but they do **not** replace GitHub Secret Scanning, Push Protection, or formal security audits.

## Scope Note

BatchTrace India is an early-stage project under active development. Do not store personal health information, confidential regulatory submissions, or production credentials in this repository.
