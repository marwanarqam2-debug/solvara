"""Schema migration version 52, second half.

Split verbatim from ``migrations_latest_52`` so each module stays
small; the aggregator concatenates the statement halves
in original order and the registry sequence is unchanged.
"""

from __future__ import annotations

LATEST_52_B_STATEMENTS: tuple[str, ...] = (
    "CREATE INDEX sl_batch_modules_idx" " ON sl_batch_modules(batch_id)",
    """
            CREATE TABLE sl_deployments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES sl_batches(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                customer TEXT NOT NULL,
                installed_on TEXT,
                contracted_capacity_wh INTEGER NOT NULL
                    CHECK (contracted_capacity_wh > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','suspended','decommissioned',
                     'returned')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status = 'planned' OR installed_on IS NOT NULL)
            )
            """,
    "CREATE INDEX sl_deployments_idx" " ON sl_deployments(batch_id, status)",
    """
            CREATE TABLE sl_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                deployment_id INTEGER NOT NULL REFERENCES sl_deployments(id),
                kind TEXT NOT NULL CHECK (kind IN ('sale','lease')),
                counterparty TEXT NOT NULL,
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                price_cents INTEGER NOT NULL CHECK (price_cents > 0),
                deposit_cents INTEGER NOT NULL CHECK (deposit_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
    "CREATE INDEX sl_contracts_idx" " ON sl_contracts(deployment_id, status, starts_on)",
    """
            CREATE TABLE sl_warranties (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                deployment_id INTEGER NOT NULL REFERENCES sl_deployments(id),
                provider TEXT NOT NULL,
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                coverage_bp INTEGER NOT NULL
                    CHECK (coverage_bp BETWEEN 1 AND 10000),
                capacity_floor_bp INTEGER NOT NULL
                    CHECK (capacity_floor_bp BETWEEN 1 AND 10000),
                claim_limit_cents INTEGER NOT NULL
                    CHECK (claim_limit_cents > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
    "CREATE INDEX sl_warranties_idx" " ON sl_warranties(deployment_id, status, ends_on)",
    """
            CREATE TABLE sl_warranty_claims (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                warranty_id INTEGER NOT NULL REFERENCES sl_warranties(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('capacity_shortfall','defect','safety')),
                claimed_on TEXT NOT NULL,
                measured_soh_bp INTEGER NOT NULL
                    CHECK (measured_soh_bp BETWEEN 0 AND 10000),
                claimed_cents INTEGER NOT NULL CHECK (claimed_cents > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('reported','under_review','approved','rejected',
                     'paid','closed')),
                created_by TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                paid_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (decided_on IS NULL OR decided_on >= claimed_on),
                CHECK (status != 'paid' OR paid_on IS NOT NULL),
                CHECK (paid_on IS NULL OR paid_on >= claimed_on)
            )
            """,
    "CREATE INDEX sl_warranty_claims_idx" " ON sl_warranty_claims(warranty_id, status, claimed_on)",
    """
            CREATE TABLE sl_incidents (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pack_id INTEGER REFERENCES sl_packs(id),
                deployment_id INTEGER REFERENCES sl_deployments(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('thermal','swelling','leak','short_circuit','fire',
                     'mechanical')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                detected_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('reported','investigating','contained','resolved',
                     'closed')),
                contained_on TEXT,
                closed_by TEXT,
                closed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((pack_id IS NULL) != (deployment_id IS NULL)),
                CHECK (contained_on IS NULL OR contained_on >= detected_on),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK (closed_on IS NULL OR closed_on >= detected_on)
            )
            """,
    "CREATE INDEX sl_incidents_idx" " ON sl_incidents(status, severity, detected_on)",
    """
            CREATE TABLE sl_dispositions (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pack_id INTEGER NOT NULL REFERENCES sl_packs(id),
                method TEXT NOT NULL CHECK (method IN
                    ('recycling','energy_recovery','hazardous_disposal')),
                occurred_on TEXT NOT NULL,
                mass_grams INTEGER NOT NULL CHECK (mass_grams > 0),
                recovered_bp INTEGER NOT NULL
                    CHECK (recovered_bp BETWEEN 0 AND 10000),
                proceeds_cents INTEGER NOT NULL CHECK (proceeds_cents >= 0),
                cost_cents INTEGER NOT NULL CHECK (cost_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'confirmed') = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= occurred_on)
            )
            """,
    "CREATE INDEX sl_dispositions_idx" " ON sl_dispositions(pack_id, status, occurred_on)",
    "CREATE UNIQUE INDEX sl_deployments_live_idx"
    " ON sl_deployments(batch_id)"
    " WHERE status IN ('planned','active','suspended')",
)
