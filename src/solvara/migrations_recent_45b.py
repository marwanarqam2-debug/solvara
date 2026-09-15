"""Schema migration version 45, second half.

Split verbatim from ``migrations_recent_45`` so each module stays
small; the aggregator concatenates the statement halves
in original order and the registry sequence is unchanged.
"""

from __future__ import annotations

RECENT_45_B_STATEMENTS: tuple[str, ...] = (
    """
            CREATE TABLE dh_meter_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                meter_id INTEGER NOT NULL REFERENCES dh_heat_meters(id),
                read_on TEXT NOT NULL,
                cumulative_wh INTEGER NOT NULL CHECK (cumulative_wh >= 0),
                supply_tenths_c INTEGER NOT NULL,
                return_tenths_c INTEGER NOT NULL,
                flow_milli_m3 INTEGER NOT NULL CHECK (flow_milli_m3 >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (supply_tenths_c > return_tenths_c),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= read_on)
            )
            """,
    "CREATE UNIQUE INDEX dh_meter_readings_live_idx"
    " ON dh_meter_readings(meter_id, read_on) WHERE status != 'void'",
    "CREATE INDEX dh_meter_readings_meter_idx" " ON dh_meter_readings(meter_id, status, read_on)",
    """
            CREATE TABLE dh_regimes (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                network_id INTEGER NOT NULL REFERENCES dh_networks(id),
                name TEXT NOT NULL,
                season TEXT NOT NULL CHECK (season IN
                    ('heating','shoulder','summer')),
                supply_tenths_c INTEGER NOT NULL,
                return_tenths_c INTEGER NOT NULL,
                effective_from TEXT NOT NULL,
                effective_to TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (supply_tenths_c >= return_tenths_c + 50),
                CHECK (effective_to > effective_from)
            )
            """,
    "CREATE INDEX dh_regimes_network_idx"
    " ON dh_regimes(network_id, season, status, effective_from)",
    """
            CREATE TABLE dh_daily_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                network_id INTEGER NOT NULL REFERENCES dh_networks(id),
                period_on TEXT NOT NULL,
                supplied_wh INTEGER NOT NULL CHECK (supplied_wh >= 0),
                delivered_wh INTEGER NOT NULL CHECK (delivered_wh >= 0),
                peak_w INTEGER NOT NULL CHECK (peak_w >= 0),
                avg_supply_tenths_c INTEGER NOT NULL,
                avg_return_tenths_c INTEGER NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (delivered_wh <= supplied_wh),
                CHECK (avg_supply_tenths_c > avg_return_tenths_c),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (status = 'draft' OR confirmed_by IS NOT NULL),
                CHECK (status != 'draft' OR confirmed_by IS NULL),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_on)
            )
            """,
    "CREATE UNIQUE INDEX dh_daily_records_day_idx" " ON dh_daily_records(network_id, period_on)",
    "CREATE INDEX dh_daily_records_network_idx"
    " ON dh_daily_records(network_id, status, period_on)",
    """
            CREATE TABLE dh_peak_shaves (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                network_id INTEGER NOT NULL REFERENCES dh_networks(id),
                tank_id INTEGER NOT NULL REFERENCES dh_storage_tanks(id),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                target_reduction_w INTEGER NOT NULL
                    CHECK (target_reduction_w > 0),
                planned_wh INTEGER NOT NULL CHECK (planned_wh > 0),
                actual_wh INTEGER CHECK (actual_wh > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','approved','executed','cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                executed_by TEXT,
                executed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on >= starts_on),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK ((executed_by IS NULL) = (executed_on IS NULL)),
                CHECK (status NOT IN ('approved','executed')
                    OR approved_by IS NOT NULL),
                CHECK ((status = 'executed') = (executed_by IS NOT NULL)),
                CHECK ((status = 'executed') = (actual_wh IS NOT NULL)),
                CHECK (approved_on IS NULL OR approved_on <= ends_on),
                CHECK (executed_on IS NULL
                    OR (executed_on >= starts_on AND executed_on <= ends_on))
            )
            """,
    "CREATE INDEX dh_peak_shaves_network_idx" " ON dh_peak_shaves(network_id, status, starts_on)",
    "CREATE INDEX dh_peak_shaves_tank_idx" " ON dh_peak_shaves(tank_id, status, starts_on)",
    """
            CREATE TABLE dh_isolations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                network_id INTEGER NOT NULL REFERENCES dh_networks(id),
                substation_id INTEGER REFERENCES dh_substations(id),
                reason TEXT NOT NULL,
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','completed','cancelled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
    "CREATE INDEX dh_isolations_network_idx" " ON dh_isolations(network_id, status, starts_on)",
    "CREATE INDEX dh_isolations_substation_idx"
    " ON dh_isolations(substation_id, status, starts_on)",
    """
            CREATE TABLE dh_seasonal_plans (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                network_id INTEGER NOT NULL REFERENCES dh_networks(id),
                season TEXT NOT NULL CHECK (season IN
                    ('heating','shoulder','summer')),
                year INTEGER NOT NULL CHECK (year BETWEEN 2000 AND 2200),
                forecast_demand_wh INTEGER NOT NULL
                    CHECK (forecast_demand_wh >= 0),
                forecast_peak_w INTEGER NOT NULL
                    CHECK (forecast_peak_w > 0),
                planned_supply_tenths_c INTEGER NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','locked')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status = 'draft' OR approved_by IS NOT NULL),
                CHECK (status != 'draft' OR approved_by IS NULL)
            )
            """,
    "CREATE UNIQUE INDEX dh_seasonal_plans_season_idx"
    " ON dh_seasonal_plans(network_id, season, year)",
    "CREATE INDEX dh_seasonal_plans_network_idx" " ON dh_seasonal_plans(network_id, status, year)",
)
