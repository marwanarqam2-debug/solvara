"""Later schema migrations (versions 14-16), split from schema.py.

Append-only like the early migrations; schema.py concatenates
the tuples in version order and contiguity is checked on apply.
Versions 17-21 live in ``migrations_later`` and 22+ in
``migrations_final``.
"""

from __future__ import annotations

LATE_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        14,
        (
            """
            CREATE TABLE price_indices (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                publisher TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE index_values (
                id INTEGER PRIMARY KEY,
                index_id INTEGER NOT NULL REFERENCES price_indices(id),
                period TEXT NOT NULL,
                value_milli INTEGER NOT NULL CHECK (value_milli > 0),
                created_at TEXT NOT NULL,
                UNIQUE (index_id, period)
            )
            """,
            "CREATE INDEX index_values_period_idx ON index_values(index_id, period)",
            """
            CREATE TABLE escalation_clauses (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL REFERENCES contracts(id),
                index_id INTEGER NOT NULL REFERENCES price_indices(id),
                base_period TEXT NOT NULL,
                base_value_milli INTEGER NOT NULL CHECK (base_value_milli > 0),
                cap_bp INTEGER CHECK (cap_bp IS NULL OR cap_bp >= 0),
                floor_bp INTEGER CHECK (floor_bp IS NULL OR floor_bp <= 0),
                applies_to TEXT NOT NULL
                    CHECK (applies_to IN ('fixed_fee','tariff_price')),
                status TEXT NOT NULL CHECK (status IN ('active','ended')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX escalation_contract_idx" " ON escalation_clauses(contract_id, status)",
            """
            CREATE TABLE settlement_disputes (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                settlement_id INTEGER NOT NULL REFERENCES settlements(id),
                status TEXT NOT NULL CHECK (status IN
                    ('open','under_review','accepted','rejected','resolved')),
                reason TEXT NOT NULL,
                disputed_cents INTEGER NOT NULL CHECK (disputed_cents > 0),
                raised_by TEXT NOT NULL,
                reviewed_by TEXT,
                resolution TEXT NOT NULL DEFAULT '',
                adjustment_cents INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX disputes_settlement_idx" " ON settlement_disputes(settlement_id, status)",
            """
            CREATE TABLE billing_adjustments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                billing_period_id INTEGER NOT NULL
                    REFERENCES billing_periods(id),
                dispute_id INTEGER REFERENCES settlement_disputes(id),
                kind TEXT NOT NULL CHECK (kind IN ('credit','debit')),
                amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                reason TEXT NOT NULL,
                status TEXT NOT NULL
                    CHECK (status IN ('draft','approved','applied','rejected')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                applied_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX adjustments_period_idx"
            " ON billing_adjustments(billing_period_id, status)",
        ),
    ),
    (
        15,
        (
            """
            CREATE TABLE maintenance_plans (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                title TEXT NOT NULL,
                interval_days INTEGER CHECK (interval_days IS NULL OR interval_days > 0),
                interval_months INTEGER
                    CHECK (interval_months IS NULL OR interval_months > 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT,
                lead_days INTEGER NOT NULL DEFAULT 7 CHECK (lead_days >= 0),
                priority TEXT NOT NULL DEFAULT 'normal'
                    CHECK (priority IN ('low','normal','high','critical')),
                requires_permit INTEGER NOT NULL DEFAULT 0
                    CHECK (requires_permit IN (0, 1)),
                estimated_hours_milli INTEGER NOT NULL DEFAULT 0
                    CHECK (estimated_hours_milli >= 0),
                assigned_to TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL
                    CHECK (status IN ('active','paused','ended')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((interval_days IS NULL) != (interval_months IS NULL))
            )
            """,
            "CREATE INDEX plans_asset_idx ON maintenance_plans(asset_id, status)",
            """
            CREATE TABLE plan_occurrences (
                id INTEGER PRIMARY KEY,
                plan_id INTEGER NOT NULL REFERENCES maintenance_plans(id),
                work_order_id INTEGER NOT NULL REFERENCES work_orders(id),
                due_on TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (plan_id, due_on),
                UNIQUE (work_order_id)
            )
            """,
            "CREATE INDEX occurrences_due_idx ON plan_occurrences(due_on)",
        ),
    ),
    (
        16,
        (
            """
            CREATE TABLE safety_incidents (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER REFERENCES assets(id),
                fault_id INTEGER REFERENCES faults(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('injury','near_miss','equipment','environmental','security')),
                severity TEXT NOT NULL
                    CHECK (severity IN ('minor','major','critical')),
                occurred_at TEXT NOT NULL,
                description TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('reported','investigating','actions_pending','closed')),
                reported_by TEXT NOT NULL,
                investigator TEXT NOT NULL DEFAULT '',
                root_cause TEXT NOT NULL DEFAULT '',
                closed_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX incidents_site_idx ON safety_incidents(site_id, status)",
            """
            CREATE TABLE corrective_actions (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                incident_id INTEGER NOT NULL REFERENCES safety_incidents(id),
                title TEXT NOT NULL,
                owner TEXT NOT NULL,
                due_on TEXT NOT NULL,
                status TEXT NOT NULL
                    CHECK (status IN ('open','done','verified','cancelled')),
                completed_by TEXT NOT NULL DEFAULT '',
                completed_at TEXT,
                verified_by TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX actions_incident_idx" " ON corrective_actions(incident_id, status)",
            """
            CREATE TABLE access_permits (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                visitor_name TEXT NOT NULL,
                company TEXT NOT NULL DEFAULT '',
                kind TEXT NOT NULL
                    CHECK (kind IN ('visitor','contractor','delivery')),
                host TEXT NOT NULL,
                escort_name TEXT NOT NULL DEFAULT '',
                induction_completed INTEGER NOT NULL DEFAULT 0
                    CHECK (induction_completed IN (0, 1)),
                valid_from TEXT NOT NULL,
                valid_to TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('requested','approved','checked_in','checked_out',
                     'denied','cancelled')),
                requested_by TEXT NOT NULL,
                approved_by TEXT NOT NULL DEFAULT '',
                checked_in_at TEXT,
                checked_out_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX access_site_idx ON access_permits(site_id, status)",
        ),
    ),
)
