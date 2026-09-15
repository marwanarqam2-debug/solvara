"""Schema migrations (versions 5-7).

Split verbatim from ``migrations_early``; the aggregator
concatenates in version order.
"""

from __future__ import annotations

EARLY_5_7_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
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
)
