"""Schema migration (version 99): data-centre waste-heat recovery.

This register is the operations ledger for recovering a data
centre's waste heat at the hall boundary: the recovery plants
that capture heat from CRAC air, a liquid cooling loop or an
immersion bath and deliver it to a sink -- a greenhouse, an
aquaculture loop, process-water preheat or absorption cooling.
A plant fixes its hall, heat source, sink, rated recovery
power, maximum loop flow, the supply-temperature floor and
return-temperature ceiling it promises the sink, and the
minimum share of IT load it promises to recover. A heat
exchanger is one plate, shell-and-tube or air-coil unit in the
plant with measured effectiveness, approach temperature and
pressure drop, deriving a prime / standard / degraded grade. A
delivery run is one measured delivery through one approved
exchanger: flow and supply/return temperatures derive the
recovered power and energy (water's specific heat, never
typed), the recovery efficiency against the IT load that made
the heat, and an efficiency grade. A water-quality check
records pH, conductivity, hardness and legionella count in the
recovery loop, deriving a sound / watch / stop health.

Distinct from district heating (``district_heat`` / ``dh_*``:
the network that distributes heat to buildings), industrial
heat pumps (``ihp_*``: machines that lift heat with a
refrigerant cycle) and building retrofit (``retrofit_*``:
fabric measures on the buildings heat goes to): nothing here
distributes, lifts or insulates. The questions are whether
the hall's heat was actually captured at a usable temperature,
what share of the IT load it represents, and whether the loop
water is safe to keep circulating. Approval and verification
are second-person throughout.
"""

from __future__ import annotations

LATEST_99_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        99,
        (
            """
            CREATE TABLE dcw_plants (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                hall_ref TEXT NOT NULL,
                plant_ref TEXT NOT NULL,
                source_kind TEXT NOT NULL CHECK (source_kind IN
                    ('crac_air','liquid_loop','immersion')),
                sink_kind TEXT NOT NULL CHECK (sink_kind IN
                    ('greenhouse','aquaculture',
                     'process_preheat','absorption_cooling')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT NOT NULL,
                rated_recovery_kw_milli INTEGER NOT NULL
                    CHECK (rated_recovery_kw_milli
                        BETWEEN 1000 AND 200000000),
                max_flow_l_s_milli INTEGER NOT NULL
                    CHECK (max_flow_l_s_milli
                        BETWEEN 100 AND 2000000),
                min_supply_temp_milli_c INTEGER NOT NULL
                    CHECK (min_supply_temp_milli_c
                        BETWEEN 20000 AND 70000),
                max_return_temp_milli_c INTEGER NOT NULL
                    CHECK (max_return_temp_milli_c
                        BETWEEN 10000 AND 60000),
                min_efficiency_bp INTEGER NOT NULL
                    CHECK (min_efficiency_bp
                        BETWEEN 1000 AND 9500),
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
            "CREATE INDEX dcw_plants_idx"
            " ON dcw_plants(site_id, source_kind, status)",
            "CREATE UNIQUE INDEX dcw_plants_live_idx"
            " ON dcw_plants(site_id, hall_ref, plant_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE dcw_exchangers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL
                    REFERENCES dcw_plants(id),
                exchanger_ref TEXT NOT NULL,
                exchanger_kind TEXT NOT NULL
                    CHECK (exchanger_kind IN
                    ('plate','shell_tube','air_coil')),
                status TEXT NOT NULL CHECK (status IN
                    ('registered','approved',
                     'decommissioned','rejected')),
                installed_on TEXT NOT NULL,
                rated_kw_milli INTEGER NOT NULL
                    CHECK (rated_kw_milli
                        BETWEEN 1000 AND 200000000),
                effectiveness_bp INTEGER NOT NULL
                    CHECK (effectiveness_bp BETWEEN 1 AND 10000),
                approach_temp_milli_c INTEGER NOT NULL
                    CHECK (approach_temp_milli_c
                        BETWEEN 0 AND 20000),
                pressure_drop_milli_bar INTEGER NOT NULL
                    CHECK (pressure_drop_milli_bar
                        BETWEEN 0 AND 500000),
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
            "CREATE INDEX dcw_exchangers_idx"
            " ON dcw_exchangers(plant_id, exchanger_kind, status)",
            "CREATE UNIQUE INDEX dcw_exchangers_live_idx"
            " ON dcw_exchangers(plant_id, exchanger_ref)"
            " WHERE status <> 'rejected'",
            """
            CREATE TABLE dcw_runs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL
                    REFERENCES dcw_plants(id),
                exchanger_id INTEGER NOT NULL
                    REFERENCES dcw_exchangers(id),
                sink_ref TEXT NOT NULL,
                run_ref TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                ran_on TEXT NOT NULL,
                duration_minutes INTEGER NOT NULL
                    CHECK (duration_minutes BETWEEN 1 AND 10080),
                flow_l_s_milli INTEGER NOT NULL
                    CHECK (flow_l_s_milli BETWEEN 1 AND 2000000),
                supply_temp_milli_c INTEGER NOT NULL
                    CHECK (supply_temp_milli_c
                        BETWEEN 10000 AND 80000),
                return_temp_milli_c INTEGER NOT NULL
                    CHECK (return_temp_milli_c
                        BETWEEN 0 AND 70000),
                it_load_kw_milli INTEGER NOT NULL
                    CHECK (it_load_kw_milli
                        BETWEEN 1000 AND 500000000),
                recovered_power_kw_milli INTEGER NOT NULL
                    CHECK (recovered_power_kw_milli
                        BETWEEN 0 AND 500000000),
                recovered_energy_kwh_milli INTEGER NOT NULL
                    CHECK (recovered_energy_kwh_milli
                        BETWEEN 0 AND 100000000000),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 0 AND 10000),
                efficiency_grade TEXT NOT NULL
                    CHECK (efficiency_grade IN
                    ('A','B','C','D')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (supply_temp_milli_c
                    > return_temp_milli_c),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX dcw_runs_idx"
            " ON dcw_runs(plant_id, status, ran_on)",
            "CREATE UNIQUE INDEX dcw_runs_live_idx"
            " ON dcw_runs(plant_id, run_ref)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE dcw_water_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL
                    REFERENCES dcw_plants(id),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                checked_on TEXT NOT NULL,
                ph_milli INTEGER NOT NULL
                    CHECK (ph_milli BETWEEN 0 AND 14000),
                conductivity_us_cm INTEGER NOT NULL
                    CHECK (conductivity_us_cm
                        BETWEEN 0 AND 200000),
                hardness_mg_l_milli INTEGER NOT NULL
                    CHECK (hardness_mg_l_milli
                        BETWEEN 0 AND 2000000),
                legionella_cfu_l INTEGER NOT NULL
                    CHECK (legionella_cfu_l
                        BETWEEN 0 AND 10000000),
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
            "CREATE INDEX dcw_water_idx"
            " ON dcw_water_checks(plant_id, status, checked_on)",
            "CREATE UNIQUE INDEX dcw_water_live_idx"
            " ON dcw_water_checks(plant_id, checked_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
