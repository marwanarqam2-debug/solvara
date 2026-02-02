"""Schema migration (version 85): grid thermal storage.

Grid-scale thermal energy storage -- molten-salt tanks and
sensible-heat rock, concrete and ceramic stores charged from
surplus generation and discharged back to the grid -- is its
own register: distinct from long-duration storage contracts
(ldes, technology-neutral capacity), from district-heat and
long-duration thermal stores serving heat networks (ldts/dh),
and from concentrating solar power (csp, where the salt loop
belongs to one solar field). Here the storage unit itself is
the asset: its medium, nameplate capacity, charge and
discharge rates, hot/cold envelope, daily heat-loss cap and
round-trip target are fixed on the unit, and charge/discharge
cycles, standing heat-loss audits, insulation checks and
capacity tests are judged against that envelope. Approval,
verification and pass/fail decisions are second-person.
"""

from __future__ import annotations

LATEST_85_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        85,
        (
            """
            CREATE TABLE gtes_units (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                medium TEXT NOT NULL CHECK (medium IN
                    ('molten_nitrate_salt','molten_chloride_salt',
                     'rock_bed','concrete_block','ceramic_brick')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','operating','suspended',
                     'retired')),
                permit_ref TEXT NOT NULL DEFAULT '',
                capacity_wh INTEGER NOT NULL CHECK (capacity_wh > 0),
                charge_rate_w INTEGER NOT NULL
                    CHECK (charge_rate_w > 0),
                discharge_rate_w INTEGER NOT NULL
                    CHECK (discharge_rate_w > 0),
                hot_temp_c INTEGER NOT NULL
                    CHECK (hot_temp_c BETWEEN 100 AND 900),
                cold_temp_c INTEGER NOT NULL
                    CHECK (cold_temp_c BETWEEN 0 AND 400),
                heat_loss_cap_bp INTEGER NOT NULL
                    CHECK (heat_loss_cap_bp BETWEEN 1 AND 500),
                roundtrip_target_bp INTEGER NOT NULL
                    CHECK (roundtrip_target_bp BETWEEN 5000 AND 9900),
                starts_on TEXT NOT NULL,
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (hot_temp_c - cold_temp_c >= 50),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN
                    ('approved','operating','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired') = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX gtes_units_idx ON gtes_units(site_id, status, medium)",
            """
            CREATE TABLE gtes_cycles (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES gtes_units(id),
                cycle_on TEXT NOT NULL,
                charged_wh INTEGER NOT NULL CHECK (charged_wh > 0),
                discharged_wh INTEGER NOT NULL
                    CHECK (discharged_wh > 0),
                charge_hours_milli INTEGER NOT NULL
                    CHECK (charge_hours_milli > 0),
                discharge_hours_milli INTEGER NOT NULL
                    CHECK (discharge_hours_milli > 0),
                start_soc_bp INTEGER NOT NULL
                    CHECK (start_soc_bp BETWEEN 0 AND 10000),
                end_soc_bp INTEGER NOT NULL
                    CHECK (end_soc_bp BETWEEN 0 AND 10000),
                peak_temp_c INTEGER NOT NULL
                    CHECK (peak_temp_c BETWEEN 0 AND 925),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (discharged_wh <= charged_wh),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX gtes_cycles_idx ON gtes_cycles(unit_id, status, cycle_on)",
            "CREATE UNIQUE INDEX gtes_cycles_live_idx"
            " ON gtes_cycles(unit_id, cycle_on)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE gtes_audits (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES gtes_units(id),
                audit_on TEXT NOT NULL,
                hold_hours_milli INTEGER NOT NULL
                    CHECK (hold_hours_milli BETWEEN 1000 AND 720000),
                start_wh INTEGER NOT NULL CHECK (start_wh > 0),
                end_wh INTEGER NOT NULL CHECK (end_wh >= 0),
                ambient_temp_c INTEGER NOT NULL
                    CHECK (ambient_temp_c BETWEEN -20 AND 60),
                surface_temp_c INTEGER NOT NULL
                    CHECK (surface_temp_c BETWEEN -20 AND 925),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (end_wh <= start_wh),
                CHECK (surface_temp_c >= ambient_temp_c),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX gtes_audits_idx ON gtes_audits(unit_id, status, audit_on)",
            "CREATE UNIQUE INDEX gtes_audits_live_idx"
            " ON gtes_audits(unit_id, audit_on)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE gtes_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES gtes_units(id),
                checked_on TEXT NOT NULL,
                method TEXT NOT NULL CHECK (method IN
                    ('thermography','surface_survey','core_sample',
                     'ultrasonic')),
                coverage_bp INTEGER NOT NULL
                    CHECK (coverage_bp BETWEEN 1000 AND 10000),
                defects_found INTEGER NOT NULL
                    CHECK (defects_found >= 0),
                max_surface_temp_c INTEGER NOT NULL
                    CHECK (max_surface_temp_c BETWEEN -20 AND 925),
                insulation_thickness_mm INTEGER NOT NULL
                    CHECK (insulation_thickness_mm BETWEEN 10 AND 2000),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','passed','failed','void')),
                decided_by TEXT,
                decided_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK ((status IN ('passed','failed'))
                    = (decided_by IS NOT NULL))
            )
            """,
            "CREATE INDEX gtes_checks_idx ON gtes_checks(unit_id, status, checked_on)",
            "CREATE UNIQUE INDEX gtes_checks_live_idx"
            " ON gtes_checks(unit_id, checked_on, method)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE gtes_tests (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES gtes_units(id),
                tested_on TEXT NOT NULL,
                charged_wh INTEGER NOT NULL CHECK (charged_wh > 0),
                discharged_wh INTEGER NOT NULL
                    CHECK (discharged_wh > 0),
                hold_hours_milli INTEGER NOT NULL
                    CHECK (hold_hours_milli BETWEEN 0 AND 720000),
                peak_temp_c INTEGER NOT NULL
                    CHECK (peak_temp_c BETWEEN 0 AND 925),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (discharged_wh <= charged_wh),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX gtes_tests_idx ON gtes_tests(unit_id, status, tested_on)",
            "CREATE UNIQUE INDEX gtes_tests_live_idx"
            " ON gtes_tests(unit_id, tested_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
