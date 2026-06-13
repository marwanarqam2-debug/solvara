"""Schema migration (version 97): green cement kiln electrification.

This register is the operations ledger for electrified cement
kiln lines -- plasma, induction, resistive or microwave heating
replacing part or all of the fossil burner flame, with
alternative fuels making up the remaining thermal input. A kiln
line fixes its kiln and heating kind, rated clinker output and
electric power (so specific electric energy is derived, never
typed), the burning temperature it can hold, and two promises:
the minimum electric share of heat input and the maximum carbon
intensity per tonne of clinker. An alternative-fuel lot is one
delivery to one line -- biomass, refuse-derived fuel, waste oil,
sewage sludge or tyre chips -- with quantity, calorific value,
moisture, ash, chlorine and biogenic share, so usable quantity,
usable energy and fossil share are derived. A clinker batch is
one production day on an active line drawing on an approved
lot: raw meal in, clinker out, electric and thermal energy,
alternative fuel burned, and process, fuel and electricity
carbon dioxide, deriving total emissions, carbon intensity and
grade, electric share and pass/fail against the line's two
promises. An emissions check is one stack measurement --
nitrogen and sulphur oxides, dust, carbon monoxide and mercury
-- deriving a clean / watch / breach health grade.

Distinct from carbon capture (``ccus_*``: captured carbon
dioxide transport and storage), green-steel direct reduction
(``dri_*``: hydrogen shaft furnaces) and building retrofit
(``retrofit_*``: insulating buildings): nothing here captures
carbon, reduces iron ore or retrofits a building. The process
carbon dioxide from calcining limestone is counted, not hidden,
which is why intensity is judged per tonne of clinker.
Approval, retirement and verification are second-person.
"""

from __future__ import annotations

LATEST_97_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        97,
        (
            """
            CREATE TABLE gck_kiln_lines (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                plant_ref TEXT NOT NULL,
                line_ref TEXT NOT NULL,
                kiln_kind TEXT NOT NULL CHECK (kiln_kind IN
                    ('rotary','shaft','fluidised_bed')),
                heating_kind TEXT NOT NULL CHECK (heating_kind IN
                    ('plasma','induction','resistive','microwave')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT NOT NULL,
                rated_clinker_tpd INTEGER NOT NULL
                    CHECK (rated_clinker_tpd BETWEEN 50 AND 20000),
                rated_power_kw INTEGER NOT NULL
                    CHECK (rated_power_kw BETWEEN 500 AND 500000),
                max_burning_temp_milli_c INTEGER NOT NULL
                    CHECK (max_burning_temp_milli_c
                        BETWEEN 1300000 AND 1650000),
                min_electric_share_bp INTEGER NOT NULL
                    CHECK (min_electric_share_bp
                        BETWEEN 1000 AND 10000),
                max_carbon_milli_kg_t INTEGER NOT NULL
                    CHECK (max_carbon_milli_kg_t
                        BETWEEN 50000 AND 900000),
                design_life_years INTEGER NOT NULL
                    CHECK (design_life_years BETWEEN 5 AND 60),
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
            "CREATE INDEX gck_lines_idx" " ON gck_kiln_lines(site_id, heating_kind, status)",
            "CREATE UNIQUE INDEX gck_lines_live_idx"
            " ON gck_kiln_lines(site_id, plant_ref, line_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE gck_fuel_lots (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL
                    REFERENCES gck_kiln_lines(id),
                lot_ref TEXT NOT NULL,
                fuel_kind TEXT NOT NULL CHECK (fuel_kind IN
                    ('biomass','refuse_derived','waste_oil',
                     'sewage_sludge','tyre_chips')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','retired')),
                received_on TEXT NOT NULL,
                quantity_kg_milli INTEGER NOT NULL
                    CHECK (quantity_kg_milli
                        BETWEEN 1 AND 100000000000),
                calorific_milli_mj_kg INTEGER NOT NULL
                    CHECK (calorific_milli_mj_kg
                        BETWEEN 1000 AND 60000),
                moisture_bp INTEGER NOT NULL
                    CHECK (moisture_bp BETWEEN 0 AND 9000),
                ash_bp INTEGER NOT NULL
                    CHECK (ash_bp BETWEEN 0 AND 9000),
                chlorine_milli_ppm INTEGER NOT NULL
                    CHECK (chlorine_milli_ppm
                        BETWEEN 0 AND 100000000),
                biogenic_bp INTEGER NOT NULL
                    CHECK (biogenic_bp BETWEEN 0 AND 10000),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (moisture_bp + ash_bp <= 10000),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status <> 'active'
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired')
                    = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX gck_fuel_idx" " ON gck_fuel_lots(line_id, fuel_kind, status)",
            "CREATE UNIQUE INDEX gck_fuel_live_idx"
            " ON gck_fuel_lots(line_id, lot_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE gck_clinker_batches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL
                    REFERENCES gck_kiln_lines(id),
                fuel_lot_id INTEGER NOT NULL
                    REFERENCES gck_fuel_lots(id),
                batch_ref TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                produced_on TEXT NOT NULL,
                clinker_kg_milli INTEGER NOT NULL
                    CHECK (clinker_kg_milli
                        BETWEEN 1 AND 100000000000),
                raw_meal_kg_milli INTEGER NOT NULL
                    CHECK (raw_meal_kg_milli
                        BETWEEN 1 AND 200000000000),
                electricity_kwh_milli INTEGER NOT NULL
                    CHECK (electricity_kwh_milli
                        BETWEEN 0 AND 100000000000),
                thermal_kwh_milli INTEGER NOT NULL
                    CHECK (thermal_kwh_milli
                        BETWEEN 0 AND 100000000000),
                alt_fuel_kg_milli INTEGER NOT NULL
                    CHECK (alt_fuel_kg_milli
                        BETWEEN 0 AND 100000000000),
                process_co2_kg_milli INTEGER NOT NULL
                    CHECK (process_co2_kg_milli
                        BETWEEN 0 AND 100000000000),
                fuel_co2_kg_milli INTEGER NOT NULL
                    CHECK (fuel_co2_kg_milli
                        BETWEEN 0 AND 100000000000),
                electricity_co2_kg_milli INTEGER NOT NULL
                    CHECK (electricity_co2_kg_milli
                        BETWEEN 0 AND 100000000000),
                total_co2_kg_milli INTEGER NOT NULL
                    CHECK (total_co2_kg_milli
                        BETWEEN 0 AND 300000000000),
                carbon_intensity_milli_kg_t INTEGER NOT NULL
                    CHECK (carbon_intensity_milli_kg_t
                        BETWEEN 0 AND 3000000),
                electric_share_bp INTEGER NOT NULL
                    CHECK (electric_share_bp BETWEEN 0 AND 10000),
                free_lime_bp INTEGER NOT NULL
                    CHECK (free_lime_bp BETWEEN 0 AND 10000),
                c3s_bp INTEGER NOT NULL
                    CHECK (c3s_bp BETWEEN 0 AND 10000),
                burning_temp_milli_c INTEGER NOT NULL
                    CHECK (burning_temp_milli_c
                        BETWEEN 1000000 AND 1650000),
                grade TEXT NOT NULL CHECK (grade IN
                    ('low_carbon','transitional','conventional',
                     'off_spec')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (clinker_kg_milli <= raw_meal_kg_milli),
                CHECK (electricity_kwh_milli + thermal_kwh_milli
                    > 0),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX gck_batches_idx" " ON gck_clinker_batches(line_id, status, produced_on)",
            "CREATE UNIQUE INDEX gck_batches_live_idx"
            " ON gck_clinker_batches(line_id, batch_ref)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE gck_emissions_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL
                    REFERENCES gck_kiln_lines(id),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                checked_on TEXT NOT NULL,
                stack_temp_milli_c INTEGER NOT NULL
                    CHECK (stack_temp_milli_c
                        BETWEEN 0 AND 600000),
                oxygen_bp INTEGER NOT NULL
                    CHECK (oxygen_bp BETWEEN 0 AND 2100),
                flow_milli_m3_s INTEGER NOT NULL
                    CHECK (flow_milli_m3_s
                        BETWEEN 1 AND 1000000000),
                nox_milli_mg_m3 INTEGER NOT NULL
                    CHECK (nox_milli_mg_m3
                        BETWEEN 0 AND 10000000),
                so2_milli_mg_m3 INTEGER NOT NULL
                    CHECK (so2_milli_mg_m3
                        BETWEEN 0 AND 10000000),
                dust_milli_mg_m3 INTEGER NOT NULL
                    CHECK (dust_milli_mg_m3
                        BETWEEN 0 AND 10000000),
                co_milli_mg_m3 INTEGER NOT NULL
                    CHECK (co_milli_mg_m3
                        BETWEEN 0 AND 100000000),
                mercury_milli_ug_m3 INTEGER NOT NULL
                    CHECK (mercury_milli_ug_m3
                        BETWEEN 0 AND 1000000),
                health TEXT NOT NULL CHECK (health IN
                    ('clean','watch','breach')),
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
            "CREATE INDEX gck_checks_idx" " ON gck_emissions_checks(line_id, status, checked_on)",
            "CREATE UNIQUE INDEX gck_checks_live_idx"
            " ON gck_emissions_checks(line_id, checked_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
