"""Schema migration (version 72): agrivoltaic water-energy nexus.

Version 71 is reserved by the parallel round 85; gaps are tolerated
until the rounds merge in order. The nexus register pairs each
dual-use site's irrigation water with the energy that moves it:
systems promise a daily water budget, a solar-share target and a
specific-energy ceiling (watt-hours per cubic metre pumped);
pumping runs record one day's water and energy by source; daily
balances snapshot storage, inflow, irrigation, rainfall and
evaporation against the energy spent; seasonal allocations cap
water and energy together with a minimum solar share. Distinct
from the dual-use plot ledger (schema v38), which tracks crops,
light, soil moisture and revenue but never pumping energy.
"""

from __future__ import annotations

LATEST_72_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        72,
        (
            """
            CREATE TABLE avnx_systems (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                water_source TEXT NOT NULL CHECK (water_source IN
                    ('borehole','canal','river','recycled',
                     'rainwater_harvest','municipal')),
                irrigation_method TEXT NOT NULL CHECK (irrigation_method IN
                    ('drip','sprinkler','pivot','flood','subsurface')),
                irrigated_area_milli_ha INTEGER NOT NULL
                    CHECK (irrigated_area_milli_ha > 0),
                pump_power_w INTEGER NOT NULL CHECK (pump_power_w > 0),
                storage_capacity_litres INTEGER NOT NULL
                    CHECK (storage_capacity_litres >= 0),
                daily_budget_litres INTEGER NOT NULL
                    CHECK (daily_budget_litres > 0),
                target_solar_share_bp INTEGER NOT NULL
                    CHECK (target_solar_share_bp BETWEEN 1 AND 10000),
                max_energy_wh_per_m3 INTEGER NOT NULL
                    CHECK (max_energy_wh_per_m3 > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status <> 'active' OR commissioned_on IS NOT NULL)
            )
            """,
            "CREATE INDEX avnx_systems_idx ON avnx_systems(site_id, status)",
            """
            CREATE TABLE avnx_pumping_runs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                system_id INTEGER NOT NULL REFERENCES avnx_systems(id),
                run_on TEXT NOT NULL,
                energy_source TEXT NOT NULL CHECK (energy_source IN
                    ('solar_direct','battery','grid','diesel_backup','mixed')),
                duration_minutes INTEGER NOT NULL
                    CHECK (duration_minutes BETWEEN 1 AND 1440),
                water_litres INTEGER NOT NULL CHECK (water_litres > 0),
                energy_wh INTEGER NOT NULL CHECK (energy_wh > 0),
                solar_wh INTEGER NOT NULL CHECK (solar_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','confirmed','completed','cancelled')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (solar_wh <= energy_wh),
                CHECK (energy_source <> 'solar_direct' OR solar_wh = energy_wh),
                CHECK (energy_source NOT IN ('grid','diesel_backup')
                       OR solar_wh = 0),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (status NOT IN ('confirmed','completed')
                       OR confirmed_by IS NOT NULL),
                CHECK (status <> 'planned' OR confirmed_by IS NULL),
                CHECK (confirmed_on IS NULL OR confirmed_on >= run_on)
            )
            """,
            "CREATE INDEX avnx_runs_idx"
            " ON avnx_pumping_runs(system_id, status, run_on)",
            """
            CREATE TABLE avnx_balances (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                system_id INTEGER NOT NULL REFERENCES avnx_systems(id),
                recorded_on TEXT NOT NULL,
                storage_litres INTEGER NOT NULL CHECK (storage_litres >= 0),
                inflow_litres INTEGER NOT NULL CHECK (inflow_litres >= 0),
                irrigation_litres INTEGER NOT NULL
                    CHECK (irrigation_litres >= 0),
                rainfall_litres INTEGER NOT NULL CHECK (rainfall_litres >= 0),
                evaporation_litres INTEGER NOT NULL
                    CHECK (evaporation_litres >= 0),
                energy_wh INTEGER NOT NULL CHECK (energy_wh >= 0),
                solar_wh INTEGER NOT NULL CHECK (solar_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (solar_wh <= energy_wh),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= recorded_on)
            )
            """,
            "CREATE INDEX avnx_balances_idx"
            " ON avnx_balances(system_id, status, recorded_on)",
            "CREATE UNIQUE INDEX avnx_balances_day_idx"
            " ON avnx_balances(system_id, recorded_on) WHERE status <> 'void'",
            """
            CREATE TABLE avnx_allocations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                system_id INTEGER NOT NULL REFERENCES avnx_systems(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('dry_season','wet_season','shoulder','drought_response')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                water_budget_litres INTEGER NOT NULL
                    CHECK (water_budget_litres > 0),
                energy_budget_wh INTEGER NOT NULL
                    CHECK (energy_budget_wh > 0),
                min_solar_share_bp INTEGER NOT NULL
                    CHECK (min_solar_share_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','completed','cancelled')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (status NOT IN ('active','completed')
                       OR confirmed_by IS NOT NULL),
                CHECK (status <> 'draft' OR confirmed_by IS NULL),
                CHECK (confirmed_on IS NULL OR confirmed_on >= starts_on)
            )
            """,
            "CREATE INDEX avnx_allocations_idx"
            " ON avnx_allocations(system_id, status, starts_on)",
        ),
    ),
)
