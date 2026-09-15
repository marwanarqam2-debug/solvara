"""Schema migrations (versions 26-29), split from ``migrations_final``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_final`` module without editing a statement;
``migrations_final`` concatenates them back in version order.
"""

from __future__ import annotations

from solvara.migrations_final_28_29 import FINAL_28_29_MIGRATIONS

_FINAL_26_29_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        26,
        (
            """
            CREATE TABLE ancillary_products (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                kind TEXT NOT NULL CHECK (kind IN
                    ('frequency_response','reserve','reactive_power','black_start')),
                region TEXT NOT NULL,
                name TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('active','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ancillary_products_region_idx"
            " ON ancillary_products(region, kind, status)",
            """
            CREATE TABLE service_enrollments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                product_id INTEGER NOT NULL REFERENCES ancillary_products(id),
                capacity_w INTEGER NOT NULL CHECK (capacity_w > 0),
                availability_price_micro_cents_per_kw_h INTEGER NOT NULL
                    CHECK (availability_price_micro_cents_per_kw_h >= 0),
                utilisation_price_micro_cents_per_kw_h INTEGER NOT NULL
                    CHECK (utilisation_price_micro_cents_per_kw_h >= 0),
                penalty_bp INTEGER NOT NULL DEFAULT 0
                    CHECK (penalty_bp >= 0 AND penalty_bp <= 10000),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX service_enrollments_site_idx"
            " ON service_enrollments(site_id, product_id, status, starts_on)",
            "CREATE INDEX service_enrollments_product_idx"
            " ON service_enrollments(product_id, status, ends_on)",
            """
            CREATE TABLE service_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                enrollment_id INTEGER NOT NULL REFERENCES service_enrollments(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                instructed_w INTEGER NOT NULL CHECK (instructed_w > 0),
                delivered_w INTEGER CHECK (delivered_w IS NULL OR delivered_w >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('instructed','delivered','failed','verified')),
                created_by TEXT NOT NULL,
                recorded_by TEXT,
                verified_by TEXT,
                verified_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((status = 'instructed') = (delivered_w IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (status != 'failed' OR delivered_w = 0)
            )
            """,
            "CREATE INDEX service_events_enrollment_idx"
            " ON service_events(enrollment_id, status, starts_at)",
            "CREATE INDEX service_events_window_idx" " ON service_events(starts_at, status)",
        ),
    ),
    (
        27,
        (
            """
            CREATE TABLE asset_valuations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                as_of TEXT NOT NULL,
                method TEXT NOT NULL CHECK (method IN
                    ('straight_line','declining_balance','replacement_cost')),
                cost_cents INTEGER NOT NULL CHECK (cost_cents > 0),
                residual_cents INTEGER NOT NULL CHECK (residual_cents >= 0),
                useful_life_months INTEGER NOT NULL
                    CHECK (useful_life_months > 0 AND useful_life_months <= 600),
                age_months INTEGER NOT NULL CHECK (age_months >= 0),
                accumulated_depreciation_cents INTEGER NOT NULL
                    CHECK (accumulated_depreciation_cents >= 0),
                impairment_cents INTEGER NOT NULL DEFAULT 0
                    CHECK (impairment_cents >= 0),
                longest_open_fault_days INTEGER NOT NULL DEFAULT 0
                    CHECK (longest_open_fault_days >= 0),
                book_value_cents INTEGER NOT NULL CHECK (book_value_cents >= 0),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (asset_id, as_of, method),
                CHECK (residual_cents <= cost_cents),
                CHECK (book_value_cents >= residual_cents
                    AND book_value_cents <= cost_cents),
                CHECK (accumulated_depreciation_cents + impairment_cents
                    + book_value_cents = cost_cents)
            )
            """,
            "CREATE INDEX asset_valuations_asset_idx" " ON asset_valuations(asset_id, as_of)",
            """
            CREATE TABLE repowering_projects (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                title TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','in_progress','completed','cancelled')),
                capex_cents INTEGER NOT NULL CHECK (capex_cents > 0),
                expected_uplift_bp INTEGER NOT NULL
                    CHECK (expected_uplift_bp >= 0
                        AND expected_uplift_bp <= 50000),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_at TEXT,
                completed_by TEXT,
                completed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'completed') = (completed_by IS NOT NULL)),
                CHECK ((approved_by IS NULL) = (approved_at IS NULL))
            )
            """,
            "CREATE INDEX repowering_projects_site_idx" " ON repowering_projects(site_id, status)",
            """
            CREATE TABLE repowering_assets (
                id INTEGER PRIMARY KEY,
                project_id INTEGER NOT NULL REFERENCES repowering_projects(id),
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                action TEXT NOT NULL CHECK (action IN
                    ('replace','refurbish','retire')),
                old_rated_w INTEGER NOT NULL CHECK (old_rated_w > 0),
                new_rated_w INTEGER NOT NULL CHECK (new_rated_w >= 0),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE (project_id, asset_id),
                CHECK ((action = 'retire') = (new_rated_w = 0))
            )
            """,
            "CREATE INDEX repowering_assets_asset_idx"
            " ON repowering_assets(asset_id, project_id)",
        ),
    ),
)

FINAL_26_29_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _FINAL_26_29_MIGRATIONS + FINAL_28_29_MIGRATIONS
)
