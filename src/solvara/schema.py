"""Append-only schema migrations.

Each entry is (version, statements). Migrations are contiguity-checked
and applied atomically, statement by statement, inside one transaction.
Never edit a shipped migration; add the next version instead.
"""

from __future__ import annotations

MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        1,
        (
            """
            CREATE TABLE audit_log (
                id INTEGER PRIMARY KEY,
                at TEXT NOT NULL,
                actor TEXT NOT NULL,
                action TEXT NOT NULL,
                entity TEXT NOT NULL,
                entity_code TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT ''
            )
            """,
            "CREATE INDEX audit_log_entity_idx ON audit_log(entity, entity_code, id)",
            """
            CREATE TABLE sites (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('solar','wind','hybrid','storage')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','commissioning','operating','suspended','decommissioned')),
                grid_limit_w INTEGER NOT NULL CHECK (grid_limit_w >= 0),
                timezone TEXT NOT NULL DEFAULT 'UTC',
                commissioned_on TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE assets (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('solar_array','wind_turbine','battery','inverter')),
                name TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','installed','operating','maintenance','faulted',
                     'curtailed','decommissioned')),
                rated_power_w INTEGER NOT NULL CHECK (rated_power_w > 0),
                capacity_wh INTEGER NOT NULL DEFAULT 0 CHECK (capacity_wh >= 0),
                installed_on TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX assets_site_idx ON assets(site_id, status)",
        ),
    ),
    (
        2,
        (
            """
            CREATE TABLE meters (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER REFERENCES assets(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('generation','export','import','charge','discharge')),
                status TEXT NOT NULL CHECK (status IN ('active','retired')),
                multiplier INTEGER NOT NULL DEFAULT 1 CHECK (multiplier > 0),
                installed_on TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX meters_site_idx ON meters(site_id, kind, status)",
            """
            CREATE TABLE readings (
                id INTEGER PRIMARY KEY,
                meter_id INTEGER NOT NULL REFERENCES meters(id),
                at TEXT NOT NULL,
                cumulative_wh INTEGER NOT NULL CHECK (cumulative_wh >= 0),
                quality TEXT NOT NULL CHECK (quality IN ('actual','estimated')),
                is_reset INTEGER NOT NULL DEFAULT 0 CHECK (is_reset IN (0, 1)),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE (meter_id, at)
            )
            """,
            "CREATE INDEX readings_meter_at_idx ON readings(meter_id, at)",
        ),
    ),
    (
        3,
        (
            """
            CREATE TABLE tariffs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                kind TEXT NOT NULL CHECK (kind IN ('export','import')),
                price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kwh >= 0),
                valid_from TEXT NOT NULL,
                valid_to TEXT,
                created_at TEXT NOT NULL,
                CHECK (valid_to IS NULL OR valid_to > valid_from)
            )
            """,
            "CREATE INDEX tariffs_site_idx ON tariffs(site_id, kind, valid_from)",
            """
            CREATE TABLE curtailments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                limit_w INTEGER NOT NULL CHECK (limit_w >= 0),
                reason TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK (status IN ('active','cancelled')),
                created_at TEXT NOT NULL,
                CHECK (ends_at > starts_at)
            )
            """,
            """
            CREATE TABLE settlements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                export_wh INTEGER NOT NULL,
                import_wh INTEGER NOT NULL,
                export_cents INTEGER NOT NULL,
                import_cents INTEGER NOT NULL,
                net_cents INTEGER NOT NULL,
                partial INTEGER NOT NULL CHECK (partial IN (0, 1)),
                status TEXT NOT NULL CHECK (status IN ('draft','finalized','void')),
                created_by TEXT NOT NULL,
                finalized_by TEXT,
                void_reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                CHECK (period_end > period_start)
            )
            """,
            """
            CREATE TABLE settlement_lines (
                id INTEGER PRIMARY KEY,
                settlement_id INTEGER NOT NULL REFERENCES settlements(id),
                tariff_code TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('export','import')),
                energy_wh INTEGER NOT NULL,
                price_micro_cents_per_kwh INTEGER NOT NULL,
                amount_cents INTEGER NOT NULL
            )
            """,
        ),
    ),
    (
        4,
        (
            """
            CREATE TABLE work_orders (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                title TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('preventive','corrective','upgrade')),
                priority TEXT NOT NULL CHECK (priority IN ('low','normal','high','critical')),
                status TEXT NOT NULL CHECK (status IN
                    ('open','in_progress','on_hold','completed','cancelled')),
                requires_permit INTEGER NOT NULL DEFAULT 0 CHECK (requires_permit IN (0, 1)),
                scheduled_start TEXT,
                scheduled_end TEXT,
                assigned_to TEXT NOT NULL DEFAULT '',
                completed_at TEXT,
                completion_note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX work_orders_asset_idx ON work_orders(asset_id, status)",
            """
            CREATE TABLE permits (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                work_order_id INTEGER NOT NULL REFERENCES work_orders(id),
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                status TEXT NOT NULL CHECK (status IN
                    ('requested','issued','active','released','cancelled')),
                requested_by TEXT NOT NULL,
                issued_by TEXT,
                lock_holder TEXT NOT NULL DEFAULT '',
                issued_at TEXT,
                expires_at TEXT,
                released_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE inspections (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                at TEXT NOT NULL,
                inspector TEXT NOT NULL,
                result TEXT NOT NULL CHECK (result IN ('pass','conditional','fail')),
                score_bp INTEGER CHECK (score_bp IS NULL OR (score_bp >= 0 AND score_bp <= 10000)),
                findings TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE faults (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                detected_at TEXT NOT NULL,
                severity TEXT NOT NULL CHECK (severity IN ('minor','major','critical')),
                status TEXT NOT NULL CHECK (status IN ('open','acknowledged','resolved')),
                description TEXT NOT NULL,
                resolved_at TEXT,
                resolution TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE outages (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT,
                cause TEXT NOT NULL CHECK (cause IN
                    ('fault','maintenance','grid','weather','curtailment','other')),
                planned INTEGER NOT NULL DEFAULT 0 CHECK (planned IN (0, 1)),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                CHECK (ends_at IS NULL OR ends_at > starts_at)
            )
            """,
            "CREATE INDEX outages_asset_idx ON outages(asset_id, starts_at)",
        ),
    ),
    (
        5,
        (
            """
            CREATE TABLE crew_members (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN
                    ('operator','electrician','technician','supervisor')),
                status TEXT NOT NULL CHECK (status IN ('active','inactive')),
                home_site_id INTEGER REFERENCES sites(id),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE certifications (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                crew_id INTEGER NOT NULL REFERENCES crew_members(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('electrical','working_at_height','lockout_tagout','battery',
                     'wind_turbine','solar_array')),
                issued_on TEXT NOT NULL,
                expires_on TEXT NOT NULL,
                created_at TEXT NOT NULL,
                CHECK (expires_on > issued_on),
                UNIQUE (crew_id, kind, issued_on)
            )
            """,
            """
            CREATE TABLE shifts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                crew_id INTEGER NOT NULL REFERENCES crew_members(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                duty TEXT NOT NULL CHECK (duty IN
                    ('operations','electrical','height_work','battery_work')),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('scheduled','completed','cancelled')),
                created_at TEXT NOT NULL,
                CHECK (ends_at > starts_at)
            )
            """,
            "CREATE INDEX shifts_crew_idx ON shifts(crew_id, starts_at)",
            """
            CREATE TABLE spare_parts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                unit TEXT NOT NULL DEFAULT 'each',
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE part_consumption (
                id INTEGER PRIMARY KEY,
                work_order_id INTEGER NOT NULL REFERENCES work_orders(id),
                part_id INTEGER NOT NULL REFERENCES spare_parts(id),
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                note TEXT NOT NULL DEFAULT '',
                actor TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """,
        ),
    ),
    (
        6,
        (
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('admin','operator','viewer')),
                status TEXT NOT NULL CHECK (status IN ('active','disabled')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
        ),
    ),
    (
        7,
        (
            """
            CREATE TABLE dispatch_plans (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                direction TEXT NOT NULL CHECK (direction IN ('charge','discharge')),
                status TEXT NOT NULL CHECK (status IN ('scheduled','completed','cancelled')),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                power_w INTEGER NOT NULL CHECK (power_w > 0),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp > 0 AND efficiency_bp <= 10000),
                initial_soc_bp INTEGER NOT NULL
                    CHECK (initial_soc_bp >= 0 AND initial_soc_bp <= 10000),
                projected_soc_bp INTEGER NOT NULL
                    CHECK (projected_soc_bp >= 0 AND projected_soc_bp <= 10000),
                energy_wh INTEGER NOT NULL CHECK (energy_wh >= 0),
                stored_wh INTEGER NOT NULL,
                final_soc_bp INTEGER
                    CHECK (final_soc_bp IS NULL
                           OR (final_soc_bp >= 0 AND final_soc_bp <= 10000)),
                completed_at TEXT,
                completed_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at)
            )
            """,
            "CREATE INDEX dispatch_plans_asset_idx ON dispatch_plans(asset_id, starts_at)",
        ),
    ),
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

SCHEMA_VERSION = MIGRATIONS[-1][0]

# Foreign-key-safe insertion order for the tables this version knows.
TABLE_ORDER = (
    "sites",
    "assets",
    "meters",
    "readings",
    "tariffs",
    "curtailments",
    "settlements",
    "settlement_lines",
    "work_orders",
    "permits",
    "inspections",
    "faults",
    "outages",
    "crew_members",
    "certifications",
    "shifts",
    "spare_parts",
    "part_consumption",
    "stock_movements",
    "dispatch_plans",
    "forecasts",
    "contracts",
    "billing_periods",
    "decommission_plans",
    "decommission_steps",
    "users",
    "audit_log",
)
