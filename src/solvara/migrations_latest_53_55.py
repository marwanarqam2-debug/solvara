"""Schema migrations (versions 53-55), split from ``migrations_latest``.

Append-only and verbatim: ``migrations_latest`` concatenates the split
modules in version order; shipped migrations are never
edited in place.
"""

from __future__ import annotations

LATEST_53_55_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        53,
        (
            """
            CREATE TABLE smr_modules (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                technology TEXT NOT NULL CHECK (technology IN
                    ('pwr','bwr','msr','htgr','sfr','lfr')),
                thermal_power_w INTEGER NOT NULL CHECK (thermal_power_w > 0),
                electric_power_w INTEGER NOT NULL CHECK (electric_power_w > 0),
                design_life_years INTEGER NOT NULL
                    CHECK (design_life_years BETWEEN 1 AND 100),
                refuel_interval_days INTEGER NOT NULL
                    CHECK (refuel_interval_days > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','commissioning','operating','shutdown',
                     'retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (electric_power_w <= thermal_power_w)
            )
            """,
            "CREATE INDEX smr_modules_idx ON smr_modules(site_id, status)",
            """
            CREATE TABLE smr_licences (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('operating','fuel_handling','waste_storage',
                     'decommissioning')),
                regulator TEXT NOT NULL,
                issued_on TEXT NOT NULL,
                expires_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','revoked')),
                approved_by TEXT,
                approved_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (expires_on > issued_on),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (approved_on IS NULL OR
                    (approved_on >= issued_on AND approved_on <= expires_on))
            )
            """,
            "CREATE INDEX smr_licences_idx" " ON smr_licences(module_id, kind, status, expires_on)",
            """
            CREATE TABLE smr_cores (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                cycle_number INTEGER NOT NULL CHECK (cycle_number > 0),
                target_burnup_mwd_per_tonne INTEGER NOT NULL
                    CHECK (target_burnup_mwd_per_tonne > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','loaded','operating','discharged')),
                loaded_on TEXT,
                discharged_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'planned') = (loaded_on IS NULL)),
                CHECK ((status = 'discharged') = (discharged_on IS NOT NULL)),
                CHECK (discharged_on IS NULL OR discharged_on >= loaded_on)
            )
            """,
            "CREATE INDEX smr_cores_idx ON smr_cores(module_id, status)",
            "CREATE UNIQUE INDEX smr_cores_cycle_idx" " ON smr_cores(module_id, cycle_number)",
            """
            CREATE TABLE smr_waste_casks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('dry_storage','transport')),
                capacity_assemblies INTEGER NOT NULL
                    CHECK (capacity_assemblies > 0),
                heat_limit_w INTEGER NOT NULL CHECK (heat_limit_w > 0),
                destination TEXT NOT NULL DEFAULT '',
                sealed_by TEXT,
                sealed_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','loading','sealed','stored','shipped',
                     'disposed')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((sealed_by IS NULL) = (sealed_on IS NULL))
            )
            """,
            "CREATE INDEX smr_waste_casks_idx" " ON smr_waste_casks(module_id, status)",
            """
            CREATE TABLE smr_fuel_assemblies (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                core_id INTEGER REFERENCES smr_cores(id),
                cask_id INTEGER REFERENCES smr_waste_casks(id),
                enrichment_bp INTEGER NOT NULL
                    CHECK (enrichment_bp BETWEEN 1 AND 2000),
                heavy_metal_grams INTEGER NOT NULL
                    CHECK (heavy_metal_grams > 0),
                decay_heat_w INTEGER NOT NULL CHECK (decay_heat_w >= 0),
                burnup_mwd_per_tonne INTEGER NOT NULL
                    CHECK (burnup_mwd_per_tonne >= 0),
                position TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK (status IN
                    ('fresh','in_core','spent','in_cask','disposed')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status != 'in_core' OR core_id IS NOT NULL),
                CHECK (status != 'in_cask' OR cask_id IS NOT NULL)
            )
            """,
            "CREATE INDEX smr_fuel_assemblies_idx" " ON smr_fuel_assemblies(module_id, status)",
            "CREATE UNIQUE INDEX smr_fuel_position_idx"
            " ON smr_fuel_assemblies(core_id, position)"
            " WHERE status = 'in_core' AND position != ''",
            """
            CREATE TABLE smr_outages (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('refuelling','maintenance','forced','regulatory')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                actual_ends_on TEXT,
                approved_by TEXT,
                approved_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','approved','in_progress','completed',
                     'cancelled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (actual_ends_on IS NULL OR actual_ends_on >= starts_on)
            )
            """,
            "CREATE INDEX smr_outages_idx" " ON smr_outages(module_id, status, starts_on)",
            """
            CREATE TABLE smr_safety_tests (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                system TEXT NOT NULL CHECK (system IN
                    ('reactor_trip','containment','emergency_cooling',
                     'diesel_generator','ventilation','fire_protection')),
                criterion TEXT NOT NULL,
                interval_days INTEGER NOT NULL
                    CHECK (interval_days BETWEEN 1 AND 3660),
                due_on TEXT NOT NULL,
                performed_by TEXT,
                performed_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','passed','failed','cancelled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((performed_by IS NULL) = (performed_on IS NULL)),
                CHECK ((status IN ('passed','failed'))
                    = (performed_by IS NOT NULL))
            )
            """,
            "CREATE INDEX smr_safety_tests_idx" " ON smr_safety_tests(module_id, status, due_on)",
            """
            CREATE TABLE smr_radiation_monitors (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('area','stack','liquid_effluent','groundwater')),
                limit_micro_sv_per_hour INTEGER NOT NULL
                    CHECK (limit_micro_sv_per_hour > 0),
                sampling_interval_days INTEGER NOT NULL
                    CHECK (sampling_interval_days BETWEEN 1 AND 366),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX smr_radiation_monitors_idx"
            " ON smr_radiation_monitors(module_id, status)",
            """
            CREATE TABLE smr_radiation_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                monitor_id INTEGER NOT NULL
                    REFERENCES smr_radiation_monitors(id),
                read_on TEXT NOT NULL,
                dose_rate_micro_sv_per_hour INTEGER NOT NULL
                    CHECK (dose_rate_micro_sv_per_hour >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= read_on)
            )
            """,
            "CREATE INDEX smr_radiation_readings_idx"
            " ON smr_radiation_readings(monitor_id, status, read_on)",
            "CREATE UNIQUE INDEX smr_radiation_readings_day_idx"
            " ON smr_radiation_readings(monitor_id, read_on)"
            " WHERE status != 'void'",
            """
            CREATE TABLE smr_operator_shifts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                operator TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN
                    ('senior_operator','reactor_operator',
                     'shift_technical_advisor')),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                licence_expires_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','completed','cancelled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at)
            )
            """,
            "CREATE INDEX smr_operator_shifts_idx"
            " ON smr_operator_shifts(module_id, status, starts_at)",
            """
            CREATE TABLE smr_generation_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                period_on TEXT NOT NULL,
                generated_wh INTEGER NOT NULL CHECK (generated_wh >= 0),
                exported_wh INTEGER NOT NULL CHECK (exported_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                confirmed_by TEXT,
                confirmed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (exported_wh <= generated_wh),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_on)
            )
            """,
            "CREATE INDEX smr_generation_records_idx"
            " ON smr_generation_records(module_id, status, period_on)",
            "CREATE UNIQUE INDEX smr_generation_records_day_idx"
            " ON smr_generation_records(module_id, period_on)",
        ),
    ),
    (
        54,
        (
            """
            CREATE TABLE h2n_pipelines (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                design_pressure_milli_bar INTEGER NOT NULL
                    CHECK (design_pressure_milli_bar > 0),
                max_flow_grams_per_day INTEGER NOT NULL
                    CHECK (max_flow_grams_per_day > 0),
                length_milli_km INTEGER NOT NULL CHECK (length_milli_km > 0),
                linepack_capacity_grams INTEGER NOT NULL
                    CHECK (linepack_capacity_grams > 0),
                linepack_min_grams INTEGER NOT NULL
                    CHECK (linepack_min_grams >= 0),
                linepack_max_grams INTEGER NOT NULL
                    CHECK (linepack_max_grams > 0),
                min_purity_bp INTEGER NOT NULL
                    CHECK (min_purity_bp BETWEEN 9000 AND 10000),
                max_oxygen_ppm INTEGER NOT NULL CHECK (max_oxygen_ppm >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (linepack_min_grams <= linepack_max_grams),
                CHECK (linepack_max_grams <= linepack_capacity_grams)
            )
            """,
            "CREATE INDEX h2n_pipelines_idx ON h2n_pipelines(site_id, status)",
            """
            CREATE TABLE h2n_segments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pipeline_id INTEGER NOT NULL REFERENCES h2n_pipelines(id),
                name TEXT NOT NULL,
                from_node TEXT NOT NULL,
                to_node TEXT NOT NULL,
                length_milli_km INTEGER NOT NULL CHECK (length_milli_km > 0),
                diameter_milli_mm INTEGER NOT NULL
                    CHECK (diameter_milli_mm > 0),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar > 0),
                max_flow_grams_per_day INTEGER NOT NULL
                    CHECK (max_flow_grams_per_day > 0),
                material TEXT NOT NULL CHECK (material IN
                    ('carbon_steel','stainless_steel','composite','lined')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (from_node != to_node)
            )
            """,
            "CREATE INDEX h2n_segments_idx ON h2n_segments(pipeline_id, status)",
            """
            CREATE TABLE h2n_compressors (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pipeline_id INTEGER NOT NULL REFERENCES h2n_pipelines(id),
                segment_id INTEGER REFERENCES h2n_segments(id),
                name TEXT NOT NULL,
                rated_power_w INTEGER NOT NULL CHECK (rated_power_w > 0),
                max_discharge_milli_bar INTEGER NOT NULL
                    CHECK (max_discharge_milli_bar > 0),
                max_flow_grams_per_day INTEGER NOT NULL
                    CHECK (max_flow_grams_per_day > 0),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 1000 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX h2n_compressors_idx" " ON h2n_compressors(pipeline_id, status)",
            "CREATE INDEX h2n_compressors_segment_idx" " ON h2n_compressors(segment_id, status)",
            """
            CREATE TABLE h2n_caverns (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                pipeline_id INTEGER REFERENCES h2n_pipelines(id),
                name TEXT NOT NULL,
                working_capacity_grams INTEGER NOT NULL
                    CHECK (working_capacity_grams > 0),
                cushion_grams INTEGER NOT NULL CHECK (cushion_grams >= 0),
                max_injection_grams_per_day INTEGER NOT NULL
                    CHECK (max_injection_grams_per_day > 0),
                max_withdrawal_grams_per_day INTEGER NOT NULL
                    CHECK (max_withdrawal_grams_per_day > 0),
                min_pressure_milli_bar INTEGER NOT NULL
                    CHECK (min_pressure_milli_bar > 0),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar > 0),
                depth_milli_m INTEGER NOT NULL CHECK (depth_milli_m > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (min_pressure_milli_bar < max_pressure_milli_bar)
            )
            """,
            "CREATE INDEX h2n_caverns_idx ON h2n_caverns(site_id, status)",
            "CREATE INDEX h2n_caverns_pipeline_idx" " ON h2n_caverns(pipeline_id, status)",
            """
            CREATE TABLE h2n_cavern_moves (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                cavern_id INTEGER NOT NULL REFERENCES h2n_caverns(id),
                kind TEXT NOT NULL CHECK (kind IN ('injection','withdrawal')),
                quantity_grams INTEGER NOT NULL CHECK (quantity_grams > 0),
                occurred_on TEXT NOT NULL,
                pressure_milli_bar INTEGER NOT NULL
                    CHECK (pressure_milli_bar > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= occurred_on)
            )
            """,
            "CREATE INDEX h2n_cavern_moves_idx"
            " ON h2n_cavern_moves(cavern_id, status, occurred_on)",
            """
            CREATE TABLE h2n_linepack (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pipeline_id INTEGER NOT NULL REFERENCES h2n_pipelines(id),
                recorded_on TEXT NOT NULL,
                quantity_grams INTEGER NOT NULL CHECK (quantity_grams >= 0),
                avg_pressure_milli_bar INTEGER NOT NULL
                    CHECK (avg_pressure_milli_bar > 0),
                temperature_tenths_c INTEGER NOT NULL,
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
                CHECK (verified_on IS NULL OR verified_on >= recorded_on)
            )
            """,
            "CREATE INDEX h2n_linepack_idx" " ON h2n_linepack(pipeline_id, status, recorded_on)",
            "CREATE UNIQUE INDEX h2n_linepack_day_idx"
            " ON h2n_linepack(pipeline_id, recorded_on) WHERE status != 'void'",
            """
            CREATE TABLE h2n_purity (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pipeline_id INTEGER NOT NULL REFERENCES h2n_pipelines(id),
                segment_id INTEGER REFERENCES h2n_segments(id),
                sampled_on TEXT NOT NULL,
                purity_bp INTEGER NOT NULL
                    CHECK (purity_bp BETWEEN 0 AND 10000),
                oxygen_ppm INTEGER NOT NULL CHECK (oxygen_ppm >= 0),
                water_ppm INTEGER NOT NULL CHECK (water_ppm >= 0),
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
                CHECK (verified_on IS NULL OR verified_on >= sampled_on)
            )
            """,
            "CREATE INDEX h2n_purity_idx" " ON h2n_purity(pipeline_id, status, sampled_on)",
            """
            CREATE TABLE h2n_bookings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pipeline_id INTEGER NOT NULL REFERENCES h2n_pipelines(id),
                shipper TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('firm','interruptible')),
                capacity_grams_per_day INTEGER NOT NULL
                    CHECK (capacity_grams_per_day > 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                tariff_cents_per_tonne INTEGER NOT NULL
                    CHECK (tariff_cents_per_tonne >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX h2n_bookings_idx" " ON h2n_bookings(pipeline_id, status, starts_on)",
            """
            CREATE TABLE h2n_nominations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                booking_id INTEGER NOT NULL REFERENCES h2n_bookings(id),
                gas_day TEXT NOT NULL,
                quantity_grams INTEGER NOT NULL CHECK (quantity_grams > 0),
                entry_point TEXT NOT NULL,
                exit_point TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','submitted','confirmed','rejected','cancelled')),
                created_by TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (entry_point != exit_point),
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (status NOT IN ('confirmed','rejected')
                    OR decided_by IS NOT NULL)
            )
            """,
            "CREATE INDEX h2n_nominations_idx" " ON h2n_nominations(booking_id, status, gas_day)",
            """
            CREATE TABLE h2n_leaks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                segment_id INTEGER REFERENCES h2n_segments(id),
                cavern_id INTEGER REFERENCES h2n_caverns(id),
                source TEXT NOT NULL CHECK (source IN
                    ('joint','valve','corrosion','third_party','wellhead',
                     'unknown')),
                detected_on TEXT NOT NULL,
                estimated_grams INTEGER NOT NULL CHECK (estimated_grams > 0),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                status TEXT NOT NULL CHECK (status IN
                    ('reported','investigating','contained','remediated',
                     'closed')),
                contained_on TEXT,
                closed_by TEXT,
                closed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((segment_id IS NULL) != (cavern_id IS NULL)),
                CHECK (contained_on IS NULL OR contained_on >= detected_on),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK (closed_on IS NULL OR closed_on >= detected_on)
            )
            """,
            "CREATE INDEX h2n_leaks_segment_idx" " ON h2n_leaks(segment_id, status, detected_on)",
            "CREATE INDEX h2n_leaks_cavern_idx" " ON h2n_leaks(cavern_id, status, detected_on)",
        ),
    ),
    (
        55,
        (
            """
            CREATE TABLE vpp_portfolios (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                market_zone TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('residential','commercial','industrial','mixed')),
                target_capacity_w INTEGER NOT NULL
                    CHECK (target_capacity_w > 0),
                max_capacity_w INTEGER NOT NULL
                    CHECK (max_capacity_w >= target_capacity_w),
                response_time_seconds INTEGER NOT NULL
                    CHECK (response_time_seconds BETWEEN 1 AND 3600),
                availability_target_bp INTEGER NOT NULL
                    CHECK (availability_target_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX vpp_portfolios_site_idx" " ON vpp_portfolios(site_id, status)",
            """
            CREATE TABLE vpp_enrollments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                portfolio_id INTEGER NOT NULL
                    REFERENCES vpp_portfolios(id),
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                contracted_power_w INTEGER NOT NULL
                    CHECK (contracted_power_w > 0),
                contracted_energy_wh INTEGER NOT NULL DEFAULT 0
                    CHECK (contracted_energy_wh >= 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('pending','active','suspended','withdrawn','expired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX vpp_enrollments_portfolio_idx"
            " ON vpp_enrollments(portfolio_id, status, starts_on)",
            "CREATE INDEX vpp_enrollments_asset_idx"
            " ON vpp_enrollments(asset_id, status, starts_on)",
            """
            CREATE TABLE vpp_dispatch_signals (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                portfolio_id INTEGER NOT NULL
                    REFERENCES vpp_portfolios(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('discharge','charge','curtail','load_increase',
                     'load_decrease','frequency_response')),
                dispatch_on TEXT NOT NULL,
                start_minute INTEGER NOT NULL
                    CHECK (start_minute BETWEEN 0 AND 1439),
                duration_minutes INTEGER NOT NULL
                    CHECK (duration_minutes BETWEEN 1 AND 1440),
                requested_power_w INTEGER NOT NULL
                    CHECK (requested_power_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('issued','acknowledged','completed','failed',
                     'cancelled')),
                delivered_power_w INTEGER
                    CHECK (delivered_power_w IS NULL
                        OR delivered_power_w >= 0),
                delivered_energy_wh INTEGER
                    CHECK (delivered_energy_wh IS NULL
                        OR delivered_energy_wh >= 0),
                completed_by TEXT,
                completed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (start_minute + duration_minutes <= 1440),
                CHECK ((delivered_power_w IS NULL)
                    = (delivered_energy_wh IS NULL)),
                CHECK ((status = 'completed')
                    = (delivered_power_w IS NOT NULL)),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed') = (completed_by IS NOT NULL)),
                CHECK (completed_on IS NULL
                    OR completed_on >= dispatch_on)
            )
            """,
            "CREATE INDEX vpp_dispatch_portfolio_idx"
            " ON vpp_dispatch_signals(portfolio_id, status, dispatch_on)",
            """
            CREATE TABLE vpp_market_bids (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                portfolio_id INTEGER NOT NULL
                    REFERENCES vpp_portfolios(id),
                market TEXT NOT NULL CHECK (market IN
                    ('day_ahead','intraday','balancing','capacity',
                     'ancillary')),
                delivery_on TEXT NOT NULL,
                start_minute INTEGER NOT NULL
                    CHECK (start_minute BETWEEN 0 AND 1439),
                duration_minutes INTEGER NOT NULL
                    CHECK (duration_minutes BETWEEN 1 AND 1440),
                offered_power_w INTEGER NOT NULL
                    CHECK (offered_power_w > 0),
                price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kwh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','submitted','accepted','rejected',
                     'cancelled')),
                accepted_power_w INTEGER
                    CHECK (accepted_power_w IS NULL
                        OR (accepted_power_w > 0
                            AND accepted_power_w <= offered_power_w)),
                decided_by TEXT,
                decided_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (start_minute + duration_minutes <= 1440),
                CHECK ((status = 'accepted')
                    = (accepted_power_w IS NOT NULL)),
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (status NOT IN ('accepted','rejected')
                    OR decided_by IS NOT NULL),
                CHECK (decided_on IS NULL OR decided_on <= delivery_on)
            )
            """,
            "CREATE INDEX vpp_bids_portfolio_idx"
            " ON vpp_market_bids(portfolio_id, status, delivery_on)",
            """
            CREATE TABLE vpp_baselines (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                portfolio_id INTEGER NOT NULL
                    REFERENCES vpp_portfolios(id),
                baseline_on TEXT NOT NULL,
                method TEXT NOT NULL CHECK (method IN
                    ('average_10_day','weather_adjusted',
                     'meter_before_after','control_group')),
                baseline_power_w INTEGER NOT NULL
                    CHECK (baseline_power_w >= 0),
                sample_count INTEGER NOT NULL
                    CHECK (sample_count >= 1),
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
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL
                    OR verified_on >= baseline_on)
            )
            """,
            "CREATE INDEX vpp_baselines_portfolio_idx"
            " ON vpp_baselines(portfolio_id, status, baseline_on)",
            "CREATE UNIQUE INDEX vpp_baselines_day_idx"
            " ON vpp_baselines(portfolio_id, baseline_on)"
            " WHERE status != 'void'",
            """
            CREATE TABLE vpp_settlements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                portfolio_id INTEGER NOT NULL
                    REFERENCES vpp_portfolios(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                delivered_energy_wh INTEGER NOT NULL
                    CHECK (delivered_energy_wh >= 0),
                energy_price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (energy_price_micro_cents_per_kwh >= 0),
                capacity_payment_cents INTEGER NOT NULL
                    CHECK (capacity_payment_cents >= 0),
                penalty_cents INTEGER NOT NULL DEFAULT 0
                    CHECK (penalty_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','settled','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                settled_by TEXT,
                settled_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (status NOT IN ('confirmed','settled')
                    OR confirmed_by IS NOT NULL),
                CHECK ((settled_by IS NULL) = (settled_on IS NULL)),
                CHECK ((status = 'settled') = (settled_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL
                    OR confirmed_on >= period_end),
                CHECK (settled_on IS NULL
                    OR confirmed_on IS NULL
                    OR settled_on >= confirmed_on)
            )
            """,
            "CREATE INDEX vpp_settlements_portfolio_idx"
            " ON vpp_settlements(portfolio_id, status, period_start)",
            """
            CREATE TABLE vpp_availability (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                enrollment_id INTEGER NOT NULL
                    REFERENCES vpp_enrollments(id),
                declared_on TEXT NOT NULL,
                available_power_w INTEGER NOT NULL
                    CHECK (available_power_w >= 0),
                available_energy_wh INTEGER NOT NULL DEFAULT 0
                    CHECK (available_energy_wh >= 0),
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
                CHECK (verified_on IS NULL
                    OR verified_on >= declared_on)
            )
            """,
            "CREATE INDEX vpp_availability_enrollment_idx"
            " ON vpp_availability(enrollment_id, status, declared_on)",
            "CREATE UNIQUE INDEX vpp_availability_day_idx"
            " ON vpp_availability(enrollment_id, declared_on)"
            " WHERE status != 'void'",
        ),
    ),
)
