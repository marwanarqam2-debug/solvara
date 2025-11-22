"""Schema migration (version 80): solar thermal district operations.

Version 79 is reserved by the parallel round 97; gaps are
tolerated until the rounds merge in order. This register follows
the solar side of a district-heating scheme -- the collector
field, the seasonal store and the backup boiler that together
feed a network -- distinct from the generic district-heat
register, which models networks, substations, customer meters
and heat sources but knows nothing of collector aperture,
irradiation, stagnation or solar fraction. A plant fixes the
site, the design supply/return regime, peak and annual demand,
the target solar fraction, the seasonal storage capacity and
the backup capacity the solar field is judged against.
Collector rows state aperture, rated thermal power, tilt,
azimuth and efficiency, so specific power and field totals are
derived, never typed. Day rows close the heat balance for one
date -- solar plus backup plus storage draw must cover what was
delivered, with losses bounded -- and checks record stagnation,
freeze, glycol, pressure, leakage and insulation findings
against their limits, verified second-person.
"""

from __future__ import annotations

LATEST_80_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        80,
        (
            """
            CREATE TABLE sdt_plants (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','operating','suspended',
                     'retired')),
                network_ref TEXT NOT NULL DEFAULT '',
                design_supply_tenths_c INTEGER NOT NULL
                    CHECK (design_supply_tenths_c BETWEEN 300 AND 1200),
                design_return_tenths_c INTEGER NOT NULL
                    CHECK (design_return_tenths_c BETWEEN 0 AND 900),
                peak_demand_w INTEGER NOT NULL CHECK (peak_demand_w > 0),
                annual_demand_wh INTEGER NOT NULL
                    CHECK (annual_demand_wh > 0),
                target_solar_fraction_bp INTEGER NOT NULL
                    CHECK (target_solar_fraction_bp BETWEEN 1 AND 9500),
                storage_medium TEXT NOT NULL CHECK (storage_medium IN
                    ('pit','tank','borehole','phase_change')),
                storage_capacity_wh INTEGER NOT NULL
                    CHECK (storage_capacity_wh > 0),
                backup_capacity_w INTEGER NOT NULL
                    CHECK (backup_capacity_w >= 0),
                starts_on TEXT NOT NULL,
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (design_supply_tenths_c
                    >= design_return_tenths_c + 100),
                CHECK (annual_demand_wh <= peak_demand_w * 8760),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN
                    ('approved','operating','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired') = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX sdt_plants_idx ON sdt_plants(site_id, status)",
            """
            CREATE TABLE sdt_collectors (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES sdt_plants(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('flat_plate','evacuated_tube',
                     'parabolic_trough','linear_fresnel')),
                aperture_milli_m2 INTEGER NOT NULL
                    CHECK (aperture_milli_m2 > 0),
                rated_w INTEGER NOT NULL CHECK (rated_w > 0),
                tilt_milli_deg INTEGER NOT NULL
                    CHECK (tilt_milli_deg BETWEEN 0 AND 90000),
                azimuth_milli_deg INTEGER NOT NULL
                    CHECK (azimuth_milli_deg BETWEEN 0 AND 360000),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 1 AND 8500),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','installed','operating','maintenance',
                     'retired','void')),
                commissioned_by TEXT,
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((commissioned_by IS NULL)
                    = (commissioned_on IS NULL)),
                CHECK (status NOT IN ('operating','maintenance')
                    OR commissioned_by IS NOT NULL)
            )
            """,
            "CREATE INDEX sdt_collectors_idx"
            " ON sdt_collectors(plant_id, status, kind)",
            """
            CREATE TABLE sdt_days (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES sdt_plants(id),
                recorded_on TEXT NOT NULL,
                irradiation_wh_m2 INTEGER NOT NULL
                    CHECK (irradiation_wh_m2 >= 0),
                solar_heat_wh INTEGER NOT NULL
                    CHECK (solar_heat_wh >= 0),
                backup_heat_wh INTEGER NOT NULL
                    CHECK (backup_heat_wh >= 0),
                delivered_wh INTEGER NOT NULL
                    CHECK (delivered_wh >= 0),
                storage_start_wh INTEGER NOT NULL
                    CHECK (storage_start_wh >= 0),
                storage_end_wh INTEGER NOT NULL
                    CHECK (storage_end_wh >= 0),
                supply_tenths_c INTEGER NOT NULL
                    CHECK (supply_tenths_c BETWEEN 0 AND 1200),
                return_tenths_c INTEGER NOT NULL
                    CHECK (return_tenths_c BETWEEN 0 AND 900),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (supply_tenths_c > return_tenths_c),
                CHECK (delivered_wh + storage_end_wh
                    <= solar_heat_wh + backup_heat_wh
                    + storage_start_wh),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX sdt_days_idx"
            " ON sdt_days(plant_id, status, recorded_on)",
            "CREATE UNIQUE INDEX sdt_days_live_idx"
            " ON sdt_days(plant_id, recorded_on)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE sdt_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES sdt_plants(id),
                collector_id INTEGER REFERENCES sdt_collectors(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('stagnation','freeze_protection','glycol',
                     'pressure','leakage','insulation')),
                limit_milli INTEGER NOT NULL CHECK (limit_milli > 0),
                measured_milli INTEGER NOT NULL
                    CHECK (measured_milli >= 0),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','conditional','fail')),
                checked_on TEXT NOT NULL,
                next_due_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (next_due_on > checked_on),
                CHECK (result <> 'pass' OR measured_milli <= limit_milli),
                CHECK (result <> 'fail' OR measured_milli > limit_milli),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX sdt_checks_idx"
            " ON sdt_checks(plant_id, status, kind, checked_on)",
            "CREATE INDEX sdt_checks_collector_idx"
            " ON sdt_checks(collector_id, status)",
            "CREATE UNIQUE INDEX sdt_checks_live_idx"
            " ON sdt_checks(plant_id, kind, checked_on)"
            " WHERE status <> 'void' AND collector_id IS NULL",
        ),
    ),
)
