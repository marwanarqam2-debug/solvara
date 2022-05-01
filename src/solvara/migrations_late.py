"""Later schema migrations (versions 8+), split from schema.py.

Append-only like the early migrations; schema.py concatenates
both tuples in version order and contiguity is checked on apply.
"""

from __future__ import annotations

LATE_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        8,
        (
            """
            CREATE TABLE forecasts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                source TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('active','superseded')),
                revision INTEGER NOT NULL CHECK (revision > 0),
                issued_at TEXT NOT NULL,
                valid_from TEXT NOT NULL,
                valid_to TEXT NOT NULL,
                expected_wh INTEGER NOT NULL CHECK (expected_wh >= 0),
                expected_peak_w INTEGER NOT NULL DEFAULT 0
                    CHECK (expected_peak_w >= 0),
                confidence_bp INTEGER NOT NULL
                    CHECK (confidence_bp >= 0 AND confidence_bp <= 10000),
                availability_bp INTEGER NOT NULL DEFAULT 10000
                    CHECK (availability_bp >= 0 AND availability_bp <= 10000),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                CHECK (valid_to > valid_from),
                CHECK (issued_at <= valid_from)
            )
            """,
            "CREATE INDEX forecasts_site_idx ON forecasts(site_id, source, valid_from)",
        ),
    ),
    (
        9,
        (
            """
            CREATE TABLE contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                counterparty TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('ppa','offtake','lease','service')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                billing_cycle TEXT NOT NULL
                    CHECK (billing_cycle IN ('monthly','quarterly','annual')),
                payment_terms_days INTEGER NOT NULL DEFAULT 30
                    CHECK (payment_terms_days >= 0 AND payment_terms_days <= 365),
                fixed_fee_cents INTEGER NOT NULL DEFAULT 0
                    CHECK (fixed_fee_cents >= 0),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX contracts_site_idx ON contracts(site_id, kind, status)",
            """
            CREATE TABLE billing_periods (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL REFERENCES contracts(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                due_on TEXT NOT NULL,
                status TEXT NOT NULL
                    CHECK (status IN ('open','invoiced','paid','void')),
                fixed_fee_cents INTEGER NOT NULL CHECK (fixed_fee_cents >= 0),
                settlement_cents INTEGER,
                amount_cents INTEGER,
                paid_cents INTEGER NOT NULL DEFAULT 0 CHECK (paid_cents >= 0),
                partial INTEGER NOT NULL DEFAULT 0 CHECK (partial IN (0, 1)),
                invoiced_at TEXT,
                invoiced_by TEXT,
                paid_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                UNIQUE (contract_id, period_start)
            )
            """,
            "CREATE INDEX billing_periods_contract_idx"
            " ON billing_periods(contract_id, period_start)",
        ),
    ),
    (
        10,
        (
            """
            CREATE TABLE decommission_plans (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                status TEXT NOT NULL
                    CHECK (status IN ('in_progress','completed','cancelled')),
                reason TEXT NOT NULL,
                started_by TEXT NOT NULL,
                approved_by TEXT,
                completed_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX decommission_plans_asset_idx" " ON decommission_plans(asset_id, status)",
            """
            CREATE TABLE decommission_steps (
                id INTEGER PRIMARY KEY,
                plan_id INTEGER NOT NULL REFERENCES decommission_plans(id),
                step TEXT NOT NULL CHECK (step IN
                    ('isolate','make_safe','remove','dispose_or_recycle','restore_site')),
                position INTEGER NOT NULL CHECK (position > 0),
                status TEXT NOT NULL CHECK (status IN ('pending','completed')),
                completed_by TEXT,
                completed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                UNIQUE (plan_id, step),
                UNIQUE (plan_id, position)
            )
            """,
        ),
    ),
    (
        11,
        (
            "ALTER TABLE spare_parts ADD COLUMN reorder_point INTEGER NOT NULL DEFAULT 0"
            " CHECK (reorder_point >= 0)",
            """
            CREATE TABLE stock_movements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                part_id INTEGER NOT NULL REFERENCES spare_parts(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('receipt','issue','return','adjustment')),
                quantity_delta INTEGER NOT NULL CHECK (quantity_delta != 0),
                work_order_id INTEGER REFERENCES work_orders(id),
                asset_id INTEGER REFERENCES assets(id),
                note TEXT NOT NULL DEFAULT '',
                actor TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX stock_movements_part_site_idx"
            " ON stock_movements(part_id, site_id, id)",
        ),
    ),
)
