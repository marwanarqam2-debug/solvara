"""Schema migration (version 101): offshore hydrogen production.

This register is the operations ledger for a platform that makes
hydrogen at sea -- a fixed jacket, semi-submersible, spar or
tension-leg platform carrying electrolyser stacks fed by offshore
wind, wave or a grid cable, desalinating seawater on deck and
exporting hydrogen by pipeline or shuttle. A platform fixes its
kind, power source, water depth, deck electrical capacity, the
hydrogen rate and export-pressure ceilings it may run at, and the
promises a production run must meet there: minimum LHV
efficiency and minimum hydrogen purity. An electrolyser stack is
one installed unit allocated to one platform, with nominal
efficiency and degradation deriving a prime / standard / degraded
grade. A production run is one dated production period on one
approved stack: electrical energy in against the stack's rated
power and the platform's rate ceiling, with efficiency (hydrogen
LHV energy out over electricity in), specific energy, export
share, seawater intake per kilogram and an A-D efficiency grade
all derived, never typed. A marine safety check records wave
height, wind, visibility, gas-detector coverage and lifeboat
capacity, deriving a sound / watch / stop health.

Distinct from onshore hydrogen production (``hydrogen_*``:
electrolysers on land), the hydrogen network (``h2net_*``:
pipelines and caverns moving hydrogen made elsewhere), marine
operations (``marine_*``: vessels and charters) and offshore
substations (``oss_*``: exporting electricity, not molecules):
nothing here charters a vessel, stores gas in a cavern or
transforms voltage for shore. The questions are whether the
stack was efficient enough, whether the run actually converted
electricity to exported hydrogen at the promised efficiency and
purity, and whether the marine safety evidence is current.
Approval, retirement and verification are second-person
throughout.
"""

from __future__ import annotations

LATEST_101_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        101,
        (
            """
            CREATE TABLE ohp_platforms (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                field_ref TEXT NOT NULL,
                platform_ref TEXT NOT NULL,
                platform_kind TEXT NOT NULL CHECK (platform_kind IN
                    ('fixed_jacket','semi_submersible','spar',
                     'tension_leg')),
                power_source TEXT NOT NULL
                    CHECK (power_source IN
                    ('offshore_wind','wind_wave','grid_cable')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT NOT NULL,
                water_depth_m_milli INTEGER NOT NULL
                    CHECK (water_depth_m_milli
                        BETWEEN 1000 AND 3000000),
                deck_power_mw_milli INTEGER NOT NULL
                    CHECK (deck_power_mw_milli
                        BETWEEN 1000 AND 2000000),
                max_h2_rate_kg_day_milli INTEGER NOT NULL
                    CHECK (max_h2_rate_kg_day_milli
                        BETWEEN 1000 AND 1000000000),
                max_export_pressure_bar_milli INTEGER NOT NULL
                    CHECK (max_export_pressure_bar_milli
                        BETWEEN 1000 AND 500000),
                min_efficiency_bp INTEGER NOT NULL
                    CHECK (min_efficiency_bp BETWEEN 1000 AND 10000),
                min_purity_bp INTEGER NOT NULL
                    CHECK (min_purity_bp BETWEEN 9000 AND 10000),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired')
                    = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX ohp_platforms_idx"
            " ON ohp_platforms(site_id, platform_kind, status)",
            "CREATE UNIQUE INDEX ohp_platforms_live_idx"
            " ON ohp_platforms(site_id, field_ref, platform_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE ohp_stacks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                platform_id INTEGER NOT NULL
                    REFERENCES ohp_platforms(id),
                stack_ref TEXT NOT NULL,
                technology TEXT NOT NULL CHECK (technology IN
                    ('pem','alkaline','soec','aem')),
                status TEXT NOT NULL CHECK (status IN
                    ('received','approved','decommissioned',
                     'rejected')),
                installed_on TEXT NOT NULL,
                rated_power_mw_milli INTEGER NOT NULL
                    CHECK (rated_power_mw_milli
                        BETWEEN 100 AND 2000000),
                cell_count INTEGER NOT NULL
                    CHECK (cell_count BETWEEN 1 AND 100000),
                nominal_efficiency_bp INTEGER NOT NULL
                    CHECK (nominal_efficiency_bp
                        BETWEEN 1000 AND 10000),
                degradation_bp_1000h INTEGER NOT NULL
                    CHECK (degradation_bp_1000h
                        BETWEEN 0 AND 10000),
                grade TEXT NOT NULL CHECK (grade IN
                    ('prime','standard','degraded')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('approved','decommissioned')
                    OR approved_by IS NOT NULL)
            )
            """,
            "CREATE INDEX ohp_stacks_idx"
            " ON ohp_stacks(platform_id, technology, status)",
            "CREATE UNIQUE INDEX ohp_stacks_live_idx"
            " ON ohp_stacks(platform_id, stack_ref)"
            " WHERE status <> 'rejected'",
            """
            CREATE TABLE ohp_runs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                platform_id INTEGER NOT NULL
                    REFERENCES ohp_platforms(id),
                stack_id INTEGER NOT NULL
                    REFERENCES ohp_stacks(id),
                run_ref TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                produced_on TEXT NOT NULL,
                duration_hours INTEGER NOT NULL
                    CHECK (duration_hours BETWEEN 1 AND 744),
                energy_input_mwh_milli INTEGER NOT NULL
                    CHECK (energy_input_mwh_milli
                        BETWEEN 1 AND 1000000000),
                seawater_intake_m3_milli INTEGER NOT NULL
                    CHECK (seawater_intake_m3_milli
                        BETWEEN 0 AND 1000000000),
                h2_produced_kg_milli INTEGER NOT NULL
                    CHECK (h2_produced_kg_milli
                        BETWEEN 1 AND 1000000000),
                h2_exported_kg_milli INTEGER NOT NULL
                    CHECK (h2_exported_kg_milli
                        BETWEEN 0 AND 1000000000),
                purity_bp INTEGER NOT NULL
                    CHECK (purity_bp BETWEEN 0 AND 10000),
                export_pressure_bar_milli INTEGER NOT NULL
                    CHECK (export_pressure_bar_milli
                        BETWEEN 0 AND 500000),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 0 AND 100000),
                specific_energy_kwh_kg_milli INTEGER NOT NULL
                    CHECK (specific_energy_kwh_kg_milli
                        BETWEEN 0 AND 1000000000),
                export_share_bp INTEGER NOT NULL
                    CHECK (export_share_bp BETWEEN 0 AND 10000),
                intake_m3_kg_milli INTEGER NOT NULL
                    CHECK (intake_m3_kg_milli
                        BETWEEN 0 AND 1000000000),
                efficiency_grade TEXT NOT NULL
                    CHECK (efficiency_grade IN ('A','B','C','D')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (h2_exported_kg_milli
                    <= h2_produced_kg_milli),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX ohp_runs_idx"
            " ON ohp_runs(platform_id, status, produced_on)",
            "CREATE UNIQUE INDEX ohp_runs_live_idx"
            " ON ohp_runs(platform_id, run_ref)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE ohp_marine_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                platform_id INTEGER NOT NULL
                    REFERENCES ohp_platforms(id),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                checked_on TEXT NOT NULL,
                wave_height_m_milli INTEGER NOT NULL
                    CHECK (wave_height_m_milli
                        BETWEEN 0 AND 50000),
                wind_speed_m_s_milli INTEGER NOT NULL
                    CHECK (wind_speed_m_s_milli
                        BETWEEN 0 AND 80000),
                visibility_m INTEGER NOT NULL
                    CHECK (visibility_m BETWEEN 0 AND 100000),
                gas_detector_coverage_bp INTEGER NOT NULL
                    CHECK (gas_detector_coverage_bp
                        BETWEEN 0 AND 10000),
                lifeboat_capacity_bp INTEGER NOT NULL
                    CHECK (lifeboat_capacity_bp
                        BETWEEN 0 AND 20000),
                health TEXT NOT NULL CHECK (health IN
                    ('sound','watch','stop')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX ohp_marine_checks_idx"
            " ON ohp_marine_checks(platform_id, status, checked_on)",
            "CREATE UNIQUE INDEX ohp_marine_checks_live_idx"
            " ON ohp_marine_checks(platform_id, checked_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
