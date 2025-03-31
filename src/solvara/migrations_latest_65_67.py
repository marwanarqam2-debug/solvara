"""Schema migrations (versions 65-67), split from ``migrations_latest``.

Append-only and verbatim: ``migrations_latest`` concatenates the split
modules in version order; shipped migrations are never
edited in place.
"""

from __future__ import annotations

LATEST_65_67_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        65,
        (
            """
            CREATE TABLE gf_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES gf_units(id),
                contract_id INTEGER REFERENCES gf_contracts(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('frequency_drop','frequency_rise','voltage_dip',
                     'islanding','test')),
                occurred_on TEXT NOT NULL,
                rocof_milli_hz_per_s INTEGER NOT NULL
                    CHECK (rocof_milli_hz_per_s >= 0),
                freq_deviation_milli_hz INTEGER NOT NULL
                    CHECK (freq_deviation_milli_hz >= 0),
                response_w INTEGER NOT NULL CHECK (response_w >= 0),
                response_ms INTEGER NOT NULL CHECK (response_ms >= 0),
                duration_s INTEGER NOT NULL CHECK (duration_s > 0),
                energy_wh INTEGER NOT NULL CHECK (energy_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= occurred_on),
                CHECK (energy_wh * 3600 <= response_w * duration_s + 3600)
            )
            """,
            "CREATE INDEX gf_events_idx" " ON gf_events(unit_id, status, occurred_on)",
            """
            CREATE TABLE gf_settlements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL REFERENCES gf_contracts(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                available_minutes INTEGER NOT NULL
                    CHECK (available_minutes >= 0),
                period_minutes INTEGER NOT NULL CHECK (period_minutes > 0),
                delivered_wh INTEGER NOT NULL CHECK (delivered_wh >= 0),
                amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
                due_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','settled','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK (available_minutes <= period_minutes),
                CHECK (due_on >= period_end),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status IN ('confirmed','settled'))
                    = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_start)
            )
            """,
            "CREATE INDEX gf_settlements_idx"
            " ON gf_settlements(contract_id, status, period_start)",
        ),
    ),
    (
        66,
        (
            """
            CREATE TABLE decom_surveys (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                program_id INTEGER NOT NULL REFERENCES decom_programs(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('soil','water','vegetation','erosion','biodiversity',
                     'contamination','final')),
                surveyed_on TEXT NOT NULL,
                score_bp INTEGER NOT NULL
                    CHECK (score_bp BETWEEN 0 AND 10000),
                threshold_bp INTEGER NOT NULL
                    CHECK (threshold_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                       = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL
                       OR verified_on >= surveyed_on)
            )
            """,
            "CREATE INDEX decom_surveys_idx"
            " ON decom_surveys(program_id, status, kind, surveyed_on)",
        ),
    ),
    (
        67,
        (
            """
            CREATE TABLE dlr_lines (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                from_node TEXT NOT NULL,
                to_node TEXT NOT NULL,
                voltage_kv INTEGER NOT NULL
                    CHECK (voltage_kv BETWEEN 1 AND 1500),
                conductor TEXT NOT NULL CHECK (conductor IN
                    ('acsr','accc','htls','aaac','copper')),
                length_m INTEGER NOT NULL CHECK (length_m > 0),
                static_rating_w INTEGER NOT NULL
                    CHECK (static_rating_w > 0),
                emergency_rating_w INTEGER NOT NULL
                    CHECK (emergency_rating_w > 0),
                max_conductor_temp_tenths INTEGER NOT NULL
                    CHECK (max_conductor_temp_tenths
                           BETWEEN 500 AND 2500),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (emergency_rating_w >= static_rating_w),
                CHECK (from_node <> to_node)
            )
            """,
            "CREATE INDEX dlr_lines_idx" " ON dlr_lines(site_id, status)",
            """
            CREATE TABLE dlr_sensors (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL REFERENCES dlr_lines(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('weather_station','conductor_temperature',
                     'sag_tension','current','vibration','ice')),
                span_ref TEXT NOT NULL,
                installed_on TEXT NOT NULL,
                calibration_due_on TEXT NOT NULL,
                accuracy_bp INTEGER NOT NULL
                    CHECK (accuracy_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (calibration_due_on > installed_on)
            )
            """,
            "CREATE INDEX dlr_sensors_idx" " ON dlr_sensors(line_id, status, kind)",
            """
            CREATE TABLE dlr_assessments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL REFERENCES dlr_lines(id),
                assessed_on TEXT NOT NULL,
                ambient_temp_tenths INTEGER NOT NULL
                    CHECK (ambient_temp_tenths BETWEEN -600 AND 600),
                wind_speed_tenths INTEGER NOT NULL
                    CHECK (wind_speed_tenths BETWEEN 0 AND 600),
                solar_w_m2 INTEGER NOT NULL
                    CHECK (solar_w_m2 BETWEEN 0 AND 1500),
                conductor_temp_tenths INTEGER NOT NULL
                    CHECK (conductor_temp_tenths BETWEEN 0 AND 3000),
                dynamic_rating_w INTEGER NOT NULL
                    CHECK (dynamic_rating_w > 0),
                limiting_factor TEXT NOT NULL CHECK (limiting_factor IN
                    ('ambient_temperature','wind_cooling',
                     'solar_heating','conductor_limit',
                     'emergency_cap','static_floor')),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                       = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL
                       OR verified_on >= assessed_on)
            )
            """,
            "CREATE INDEX dlr_assessments_idx" " ON dlr_assessments(line_id, status, assessed_on)",
            """
            CREATE TABLE dlr_bookings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL REFERENCES dlr_lines(id),
                counterparty TEXT NOT NULL,
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                capacity_w INTEGER NOT NULL CHECK (capacity_w > 0),
                price_cents_per_kw INTEGER NOT NULL
                    CHECK (price_cents_per_kw >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','completed','cancelled')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK ((confirmed_by IS NULL)
                       = (confirmed_on IS NULL)),
                CHECK (status NOT IN ('confirmed','completed')
                       OR confirmed_by IS NOT NULL),
                CHECK (status <> 'draft' OR confirmed_by IS NULL),
                CHECK (confirmed_on IS NULL
                       OR confirmed_on >= starts_on)
            )
            """,
            "CREATE INDEX dlr_bookings_idx" " ON dlr_bookings(line_id, status, starts_on)",
        ),
    ),
    (
        68,
        (
            "\n            CREATE TABLE gf_units (\n                id INTEGER PRIMARY KEY,\n                code TEXT NOT NULL UNIQUE,\n                site_id INTEGER NOT NULL REFERENCES sites(id),\n                name TEXT NOT NULL,\n                control_mode TEXT NOT NULL CHECK (control_mode IN\n                    ('droop','virtual_synchronous_machine',\n                     'virtual_oscillator','matching_control')),\n                rated_w INTEGER NOT NULL CHECK (rated_w > 0),\n                operating_w INTEGER NOT NULL CHECK (operating_w >= 0),\n                inertia_milli_s INTEGER NOT NULL\n                    CHECK (inertia_milli_s BETWEEN 500 AND 20000),\n                droop_bp INTEGER NOT NULL\n                    CHECK (droop_bp BETWEEN 100 AND 1000),\n                nominal_freq_milli_hz INTEGER NOT NULL\n                    CHECK (nominal_freq_milli_hz IN (50000, 60000)),\n                fault_current_milli_pu INTEGER NOT NULL\n                    CHECK (fault_current_milli_pu BETWEEN 1000 AND 4000),\n                status TEXT NOT NULL CHECK (status IN\n                    ('draft','active','suspended','retired')),\n                created_by TEXT NOT NULL,\n                note TEXT NOT NULL DEFAULT '',\n                created_at TEXT NOT NULL,\n                updated_at TEXT NOT NULL,\n                CHECK (operating_w <= rated_w)\n            )\n            ",
            "CREATE INDEX gf_units_idx ON gf_units(site_id, status)",
            "\n            CREATE TABLE gf_tests (\n                id INTEGER PRIMARY KEY,\n                code TEXT NOT NULL UNIQUE,\n                unit_id INTEGER NOT NULL REFERENCES gf_units(id),\n                kind TEXT NOT NULL CHECK (kind IN\n                    ('inertia_step','droop','voltage','fault_current',\n                     'island_transition')),\n                tested_on TEXT NOT NULL,\n                measured_inertia_milli_s INTEGER NOT NULL\n                    CHECK (measured_inertia_milli_s BETWEEN 1 AND 30000),\n                measured_droop_bp INTEGER NOT NULL\n                    CHECK (measured_droop_bp BETWEEN 1 AND 2000),\n                response_ms INTEGER NOT NULL CHECK (response_ms >= 0),\n                status TEXT NOT NULL CHECK (status IN\n                    ('recorded','verified','void')),\n                created_by TEXT NOT NULL,\n                verified_by TEXT,\n                verified_on TEXT,\n                note TEXT NOT NULL DEFAULT '',\n                created_at TEXT NOT NULL,\n                updated_at TEXT NOT NULL,\n                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),\n                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),\n                CHECK (verified_on IS NULL OR verified_on >= tested_on)\n            )\n            ",
            "CREATE INDEX gf_tests_idx ON gf_tests(unit_id, status, tested_on)",
            "\n            CREATE TABLE gf_contracts (\n                id INTEGER PRIMARY KEY,\n                code TEXT NOT NULL UNIQUE,\n                unit_id INTEGER NOT NULL REFERENCES gf_units(id),\n                buyer TEXT NOT NULL,\n                service TEXT NOT NULL CHECK (service IN\n                    ('synthetic_inertia','fast_frequency_response',\n                     'voltage_support','fault_current','islanding_support')),\n                starts_on TEXT NOT NULL,\n                ends_on TEXT NOT NULL,\n                committed_w INTEGER NOT NULL CHECK (committed_w > 0),\n                min_inertia_milli_s INTEGER NOT NULL\n                    CHECK (min_inertia_milli_s BETWEEN 500 AND 20000),\n                rate_cents_per_kw_month INTEGER NOT NULL\n                    CHECK (rate_cents_per_kw_month > 0),\n                response_deadline_ms INTEGER NOT NULL\n                    CHECK (response_deadline_ms BETWEEN 1 AND 5000),\n                status TEXT NOT NULL CHECK (status IN\n                    ('draft','active','suspended','expired','terminated')),\n                created_by TEXT NOT NULL,\n                note TEXT NOT NULL DEFAULT '',\n                created_at TEXT NOT NULL,\n                updated_at TEXT NOT NULL,\n                CHECK (ends_on > starts_on)\n            )\n            ",
            "CREATE INDEX gf_contracts_idx ON gf_contracts(unit_id, service, status, starts_on)",
            "\n            CREATE TABLE decom_programs (\n                id INTEGER PRIMARY KEY,\n                code TEXT NOT NULL UNIQUE,\n                site_id INTEGER NOT NULL REFERENCES sites(id),\n                name TEXT NOT NULL,\n                target_land_use TEXT NOT NULL CHECK (target_land_use IN\n                    ('agriculture','grazing','habitat','wetland',\n                     'solar_repower','industrial','other')),\n                status TEXT NOT NULL CHECK (status IN\n                    ('draft','active','suspended','completed','cancelled')),\n                planned_start_on TEXT NOT NULL,\n                planned_end_on TEXT NOT NULL,\n                area_m2 INTEGER NOT NULL CHECK (area_m2 > 0),\n                budget_cents INTEGER NOT NULL CHECK (budget_cents >= 0),\n                created_by TEXT NOT NULL,\n                completed_by TEXT,\n                completed_on TEXT,\n                note TEXT NOT NULL DEFAULT '',\n                created_at TEXT NOT NULL,\n                updated_at TEXT NOT NULL,\n                CHECK (planned_end_on > planned_start_on),\n                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),\n                CHECK ((status = 'completed') = (completed_by IS NOT NULL)),\n                CHECK (completed_on IS NULL\n                       OR completed_on >= planned_start_on)\n            )\n            ",
            "CREATE INDEX decom_programs_idx ON decom_programs(site_id, status, planned_end_on)",
            "\n            CREATE TABLE decom_tasks (\n                id INTEGER PRIMARY KEY,\n                code TEXT NOT NULL UNIQUE,\n                program_id INTEGER NOT NULL REFERENCES decom_programs(id),\n                kind TEXT NOT NULL CHECK (kind IN\n                    ('disconnect','dismantle','foundation_removal',\n                     'cable_removal','road_removal','soil_remediation',\n                     'regrading','revegetation','fencing','other')),\n                title TEXT NOT NULL,\n                contractor TEXT NOT NULL DEFAULT '',\n                status TEXT NOT NULL CHECK (status IN\n                    ('planned','in_progress','blocked','completed',\n                     'cancelled')),\n                planned_start_on TEXT NOT NULL,\n                due_on TEXT NOT NULL,\n                area_m2 INTEGER NOT NULL CHECK (area_m2 > 0),\n                estimated_cents INTEGER NOT NULL\n                    CHECK (estimated_cents >= 0),\n                actual_cents INTEGER CHECK (actual_cents >= 0),\n                completed_by TEXT,\n                completed_on TEXT,\n                created_by TEXT NOT NULL,\n                note TEXT NOT NULL DEFAULT '',\n                created_at TEXT NOT NULL,\n                updated_at TEXT NOT NULL,\n                CHECK (due_on >= planned_start_on),\n                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),\n                CHECK ((status = 'completed')\n                       = (completed_by IS NOT NULL)),\n                CHECK ((status = 'completed')\n                       = (actual_cents IS NOT NULL)),\n                CHECK (completed_on IS NULL\n                       OR completed_on >= planned_start_on)\n            )\n            ",
            "CREATE INDEX decom_tasks_idx ON decom_tasks(program_id, status, due_on)",
            "\n            CREATE TABLE decom_waste_manifests (\n                id INTEGER PRIMARY KEY,\n                code TEXT NOT NULL UNIQUE,\n                program_id INTEGER NOT NULL REFERENCES decom_programs(id),\n                material TEXT NOT NULL CHECK (material IN\n                    ('pv_module','steel','copper','aluminium','concrete',\n                     'battery','oil','hazardous','timber','mixed','other')),\n                destination TEXT NOT NULL,\n                carrier TEXT NOT NULL,\n                mass_grams INTEGER NOT NULL CHECK (mass_grams > 0),\n                recycled_grams INTEGER NOT NULL DEFAULT 0\n                    CHECK (recycled_grams >= 0\n                           AND recycled_grams <= mass_grams),\n                status TEXT NOT NULL CHECK (status IN\n                    ('planned','shipped','received','closed','rejected',\n                     'cancelled')),\n                shipped_on TEXT,\n                received_on TEXT,\n                created_by TEXT NOT NULL,\n                note TEXT NOT NULL DEFAULT '',\n                created_at TEXT NOT NULL,\n                updated_at TEXT NOT NULL,\n                CHECK (received_on IS NULL OR shipped_on IS NOT NULL),\n                CHECK (received_on IS NULL OR received_on >= shipped_on),\n                CHECK (status NOT IN ('shipped','received','closed',\n                                      'rejected')\n                       OR shipped_on IS NOT NULL),\n                CHECK (status NOT IN ('received','closed')\n                       OR received_on IS NOT NULL)\n            )\n            ",
            "CREATE INDEX decom_waste_idx ON decom_waste_manifests(program_id, status, material)",
            "\n            CREATE TABLE decom_bonds (\n                id INTEGER PRIMARY KEY,\n                code TEXT NOT NULL UNIQUE,\n                program_id INTEGER NOT NULL REFERENCES decom_programs(id),\n                kind TEXT NOT NULL CHECK (kind IN\n                    ('surety_bond','letter_of_credit','escrow',\n                     'parent_guarantee','insurance')),\n                issuer TEXT NOT NULL,\n                amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),\n                issued_on TEXT NOT NULL,\n                expires_on TEXT NOT NULL,\n                status TEXT NOT NULL CHECK (status IN\n                    ('draft','active','released','expired','called',\n                     'cancelled')),\n                created_by TEXT NOT NULL,\n                note TEXT NOT NULL DEFAULT '',\n                created_at TEXT NOT NULL,\n                updated_at TEXT NOT NULL,\n                CHECK (expires_on > issued_on)\n            )\n            ",
            "CREATE INDEX decom_bonds_idx ON decom_bonds(program_id, status, expires_on)",
        ),
    ),
)
