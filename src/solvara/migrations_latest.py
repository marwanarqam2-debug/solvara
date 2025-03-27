"""Latest schema migrations (versions 51+), split from migrations_recent.

Append-only; schema.py concatenates early, mid, late, later, final,
recent and latest tuples in version order and contiguity is checked
on apply. New migrations are appended here, never edited in place.
"""

from __future__ import annotations

from solvara.migrations_latest_59_61 import LATEST_59_61_MIGRATIONS

from solvara.migrations_latest_56_58 import LATEST_56_58_MIGRATIONS

from solvara.migrations_latest_53_55 import LATEST_53_55_MIGRATIONS

from solvara.migrations_latest_51_52 import LATEST_51_52_MIGRATIONS

LATEST_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    LATEST_59_61_MIGRATIONS
    + (
    LATEST_56_58_MIGRATIONS
    + (
    LATEST_53_55_MIGRATIONS
    + (
    LATEST_51_52_MIGRATIONS
    + (
    (
        62,
        (
            """
            CREATE TABLE ix_requests (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                applicant TEXT NOT NULL,
                technology TEXT NOT NULL CHECK (technology IN
                    ('solar','wind','storage','hybrid','hydro',
                     'geothermal','other')),
                capacity_w INTEGER NOT NULL CHECK (capacity_w > 0),
                export_w INTEGER NOT NULL CHECK (export_w > 0),
                voltage_tenths_kv INTEGER NOT NULL
                    CHECK (voltage_tenths_kv > 0),
                poi_name TEXT NOT NULL,
                cluster TEXT NOT NULL,
                submitted_on TEXT NOT NULL,
                target_cod_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','submitted','in_study','agreement',
                     'connected','withdrawn','rejected')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (export_w <= capacity_w),
                CHECK (target_cod_on > submitted_on)
            )
            """,
            "CREATE INDEX ix_requests_queue_idx"
            " ON ix_requests(cluster, status, submitted_on, code)",
            "CREATE INDEX ix_requests_site_idx ON ix_requests(site_id, status)",
            """
            CREATE TABLE ix_studies (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                request_id INTEGER NOT NULL REFERENCES ix_requests(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('feasibility','system_impact','facilities')),
                started_on TEXT NOT NULL,
                due_on TEXT NOT NULL,
                cost_cents INTEGER NOT NULL CHECK (cost_cents >= 0),
                estimated_upgrade_cents INTEGER
                    CHECK (estimated_upgrade_cents >= 0),
                max_export_w INTEGER CHECK (max_export_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','waived',
                     'cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (due_on >= started_on),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed') = (completed_by IS NOT NULL)),
                CHECK (completed_on IS NULL OR completed_on >= started_on)
            )
            """,
            "CREATE INDEX ix_studies_idx ON ix_studies(request_id, kind, status)",
            """
            CREATE TABLE ix_deposits (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                request_id INTEGER NOT NULL REFERENCES ix_requests(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('application','study','security')),
                amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                due_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('due','paid','refunded','forfeited','waived')),
                created_by TEXT NOT NULL,
                settled_by TEXT,
                settled_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((settled_by IS NULL) = (settled_on IS NULL)),
                CHECK ((status = 'due') = (settled_by IS NULL))
            )
            """,
            "CREATE INDEX ix_deposits_idx ON ix_deposits(request_id, kind, status)",
            """
            CREATE TABLE ix_upgrades (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                request_id INTEGER NOT NULL REFERENCES ix_requests(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('network','distribution','protection','metering',
                     'communications')),
                name TEXT NOT NULL,
                estimated_cents INTEGER NOT NULL
                    CHECK (estimated_cents >= 0),
                actual_cents INTEGER CHECK (actual_cents >= 0),
                share_bp INTEGER NOT NULL
                    CHECK (share_bp BETWEEN 0 AND 10000),
                responsible TEXT NOT NULL CHECK (responsible IN
                    ('applicant','utility','shared')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
                CHECK (status != 'completed' OR actual_cents IS NOT NULL),
                CHECK ((responsible = 'applicant') = (share_bp = 10000)),
                CHECK ((responsible = 'utility') = (share_bp = 0))
            )
            """,
            "CREATE INDEX ix_upgrades_idx ON ix_upgrades(request_id, status)",
            """
            CREATE TABLE ix_agreements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                request_id INTEGER NOT NULL REFERENCES ix_requests(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('interconnection','facilities_service',
                     'engineering_procurement')),
                signed_on TEXT NOT NULL,
                effective_on TEXT NOT NULL,
                expires_on TEXT NOT NULL,
                export_limit_w INTEGER NOT NULL
                    CHECK (export_limit_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','executed','suspended','expired',
                     'terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (effective_on >= signed_on),
                CHECK (expires_on > effective_on)
            )
            """,
            "CREATE INDEX ix_agreements_idx" " ON ix_agreements(request_id, status)",
            """
            CREATE TABLE ix_milestones (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                request_id INTEGER NOT NULL REFERENCES ix_requests(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('site_control','permits','equipment','construction',
                     'commissioning','commercial_operation')),
                due_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('pending','completed','missed','waived')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed') = (completed_by IS NOT NULL))
            )
            """,
            "CREATE INDEX ix_milestones_idx" " ON ix_milestones(request_id, kind, status)",
            """
            CREATE TABLE ix_withdrawals (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                request_id INTEGER NOT NULL REFERENCES ix_requests(id),
                requested_on TEXT NOT NULL,
                reason TEXT NOT NULL,
                refund_cents INTEGER NOT NULL CHECK (refund_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('requested','approved','rejected','processed')),
                created_by TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK ((status = 'requested') = (decided_by IS NULL)),
                CHECK (decided_on IS NULL OR decided_on >= requested_on)
            )
            """,
            "CREATE INDEX ix_withdrawals_idx" " ON ix_withdrawals(request_id, status)",
        ),
    ),
    (
        63,
        (
            """
            CREATE TABLE cpp_buyers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                sector TEXT NOT NULL CHECK (sector IN
                    ('technology','manufacturing','retail','finance',
                     'healthcare','public','other')),
                region TEXT NOT NULL,
                annual_load_wh INTEGER NOT NULL
                    CHECK (annual_load_wh > 0),
                target_cfe_bp INTEGER NOT NULL
                    CHECK (target_cfe_bp BETWEEN 1 AND 10000),
                target_year INTEGER NOT NULL
                    CHECK (target_year BETWEEN 2024 AND 2100),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX cpp_buyers_idx ON cpp_buyers(status, region)",
            """
            CREATE TABLE cpp_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                buyer_id INTEGER NOT NULL REFERENCES cpp_buyers(id),
                seller TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('physical','virtual')),
                technology TEXT NOT NULL CHECK (technology IN
                    ('solar','wind','hydro','geothermal','storage_hybrid')),
                region TEXT NOT NULL,
                signed_on TEXT NOT NULL,
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                capacity_w INTEGER NOT NULL CHECK (capacity_w > 0),
                annual_volume_wh INTEGER NOT NULL
                    CHECK (annual_volume_wh > 0),
                price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kwh > 0),
                escalation_bp INTEGER NOT NULL
                    CHECK (escalation_bp BETWEEN 0 AND 2000),
                rec_included INTEGER NOT NULL CHECK (rec_included IN (0,1)),
                additionality_required INTEGER NOT NULL
                    CHECK (additionality_required IN (0,1)),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (signed_on <= starts_on),
                CHECK (ends_on > starts_on),
                CHECK (annual_volume_wh <= capacity_w * 8760)
            )
            """,
            "CREATE INDEX cpp_contracts_idx" " ON cpp_contracts(buyer_id, status, starts_on)",
            """
            CREATE TABLE cpp_hours (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL REFERENCES cpp_contracts(id),
                hour_start TEXT NOT NULL,
                load_wh INTEGER NOT NULL CHECK (load_wh > 0),
                generation_wh INTEGER NOT NULL CHECK (generation_wh >= 0),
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
                UNIQUE (contract_id, hour_start)
            )
            """,
            "CREATE INDEX cpp_hours_idx" " ON cpp_hours(contract_id, status, hour_start)",
            """
            CREATE TABLE cpp_evidence (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL REFERENCES cpp_contracts(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('new_build','repowering','tenor','financial_close',
                     'merchant_tail')),
                project_cod_on TEXT NOT NULL,
                reference TEXT NOT NULL,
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
                CHECK (verified_on IS NULL OR verified_on >= project_cod_on)
            )
            """,
            "CREATE INDEX cpp_evidence_idx" " ON cpp_evidence(contract_id, status, kind)",
            """
            CREATE TABLE cpp_recs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL REFERENCES cpp_contracts(id),
                registry TEXT NOT NULL CHECK (registry IN
                    ('wreg','nrets','irec','go','mrets','other')),
                serial_start INTEGER NOT NULL CHECK (serial_start > 0),
                serial_end INTEGER NOT NULL CHECK (serial_end >= serial_start),
                vintage_year INTEGER NOT NULL
                    CHECK (vintage_year BETWEEN 2000 AND 2100),
                issued_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('issued','held','retired','cancelled','expired')),
                created_by TEXT NOT NULL,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired') = (retired_by IS NOT NULL)),
                CHECK (retired_on IS NULL OR retired_on >= issued_on)
            )
            """,
            "CREATE INDEX cpp_recs_idx" " ON cpp_recs(registry, status, serial_start)",
            """
            CREATE TABLE cpp_settlements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL REFERENCES cpp_contracts(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                market_price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (market_price_micro_cents_per_kwh >= 0),
                generation_wh INTEGER NOT NULL CHECK (generation_wh > 0),
                load_wh INTEGER NOT NULL CHECK (load_wh > 0),
                matched_wh INTEGER NOT NULL
                    CHECK (matched_wh >= 0 AND matched_wh <= load_wh
                           AND matched_wh <= generation_wh),
                amount_cents INTEGER NOT NULL,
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
                CHECK (due_on >= period_end),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status IN ('confirmed','settled'))
                    = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_start)
            )
            """,
            "CREATE INDEX cpp_settlements_idx"
            " ON cpp_settlements(contract_id, status, period_start)",
        ),
    ),
    (
        64,
        (
            """
            CREATE TABLE hyb_plants (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                poi_name TEXT NOT NULL,
                interconnection_limit_w INTEGER NOT NULL
                    CHECK (interconnection_limit_w > 0),
                allocation_method TEXT NOT NULL CHECK (allocation_method IN
                    ('pro_rata','priority_solar','priority_wind','equal')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX hyb_plants_idx ON hyb_plants(site_id, status)",
            """
            CREATE TABLE hyb_components (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES hyb_plants(id),
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                technology TEXT NOT NULL
                    CHECK (technology IN ('solar','wind')),
                nameplate_w INTEGER NOT NULL CHECK (nameplate_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX hyb_components_idx" " ON hyb_components(plant_id, technology, status)",
            """
            CREATE TABLE hyb_forecasts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES hyb_plants(id),
                period_start TEXT NOT NULL,
                horizon_hours INTEGER NOT NULL
                    CHECK (horizon_hours BETWEEN 1 AND 168),
                solar_forecast_wh INTEGER NOT NULL
                    CHECK (solar_forecast_wh >= 0),
                wind_forecast_wh INTEGER NOT NULL
                    CHECK (wind_forecast_wh >= 0),
                confidence_bp INTEGER NOT NULL
                    CHECK (confidence_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX hyb_forecasts_idx" " ON hyb_forecasts(plant_id, status, period_start)",
            """
            CREATE TABLE hyb_curtailments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES hyb_plants(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                instructed_limit_w INTEGER NOT NULL
                    CHECK (instructed_limit_w >= 0),
                reason TEXT NOT NULL CHECK (reason IN
                    ('grid_constraint','negative_price','maintenance',
                     'emergency')),
                solar_available_wh INTEGER NOT NULL
                    CHECK (solar_available_wh >= 0),
                wind_available_wh INTEGER NOT NULL
                    CHECK (wind_available_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX hyb_curtailments_idx" " ON hyb_curtailments(plant_id, status, starts_at)",
            """
            CREATE TABLE hyb_intervals (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES hyb_plants(id),
                interval_start TEXT NOT NULL,
                solar_output_wh INTEGER NOT NULL
                    CHECK (solar_output_wh >= 0),
                wind_output_wh INTEGER NOT NULL
                    CHECK (wind_output_wh >= 0),
                exported_wh INTEGER NOT NULL CHECK (exported_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (exported_wh <= solar_output_wh + wind_output_wh),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX hyb_intervals_idx" " ON hyb_intervals(plant_id, status, interval_start)",
        ),
    ),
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
    )
    )
    )
    )
)
