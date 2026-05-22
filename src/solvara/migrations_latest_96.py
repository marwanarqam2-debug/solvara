"""Schema migration (version 96): industrial heat-pump fleet.

Version 95 is reserved by the parallel round; gaps are tolerated
until the rounds merge in order. This register is the operations
ledger for a fleet of industrial heat pumps lifting low-grade
heat -- waste heat, river or seawater, ground, air or sewage --
to a useful sink temperature for a process or a building loop.
A unit fixes its source kind, refrigerant and compressor, its
rated heat and power (so rated COP is derived, never typed),
the source and sink temperature envelope it was built for and
the minimum COP it must hold. A loop is the unit's one live
source or sink circuit, with design flow and supply/return
temperatures, so design delta-T and thermal capacity are
derived. A performance run is one measured period on an active
unit -- source and sink temperatures inside the envelope, heat
delivered against electricity plus auxiliaries -- with COP,
temperature lift, efficiency grade and pass/fail derived; the
seasonal COP is the energy-weighted figure over verified runs.
A refrigerant check records charge, leakage and top-up with
suction/discharge pressure, superheat, subcooling and moisture,
deriving leak share and a tight / watch / repair health grade.

Distinct from district heating (``dh_*``: network substations
and heat delivered to customers), geoheat (``geoheat_*``:
geothermal borehole fields), long-duration thermal storage
and building retrofit: nothing here distributes heat, drills,
stores it seasonally or insulates a building. The questions
are whether each machine lifts heat at the COP it promised,
whether both its loops are in service, and whether its
refrigerant charge is staying inside it. Approval, retirement
and verification are second-person.
"""

from __future__ import annotations

LATEST_96_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        96,
        (
            """
            CREATE TABLE ihp_units (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                plant_ref TEXT NOT NULL,
                unit_ref TEXT NOT NULL,
                source_kind TEXT NOT NULL CHECK (source_kind IN
                    ('waste_heat','river','seawater','ground',
                     'air','sewage')),
                refrigerant TEXT NOT NULL CHECK (refrigerant IN
                    ('r717_ammonia','r744_co2','r1234ze',
                     'r290_propane')),
                compressor_kind TEXT NOT NULL
                    CHECK (compressor_kind IN
                    ('screw','centrifugal','reciprocating',
                     'scroll')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT NOT NULL,
                rated_heat_kw INTEGER NOT NULL
                    CHECK (rated_heat_kw BETWEEN 10 AND 200000),
                rated_power_kw INTEGER NOT NULL
                    CHECK (rated_power_kw BETWEEN 5 AND 100000),
                source_temp_min_milli_c INTEGER NOT NULL
                    CHECK (source_temp_min_milli_c
                        BETWEEN -20000 AND 80000),
                source_temp_max_milli_c INTEGER NOT NULL
                    CHECK (source_temp_max_milli_c
                        BETWEEN -10000 AND 100000),
                sink_temp_min_milli_c INTEGER NOT NULL
                    CHECK (sink_temp_min_milli_c
                        BETWEEN 20000 AND 180000),
                sink_temp_max_milli_c INTEGER NOT NULL
                    CHECK (sink_temp_max_milli_c
                        BETWEEN 30000 AND 200000),
                min_cop_milli INTEGER NOT NULL
                    CHECK (min_cop_milli BETWEEN 1000 AND 8000),
                design_life_years INTEGER NOT NULL
                    CHECK (design_life_years BETWEEN 5 AND 40),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (source_temp_min_milli_c
                    < source_temp_max_milli_c),
                CHECK (sink_temp_min_milli_c
                    < sink_temp_max_milli_c),
                CHECK (source_temp_min_milli_c
                    < sink_temp_max_milli_c),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired')
                    = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX ihp_units_idx"
            " ON ihp_units(site_id, source_kind, status)",
            "CREATE UNIQUE INDEX ihp_units_live_idx"
            " ON ihp_units(site_id, plant_ref, unit_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE ihp_loops (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ihp_units(id),
                loop_kind TEXT NOT NULL CHECK (loop_kind IN
                    ('source','sink')),
                medium TEXT NOT NULL CHECK (medium IN
                    ('water','glycol','brine','steam','oil')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','retired')),
                commissioned_on TEXT NOT NULL,
                design_flow_milli_l_s INTEGER NOT NULL
                    CHECK (design_flow_milli_l_s
                        BETWEEN 100 AND 10000000),
                supply_temp_milli_c INTEGER NOT NULL
                    CHECK (supply_temp_milli_c
                        BETWEEN -20000 AND 200000),
                return_temp_milli_c INTEGER NOT NULL
                    CHECK (return_temp_milli_c
                        BETWEEN -20000 AND 200000),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar
                        BETWEEN 100 AND 100000),
                pipe_dn_mm INTEGER NOT NULL
                    CHECK (pipe_dn_mm BETWEEN 15 AND 2000),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (supply_temp_milli_c > return_temp_milli_c),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status <> 'active'
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired')
                    = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX ihp_loops_idx"
            " ON ihp_loops(unit_id, loop_kind, status)",
            "CREATE UNIQUE INDEX ihp_loops_live_idx"
            " ON ihp_loops(unit_id, loop_kind)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE ihp_runs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ihp_units(id),
                run_ref TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                run_on TEXT NOT NULL,
                duration_minutes INTEGER NOT NULL
                    CHECK (duration_minutes BETWEEN 15 AND 10080),
                source_temp_milli_c INTEGER NOT NULL
                    CHECK (source_temp_milli_c
                        BETWEEN -20000 AND 100000),
                sink_temp_milli_c INTEGER NOT NULL
                    CHECK (sink_temp_milli_c
                        BETWEEN 20000 AND 200000),
                heat_kwh_milli INTEGER NOT NULL
                    CHECK (heat_kwh_milli BETWEEN 1 AND 100000000000),
                electricity_kwh_milli INTEGER NOT NULL
                    CHECK (electricity_kwh_milli
                        BETWEEN 1 AND 100000000000),
                aux_kwh_milli INTEGER NOT NULL
                    CHECK (aux_kwh_milli BETWEEN 0 AND 100000000000),
                cop_milli INTEGER NOT NULL
                    CHECK (cop_milli BETWEEN 0 AND 20000),
                lift_milli_c INTEGER NOT NULL
                    CHECK (lift_milli_c BETWEEN -120000 AND 220000),
                grade TEXT NOT NULL CHECK (grade IN
                    ('excellent','good','fair','poor')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (sink_temp_milli_c > source_temp_milli_c),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX ihp_runs_idx"
            " ON ihp_runs(unit_id, status, run_on)",
            "CREATE UNIQUE INDEX ihp_runs_live_idx"
            " ON ihp_runs(unit_id, run_ref)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE ihp_refrigerant_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ihp_units(id),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                checked_on TEXT NOT NULL,
                charge_kg_milli INTEGER NOT NULL
                    CHECK (charge_kg_milli BETWEEN 1000 AND 100000000),
                leaked_kg_milli INTEGER NOT NULL
                    CHECK (leaked_kg_milli BETWEEN 0 AND 100000000),
                topup_kg_milli INTEGER NOT NULL
                    CHECK (topup_kg_milli BETWEEN 0 AND 100000000),
                suction_pressure_milli_bar INTEGER NOT NULL
                    CHECK (suction_pressure_milli_bar
                        BETWEEN 100 AND 100000),
                discharge_pressure_milli_bar INTEGER NOT NULL
                    CHECK (discharge_pressure_milli_bar
                        BETWEEN 100 AND 200000),
                superheat_milli_c INTEGER NOT NULL
                    CHECK (superheat_milli_c BETWEEN 0 AND 30000),
                subcooling_milli_c INTEGER NOT NULL
                    CHECK (subcooling_milli_c BETWEEN 0 AND 30000),
                moisture_ppm INTEGER NOT NULL
                    CHECK (moisture_ppm BETWEEN 0 AND 10000),
                leak_bp INTEGER NOT NULL
                    CHECK (leak_bp BETWEEN 0 AND 10000),
                health TEXT NOT NULL CHECK (health IN
                    ('tight','watch','repair')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (leaked_kg_milli <= charge_kg_milli),
                CHECK (topup_kg_milli <= charge_kg_milli),
                CHECK (discharge_pressure_milli_bar
                    > suction_pressure_milli_bar),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX ihp_refrigerant_idx"
            " ON ihp_refrigerant_checks(unit_id, status, checked_on)",
            "CREATE UNIQUE INDEX ihp_refrigerant_live_idx"
            " ON ihp_refrigerant_checks(unit_id, checked_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
