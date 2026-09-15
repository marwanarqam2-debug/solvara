"""Schema migrations (versions 62-64), split from ``migrations_latest``.

Append-only and verbatim: ``migrations_latest`` concatenates the split
modules in version order; shipped migrations are never
edited in place.
"""

from __future__ import annotations

from solvara.migrations_latest_63_64 import LATEST_63_64_MIGRATIONS

_LATEST_62_64_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        62,
        (
            """
            CREATE TABLE ix_requests (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                applicant TEXT NOT NULL,
                technology TEXT NOT NULL CHECK (technology IN
                    ('solar','wind','storage','hybrid','hydro',
                     'geothermal','other')),
                capacity_w INTEGER NOT NULL CHECK (capacity_w > 0),
                export_w INTEGER NOT NULL CHECK (export_w > 0),
                voltage_tenths_kv INTEGER NOT NULL
                    CHECK (voltage_tenths_kv > 0),
                poi_name TEXT NOT NULL,
                cluster TEXT NOT NULL,
                submitted_on TEXT NOT NULL,
                target_cod_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','submitted','in_study','agreement',
                     'connected','withdrawn','rejected')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (export_w <= capacity_w),
                CHECK (target_cod_on > submitted_on)
            )
            """,
            "CREATE INDEX ix_requests_queue_idx"
            " ON ix_requests(cluster, status, submitted_on, code)",
            "CREATE INDEX ix_requests_site_idx ON ix_requests(site_id, status)",
            """
            CREATE TABLE ix_studies (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                request_id INTEGER NOT NULL REFERENCES ix_requests(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('feasibility','system_impact','facilities')),
                started_on TEXT NOT NULL,
                due_on TEXT NOT NULL,
                cost_cents INTEGER NOT NULL CHECK (cost_cents >= 0),
                estimated_upgrade_cents INTEGER
                    CHECK (estimated_upgrade_cents >= 0),
                max_export_w INTEGER CHECK (max_export_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','waived',
                     'cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (due_on >= started_on),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed') = (completed_by IS NOT NULL)),
                CHECK (completed_on IS NULL OR completed_on >= started_on)
            )
            """,
            "CREATE INDEX ix_studies_idx ON ix_studies(request_id, kind, status)",
            """
            CREATE TABLE ix_deposits (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                request_id INTEGER NOT NULL REFERENCES ix_requests(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('application','study','security')),
                amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                due_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('due','paid','refunded','forfeited','waived')),
                created_by TEXT NOT NULL,
                settled_by TEXT,
                settled_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((settled_by IS NULL) = (settled_on IS NULL)),
                CHECK ((status = 'due') = (settled_by IS NULL))
            )
            """,
            "CREATE INDEX ix_deposits_idx ON ix_deposits(request_id, kind, status)",
            """
            CREATE TABLE ix_upgrades (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                request_id INTEGER NOT NULL REFERENCES ix_requests(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('network','distribution','protection','metering',
                     'communications')),
                name TEXT NOT NULL,
                estimated_cents INTEGER NOT NULL
                    CHECK (estimated_cents >= 0),
                actual_cents INTEGER CHECK (actual_cents >= 0),
                share_bp INTEGER NOT NULL
                    CHECK (share_bp BETWEEN 0 AND 10000),
                responsible TEXT NOT NULL CHECK (responsible IN
                    ('applicant','utility','shared')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
                CHECK (status != 'completed' OR actual_cents IS NOT NULL),
                CHECK ((responsible = 'applicant') = (share_bp = 10000)),
                CHECK ((responsible = 'utility') = (share_bp = 0))
            )
            """,
            "CREATE INDEX ix_upgrades_idx ON ix_upgrades(request_id, status)",
            """
            CREATE TABLE ix_agreements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                request_id INTEGER NOT NULL REFERENCES ix_requests(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('interconnection','facilities_service',
                     'engineering_procurement')),
                signed_on TEXT NOT NULL,
                effective_on TEXT NOT NULL,
                expires_on TEXT NOT NULL,
                export_limit_w INTEGER NOT NULL
                    CHECK (export_limit_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','executed','suspended','expired',
                     'terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (effective_on >= signed_on),
                CHECK (expires_on > effective_on)
            )
            """,
            "CREATE INDEX ix_agreements_idx" " ON ix_agreements(request_id, status)",
            """
            CREATE TABLE ix_milestones (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                request_id INTEGER NOT NULL REFERENCES ix_requests(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('site_control','permits','equipment','construction',
                     'commissioning','commercial_operation')),
                due_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('pending','completed','missed','waived')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed') = (completed_by IS NOT NULL))
            )
            """,
            "CREATE INDEX ix_milestones_idx" " ON ix_milestones(request_id, kind, status)",
            """
            CREATE TABLE ix_withdrawals (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                request_id INTEGER NOT NULL REFERENCES ix_requests(id),
                requested_on TEXT NOT NULL,
                reason TEXT NOT NULL,
                refund_cents INTEGER NOT NULL CHECK (refund_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('requested','approved','rejected','processed')),
                created_by TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK ((status = 'requested') = (decided_by IS NULL)),
                CHECK (decided_on IS NULL OR decided_on >= requested_on)
            )
            """,
            "CREATE INDEX ix_withdrawals_idx" " ON ix_withdrawals(request_id, status)",
        ),
    ),
)

LATEST_62_64_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _LATEST_62_64_MIGRATIONS + LATEST_63_64_MIGRATIONS
)
