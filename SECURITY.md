# Security

Solvara is a local, single-operator tool. It makes no network calls and
stores everything in one SQLite database file created with `0600`
permissions; backups are written with the same permissions.

- Every mutation requires a non-blank `--actor` and is recorded in the
  audit trail inside the same transaction. Actor names are attribution,
  not authentication: anyone with write access to the database file can
  act as any actor. Protect the file with filesystem permissions.
- When user accounts are registered, role checks (admin/operator/viewer)
  are enforced on writes, including segregation-of-duties rules where a
  workflow requires a second person. This is still attribution-grade
  control, not a substitute for operating-system access control.
- Secrets are never stored in the database or the repository. The tool
  reads only `SOLVARA_DB` and `SOLVARA_ACTOR` from the environment.
- All SQL values are bound parameters; identifiers come only from
  closed allowlists. LIKE wildcards in search text are escaped.
- Money and energy input is parsed exactly with `Decimal`; fractional
  cents or watt-hours are refused rather than rounded silently.

Report vulnerabilities to the maintainer listed in `pyproject.toml`.
