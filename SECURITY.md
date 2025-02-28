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
- Secrets are never stored in the database or the repository. The
  environment variables the tool reads (`SOLVARA_DB`, `SOLVARA_ACTOR`,
  `SOLVARA_LOG*`, `SOLVARA_REQUEST_ID`, `SOLVARA_ERROR_REPORT*`,
  `SOLVARA_ERROR_LOG_KEEP`) carry paths, names and switches, never
  credentials.
- All SQL values are bound parameters; identifiers come only from
  closed allowlists. LIKE wildcards in search text are escaped.
- Money and energy input is parsed exactly with `Decimal`; fractional
  cents or watt-hours are refused rather than rounded silently.

## Supply chain

The runtime package has no dependencies; `uv.lock` pins the
dev/test/audit toolchain. CI audits that locked toolchain with
`pip-audit --strict` on every push and pull request and again
weekly on a schedule (new advisories land against pinned versions
without a commit here), keeping the JSON report as a build
artifact. Every third-party GitHub Action is pinned to a full
commit SHA, and workflows run with least-privilege permissions and
no persisted checkout credentials.

Tagged releases build the wheel and sdist, generate a CycloneDX
SBOM of the locked toolchain (`tools/sbom.py`, deterministic from
`uv.lock`), publish `SHA256SUMS` over the distributions and SBOM,
and sign build-provenance and SBOM attestations for the
distributions. Verify a download with
`gh attestation verify <file> --repo <owner>/solvara` and
`sha256sum --check SHA256SUMS`.

Report vulnerabilities to the maintainer listed in `pyproject.toml`.
