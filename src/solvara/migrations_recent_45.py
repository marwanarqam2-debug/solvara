"""Schema migrations (version 45), split from ``migrations_recent_43_45``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_recent_43_45`` module without editing a statement;
``migrations_recent_43_45`` concatenates them back in version order.
"""

from __future__ import annotations

from solvara.migrations_recent_45b import RECENT_45_B_STATEMENTS

_RECENT_45_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        45,
        (
            """
            CREATE TABLE dh_networks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                generation TEXT NOT NULL CHECK (generation IN
                    ('2g','3g','4g','5g')),
                capacity_w INTEGER NOT NULL CHECK (capacity_w > 0),
                design_supply_tenths_c INTEGER NOT NULL
                    CHECK (design_supply_tenths_c BETWEEN 200 AND 2000),
                design_return_tenths_c INTEGER NOT NULL
                    CHECK (design_return_tenths_c BETWEEN 0 AND 1500),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar > 0),
                loss_target_bp INTEGER NOT NULL
                    CHECK (loss_target_bp BETWEEN 1 AND 5000),
                heat_price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (heat_price_micro_cents_per_kwh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (design_supply_tenths_c
                    >= design_return_tenths_c + 100),
                CHECK (status NOT IN ('active','suspended')
                    OR commissioned_on IS NOT NULL)
            )
            """,
            "CREATE INDEX dh_networks_site_idx ON dh_networks(site_id, status)",
            """
            CREATE TABLE dh_substations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                network_id INTEGER NOT NULL REFERENCES dh_networks(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('customer','booster','pumping')),
                contracted_w INTEGER NOT NULL CHECK (contracted_w > 0),
                design_supply_tenths_c INTEGER NOT NULL,
                design_return_tenths_c INTEGER NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (design_supply_tenths_c
                    >= design_return_tenths_c + 50)
            )
            """,
            "CREATE INDEX dh_substations_network_idx"
            " ON dh_substations(network_id, status, kind)",
            """
            CREATE TABLE dh_exchangers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                substation_id INTEGER NOT NULL
                    REFERENCES dh_substations(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('plate','shell_tube','brazed_plate')),
                rated_w INTEGER NOT NULL CHECK (rated_w > 0),
                approach_tenths_c INTEGER NOT NULL
                    CHECK (approach_tenths_c BETWEEN 1 AND 500),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 5000 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX dh_exchangers_substation_idx" " ON dh_exchangers(substation_id, status)",
            """
            CREATE TABLE dh_heat_sources (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                network_id INTEGER NOT NULL REFERENCES dh_networks(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('waste_heat','geothermal','biomass','heat_pump',
                     'boiler','solar_thermal','electric_boiler')),
                capacity_w INTEGER NOT NULL CHECK (capacity_w > 0),
                supply_tenths_c INTEGER NOT NULL
                    CHECK (supply_tenths_c BETWEEN 200 AND 2000),
                min_output_bp INTEGER NOT NULL
                    CHECK (min_output_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX dh_heat_sources_network_idx"
            " ON dh_heat_sources(network_id, status, kind)",
            """
            CREATE TABLE dh_storage_tanks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                network_id INTEGER NOT NULL REFERENCES dh_networks(id),
                name TEXT NOT NULL,
                volume_milli_m3 INTEGER NOT NULL
                    CHECK (volume_milli_m3 > 0),
                capacity_wh INTEGER NOT NULL CHECK (capacity_wh > 0),
                stored_wh INTEGER NOT NULL DEFAULT 0
                    CHECK (stored_wh >= 0 AND stored_wh <= capacity_wh),
                max_charge_w INTEGER NOT NULL CHECK (max_charge_w > 0),
                max_discharge_w INTEGER NOT NULL
                    CHECK (max_discharge_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX dh_storage_tanks_network_idx" " ON dh_storage_tanks(network_id, status)",
            """
            CREATE TABLE dh_storage_moves (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                tank_id INTEGER NOT NULL REFERENCES dh_storage_tanks(id),
                kind TEXT NOT NULL CHECK (kind IN ('charge','discharge')),
                energy_wh INTEGER NOT NULL CHECK (energy_wh > 0),
                occurred_on TEXT NOT NULL,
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
            "CREATE INDEX dh_storage_moves_tank_idx"
            " ON dh_storage_moves(tank_id, status, occurred_on)",
            """
            CREATE TABLE dh_heat_meters (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                substation_id INTEGER NOT NULL
                    REFERENCES dh_substations(id),
                serial TEXT NOT NULL UNIQUE,
                kind TEXT NOT NULL CHECK (kind IN
                    ('ultrasonic','electromagnetic','mechanical')),
                multiplier INTEGER NOT NULL CHECK (multiplier > 0),
                installed_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('active','faulty','retired')),
                retired_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'retired') = (retired_on IS NOT NULL)),
                CHECK (retired_on IS NULL OR retired_on >= installed_on)
            )
            """,
            "CREATE INDEX dh_heat_meters_substation_idx"
            " ON dh_heat_meters(substation_id, status)",
            *RECENT_45_B_STATEMENTS,
        ),
    ),
)

RECENT_45_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = _RECENT_45_MIGRATIONS
