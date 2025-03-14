"""Schema migrations (versions 34-36), split from ``migrations_recent``.

Append-only and verbatim: ``migrations_recent`` concatenates the split
modules in version order; shipped migrations are never
edited in place.
"""

from __future__ import annotations

RECENT_34_36_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        34,
        (
            """
            CREATE TABLE noise_receptors (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('dwelling','school','hospital','office','other')),
                name TEXT NOT NULL,
                distance_m INTEGER NOT NULL CHECK (distance_m > 0),
                bearing_tenths INTEGER NOT NULL
                    CHECK (bearing_tenths BETWEEN 0 AND 3599),
                households INTEGER NOT NULL CHECK (households > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('active','unoccupied','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX noise_receptors_site_idx" " ON noise_receptors(site_id, status, kind)",
            "CREATE INDEX noise_receptors_asset_idx" " ON noise_receptors(asset_id, status)",
            """
            CREATE TABLE noise_limits (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                receptor_id INTEGER NOT NULL REFERENCES noise_receptors(id),
                period TEXT NOT NULL CHECK (period IN
                    ('day','evening','night')),
                limit_tenths INTEGER NOT NULL
                    CHECK (limit_tenths BETWEEN 200 AND 900),
                background_tenths INTEGER
                    CHECK (background_tenths BETWEEN 0 AND 900),
                tonal_penalty_tenths INTEGER NOT NULL DEFAULT 0
                    CHECK (tonal_penalty_tenths BETWEEN 0 AND 100),
                effective_from TEXT NOT NULL,
                effective_to TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','superseded','expired')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (effective_to IS NULL OR effective_to > effective_from),
                CHECK ((status = 'draft') = (approved_by IS NULL)),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL))
            )
            """,
            "CREATE INDEX noise_limits_receptor_idx"
            " ON noise_limits(receptor_id, period, status, effective_from)",
            """
            CREATE TABLE noise_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                receptor_id INTEGER NOT NULL REFERENCES noise_receptors(id),
                limit_id INTEGER NOT NULL REFERENCES noise_limits(id),
                measured_at TEXT NOT NULL,
                period TEXT NOT NULL CHECK (period IN
                    ('day','evening','night')),
                measured_tenths INTEGER
                    CHECK (measured_tenths BETWEEN 0 AND 1200),
                modelled_tenths INTEGER
                    CHECK (modelled_tenths BETWEEN 0 AND 1200),
                limit_tenths INTEGER NOT NULL
                    CHECK (limit_tenths BETWEEN 200 AND 900),
                penalty_tenths INTEGER NOT NULL DEFAULT 0
                    CHECK (penalty_tenths BETWEEN 0 AND 100),
                wind_speed_milli INTEGER
                    CHECK (wind_speed_milli >= 0),
                wind_bearing_tenths INTEGER
                    CHECK (wind_bearing_tenths BETWEEN 0 AND 3599),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','validated','invalidated')),
                exceedance_status TEXT NOT NULL CHECK (exceedance_status IN
                    ('compliant','open','acknowledged','mitigated',
                     'closed','waived')),
                created_by TEXT NOT NULL,
                validated_by TEXT,
                validated_on TEXT,
                exceedance_by TEXT,
                exceedance_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (measured_tenths IS NOT NULL
                    OR modelled_tenths IS NOT NULL),
                CHECK ((status = 'recorded') = (validated_by IS NULL)),
                CHECK ((validated_by IS NULL) = (validated_on IS NULL)),
                CHECK (validated_on IS NULL
                    OR validated_on >= substr(measured_at, 1, 10)),
                CHECK ((exceedance_status IN ('compliant','open'))
                    = (exceedance_by IS NULL)),
                CHECK ((exceedance_by IS NULL) = (exceedance_on IS NULL))
            )
            """,
            "CREATE INDEX noise_readings_receptor_idx"
            " ON noise_readings(receptor_id, measured_at, status)",
            "CREATE INDEX noise_readings_exceedance_idx"
            " ON noise_readings(exceedance_status, period, measured_at)",
            """
            CREATE TABLE flicker_calendars (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                receptor_id INTEGER NOT NULL REFERENCES noise_receptors(id),
                year INTEGER NOT NULL CHECK (year BETWEEN 1990 AND 2100),
                annual_budget_minutes INTEGER NOT NULL
                    CHECK (annual_budget_minutes > 0),
                daily_cap_minutes INTEGER NOT NULL
                    CHECK (daily_cap_minutes BETWEEN 1 AND 1440),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','superseded','closed')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (daily_cap_minutes <= annual_budget_minutes),
                CHECK ((status = 'draft') = (approved_by IS NULL)),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL))
            )
            """,
            "CREATE INDEX flicker_calendars_receptor_idx"
            " ON flicker_calendars(receptor_id, year, status)",
            """
            CREATE TABLE flicker_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                calendar_id INTEGER NOT NULL REFERENCES flicker_calendars(id),
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('predicted','confirmed','occurred','cancelled')),
                actual_minutes INTEGER CHECK (actual_minutes >= 0),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((status = 'occurred') = (actual_minutes IS NOT NULL))
            )
            """,
            "CREATE INDEX flicker_events_calendar_idx"
            " ON flicker_events(calendar_id, starts_at, status)",
            "CREATE INDEX flicker_events_asset_idx"
            " ON flicker_events(asset_id, starts_at, status)",
            """
            CREATE TABLE flicker_curtailments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                event_id INTEGER NOT NULL REFERENCES flicker_events(id),
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','approved','executed','cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK (status != 'scheduled' OR approved_by IS NULL),
                CHECK (status NOT IN ('approved','executed')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL))
            )
            """,
            "CREATE INDEX flicker_curtailments_event_idx"
            " ON flicker_curtailments(event_id, status, starts_at)",
            """
            CREATE TABLE noise_complaints (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                receptor_id INTEGER NOT NULL REFERENCES noise_receptors(id),
                received_on TEXT NOT NULL,
                complainant TEXT NOT NULL,
                channel TEXT NOT NULL CHECK (channel IN
                    ('phone','email','letter','portal','in_person')),
                category TEXT NOT NULL CHECK (category IN
                    ('noise','flicker','both','other')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                description TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('received','acknowledged','investigating','resolved',
                     'closed','rejected')),
                ack_due_on TEXT NOT NULL,
                resolve_due_on TEXT NOT NULL,
                acknowledged_by TEXT,
                acknowledged_on TEXT,
                investigated_by TEXT,
                findings TEXT NOT NULL DEFAULT '',
                resolved_by TEXT,
                resolved_on TEXT,
                closed_by TEXT,
                closed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ack_due_on >= received_on),
                CHECK (resolve_due_on >= ack_due_on),
                CHECK ((acknowledged_by IS NULL)
                    = (acknowledged_on IS NULL)),
                CHECK (acknowledged_on IS NULL
                    OR acknowledged_on >= received_on),
                CHECK ((status IN ('resolved','closed'))
                    = (resolved_by IS NOT NULL)),
                CHECK ((resolved_by IS NULL) = (resolved_on IS NULL)),
                CHECK (resolved_on IS NULL OR resolved_on >= received_on),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK (closed_on IS NULL OR closed_on >= resolved_on)
            )
            """,
            "CREATE INDEX noise_complaints_receptor_idx"
            " ON noise_complaints(receptor_id, status, received_on)",
            "CREATE INDEX noise_complaints_sla_idx" " ON noise_complaints(status, resolve_due_on)",
            """
            CREATE TABLE mitigation_actions (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                receptor_id INTEGER NOT NULL REFERENCES noise_receptors(id),
                complaint_id INTEGER REFERENCES noise_complaints(id),
                reading_id INTEGER REFERENCES noise_readings(id),
                action_type TEXT NOT NULL CHECK (action_type IN
                    ('noise_curtailment','night_shutdown','barrier',
                     'insulation','maintenance','vegetation',
                     'flicker_curtailment','other')),
                description TEXT NOT NULL,
                planned_on TEXT NOT NULL,
                due_on TEXT NOT NULL,
                cost_cents INTEGER NOT NULL DEFAULT 0
                    CHECK (cost_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','verified',
                     'cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (due_on >= planned_on),
                CHECK ((status IN ('completed','verified'))
                    = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK (completed_on IS NULL OR completed_on >= planned_on),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK (verified_on IS NULL OR verified_on >= completed_on)
            )
            """,
            "CREATE INDEX mitigation_actions_receptor_idx"
            " ON mitigation_actions(receptor_id, status, due_on)",
            "CREATE INDEX mitigation_actions_complaint_idx"
            " ON mitigation_actions(complaint_id, status)",
            "CREATE INDEX mitigation_actions_reading_idx"
            " ON mitigation_actions(reading_id, status)",
        ),
    ),
    (
        35,
        (
            """
            CREATE TABLE blackstart_units (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER NOT NULL UNIQUE REFERENCES assets(id),
                source_kind TEXT NOT NULL CHECK (source_kind IN
                    ('battery','grid_forming_inverter','diesel_genset',
                     'gas_turbine','hydro_turbine','other')),
                cranking_power_w INTEGER NOT NULL
                    CHECK (cranking_power_w > 0),
                cranking_energy_wh INTEGER NOT NULL
                    CHECK (cranking_energy_wh > 0),
                start_time_seconds INTEGER NOT NULL
                    CHECK (start_time_seconds BETWEEN 1 AND 3600),
                fuel_kind TEXT NOT NULL CHECK (fuel_kind IN
                    ('none','diesel','gas','hydrogen','battery_charge')),
                min_reserve_bp INTEGER NOT NULL
                    CHECK (min_reserve_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('registered','available','unavailable',
                     'maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (source_kind != 'battery'
                    OR fuel_kind = 'battery_charge'),
                CHECK (source_kind != 'diesel_genset'
                    OR fuel_kind = 'diesel')
            )
            """,
            "CREATE INDEX blackstart_units_site_idx"
            " ON blackstart_units(site_id, status, source_kind)",
            """
            CREATE TABLE cranking_paths (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES blackstart_units(id),
                target_asset_id INTEGER REFERENCES assets(id),
                path_kind TEXT NOT NULL CHECK (path_kind IN
                    ('aux_supply','station_service','feeder_energisation',
                     'transformer_energisation','other')),
                voltage_kv_milli INTEGER NOT NULL
                    CHECK (voltage_kv_milli > 0),
                max_load_w INTEGER NOT NULL CHECK (max_load_w > 0),
                losses_bp INTEGER NOT NULL
                    CHECK (losses_bp BETWEEN 0 AND 9999),
                switching_steps INTEGER NOT NULL
                    CHECK (switching_steps BETWEEN 1 AND 100),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','suspended','retired')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status != 'draft' OR approved_by IS NULL),
                CHECK (status NOT IN ('approved','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL))
            )
            """,
            "CREATE INDEX cranking_paths_unit_idx" " ON cranking_paths(unit_id, status, path_kind)",
            """
            CREATE TABLE island_zones (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                zone_kind TEXT NOT NULL CHECK (zone_kind IN
                    ('microgrid','campus','industrial','community','other')),
                nominal_voltage_kv_milli INTEGER NOT NULL
                    CHECK (nominal_voltage_kv_milli > 0),
                frequency_milli_hz INTEGER NOT NULL
                    CHECK (frequency_milli_hz BETWEEN 45000 AND 65000),
                max_island_load_w INTEGER NOT NULL
                    CHECK (max_island_load_w > 0),
                min_generation_w INTEGER NOT NULL
                    CHECK (min_generation_w >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','islandable','islanded',
                     'grid_connected','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (min_generation_w <= max_island_load_w)
            )
            """,
            "CREATE INDEX island_zones_site_idx" " ON island_zones(site_id, status, zone_kind)",
            """
            CREATE TABLE critical_loads (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                zone_id INTEGER NOT NULL REFERENCES island_zones(id),
                tier INTEGER NOT NULL CHECK (tier BETWEEN 1 AND 3),
                load_name TEXT NOT NULL,
                demand_w INTEGER NOT NULL CHECK (demand_w > 0),
                shed_priority INTEGER NOT NULL
                    CHECK (shed_priority BETWEEN 1 AND 999),
                status TEXT NOT NULL CHECK (status IN
                    ('active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (zone_id, shed_priority),
                CHECK (tier != 1 OR status != 'suspended')
            )
            """,
            "CREATE INDEX critical_loads_zone_idx" " ON critical_loads(zone_id, tier, status)",
            """
            CREATE TABLE restoration_sequences (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                zone_id INTEGER REFERENCES island_zones(id),
                name TEXT NOT NULL,
                trigger_kind TEXT NOT NULL CHECK (trigger_kind IN
                    ('total_blackout','partial_blackout','islanding',
                     'planned_test','other')),
                target_duration_minutes INTEGER NOT NULL
                    CHECK (target_duration_minutes BETWEEN 1 AND 10080),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','active','completed',
                     'aborted','superseded')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                started_at TEXT,
                completed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status != 'draft' OR approved_by IS NULL),
                CHECK (status NOT IN ('approved','active','completed','aborted')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','completed','aborted')
                    OR started_at IS NOT NULL),
                CHECK ((status IN ('completed','aborted'))
                    = (completed_at IS NOT NULL)),
                CHECK (completed_at IS NULL OR completed_at > started_at)
            )
            """,
            "CREATE INDEX restoration_sequences_site_idx"
            " ON restoration_sequences(site_id, status, trigger_kind)",
            """
            CREATE TABLE restoration_steps (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                sequence_id INTEGER NOT NULL
                    REFERENCES restoration_sequences(id),
                step_order INTEGER NOT NULL
                    CHECK (step_order BETWEEN 1 AND 999),
                action_kind TEXT NOT NULL CHECK (action_kind IN
                    ('start_unit','energise_feeder','pickup_load',
                     'synchronise','switching','verify','other')),
                unit_id INTEGER REFERENCES blackstart_units(id),
                zone_id INTEGER REFERENCES island_zones(id),
                load_tier INTEGER CHECK (load_tier BETWEEN 1 AND 3),
                estimated_minutes INTEGER NOT NULL
                    CHECK (estimated_minutes BETWEEN 1 AND 1440),
                depends_on_order INTEGER
                    CHECK (depends_on_order >= 1),
                status TEXT NOT NULL CHECK (status IN
                    ('pending','in_progress','done','skipped','failed')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (sequence_id, step_order),
                CHECK (depends_on_order IS NULL
                    OR depends_on_order < step_order),
                CHECK (action_kind != 'start_unit'
                    OR unit_id IS NOT NULL),
                CHECK (action_kind != 'pickup_load'
                    OR load_tier IS NOT NULL),
                CHECK ((status IN ('done','skipped','failed'))
                    = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL)
                    = (completed_at IS NULL))
            )
            """,
            "CREATE INDEX restoration_steps_sequence_idx"
            " ON restoration_steps(sequence_id, step_order, status)",
            """
            CREATE TABLE resilience_drills (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                zone_id INTEGER REFERENCES island_zones(id),
                sequence_id INTEGER REFERENCES restoration_sequences(id),
                drill_kind TEXT NOT NULL CHECK (drill_kind IN
                    ('black_start','islanding','load_shed',
                     'restoration','tabletop')),
                scheduled_on TEXT NOT NULL,
                conducted_on TEXT,
                duration_minutes INTEGER
                    CHECK (duration_minutes BETWEEN 1 AND 10080),
                result TEXT NOT NULL CHECK (result IN
                    ('pending','pass','fail','partial')),
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','conducted','signed_off','cancelled')),
                created_by TEXT NOT NULL,
                conducted_by TEXT,
                signed_off_by TEXT,
                signed_off_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status IN ('conducted','signed_off'))
                    = (conducted_on IS NOT NULL)),
                CHECK ((conducted_on IS NULL)
                    = (conducted_by IS NULL)),
                CHECK ((conducted_on IS NULL)
                    = (duration_minutes IS NULL)),
                CHECK (conducted_on IS NULL
                    OR conducted_on >= scheduled_on),
                CHECK ((status = 'signed_off')
                    = (signed_off_by IS NOT NULL)),
                CHECK ((signed_off_by IS NULL)
                    = (signed_off_on IS NULL)),
                CHECK (signed_off_on IS NULL
                    OR signed_off_on >= conducted_on),
                CHECK (status != 'cancelled' OR result = 'pending'),
                CHECK (status NOT IN ('conducted','signed_off')
                    OR result != 'pending')
            )
            """,
            "CREATE INDEX resilience_drills_site_idx"
            " ON resilience_drills(site_id, status, scheduled_on)",
            """
            CREATE TABLE drill_remediations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                drill_id INTEGER NOT NULL
                    REFERENCES resilience_drills(id),
                title TEXT NOT NULL,
                owner TEXT NOT NULL,
                due_on TEXT NOT NULL,
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                status TEXT NOT NULL CHECK (status IN
                    ('open','in_progress','completed','waived')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status IN ('completed','waived'))
                    = (closed_by IS NOT NULL)),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL))
            )
            """,
            "CREATE INDEX drill_remediations_drill_idx"
            " ON drill_remediations(drill_id, status, due_on)",
            """
            CREATE TABLE readiness_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES blackstart_units(id),
                checked_on TEXT NOT NULL,
                checker TEXT NOT NULL,
                fuel_level_bp INTEGER
                    CHECK (fuel_level_bp BETWEEN 0 AND 10000),
                charge_level_bp INTEGER
                    CHECK (charge_level_bp BETWEEN 0 AND 10000),
                stored_energy_wh INTEGER NOT NULL
                    CHECK (stored_energy_wh >= 0),
                runtime_minutes INTEGER NOT NULL
                    CHECK (runtime_minutes >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (fuel_level_bp IS NULL
                    OR charge_level_bp IS NULL),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL)
                    = (verified_on IS NULL)),
                CHECK (verified_on IS NULL
                    OR verified_on >= checked_on)
            )
            """,
            "CREATE INDEX readiness_checks_unit_idx"
            " ON readiness_checks(unit_id, status, checked_on)",
            """
            CREATE TABLE islanding_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                zone_id INTEGER NOT NULL REFERENCES island_zones(id),
                cause TEXT NOT NULL CHECK (cause IN
                    ('grid_fault','planned','drill','storm','other')),
                started_at TEXT NOT NULL,
                ended_at TEXT,
                peak_load_w INTEGER NOT NULL CHECK (peak_load_w >= 0),
                served_energy_wh INTEGER NOT NULL
                    CHECK (served_energy_wh >= 0),
                unserved_energy_wh INTEGER NOT NULL
                    CHECK (unserved_energy_wh >= 0),
                load_shed_w INTEGER NOT NULL CHECK (load_shed_w >= 0),
                tiers_shed INTEGER NOT NULL
                    CHECK (tiers_shed IN (0, 2, 3)),
                status TEXT NOT NULL CHECK (status IN
                    ('islanded','resynchronised','failed')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'islanded') = (ended_at IS NULL)),
                CHECK ((ended_at IS NULL) = (closed_by IS NULL)),
                CHECK (ended_at IS NULL OR ended_at > started_at),
                CHECK ((load_shed_w = 0) = (tiers_shed = 0))
            )
            """,
            "CREATE INDEX islanding_events_zone_idx"
            " ON islanding_events(zone_id, status, started_at)",
        ),
    ),
    (
        36,
        (
            """
            CREATE TABLE flex_portfolios (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                aggregator_name TEXT NOT NULL,
                region TEXT NOT NULL DEFAULT '',
                baseline_method TEXT NOT NULL CHECK (baseline_method IN
                    ('rolling_average','x_of_y','meter_before_after')),
                baseline_days INTEGER NOT NULL
                    CHECK (baseline_days BETWEEN 1 AND 60),
                baseline_x_days INTEGER CHECK (baseline_x_days IS NULL
                    OR (baseline_x_days >= 1
                        AND baseline_x_days <= baseline_days)),
                adjustment_cap_bp INTEGER NOT NULL DEFAULT 2000
                    CHECK (adjustment_cap_bp BETWEEN 0 AND 10000),
                min_notice_minutes INTEGER NOT NULL DEFAULT 60
                    CHECK (min_notice_minutes BETWEEN 0 AND 10080),
                max_event_minutes INTEGER NOT NULL DEFAULT 240
                    CHECK (max_event_minutes BETWEEN 15 AND 1440),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((baseline_method = 'x_of_y')
                    = (baseline_x_days IS NOT NULL))
            )
            """,
            "CREATE INDEX flex_portfolios_site_idx" " ON flex_portfolios(site_id, status)",
            """
            CREATE TABLE flex_loads (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                portfolio_id INTEGER NOT NULL REFERENCES flex_portfolios(id),
                load_name TEXT NOT NULL,
                customer_ref TEXT NOT NULL DEFAULT '',
                load_kind TEXT NOT NULL CHECK (load_kind IN
                    ('hvac','refrigeration','water_heating','ev_charging',
                     'industrial_process','lighting','battery','other')),
                direction TEXT NOT NULL CHECK (direction IN
                    ('reduce','increase','shift')),
                enrolled_w INTEGER NOT NULL CHECK (enrolled_w > 0),
                baseline_w INTEGER NOT NULL CHECK (baseline_w >= 0),
                ramp_minutes INTEGER NOT NULL DEFAULT 15
                    CHECK (ramp_minutes BETWEEN 0 AND 240),
                max_duration_minutes INTEGER NOT NULL DEFAULT 240
                    CHECK (max_duration_minutes BETWEEN 15 AND 1440),
                recovery_minutes INTEGER NOT NULL DEFAULT 60
                    CHECK (recovery_minutes BETWEEN 0 AND 1440),
                window_start_minute INTEGER NOT NULL DEFAULT 0
                    CHECK (window_start_minute BETWEEN 0 AND 1439),
                window_end_minute INTEGER NOT NULL DEFAULT 1440
                    CHECK (window_end_minute BETWEEN 1 AND 1440),
                status TEXT NOT NULL CHECK (status IN
                    ('enrolled','active','suspended','withdrawn')),
                enrolled_on TEXT NOT NULL,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (window_end_minute > window_start_minute),
                CHECK (direction = 'increase' OR enrolled_w <= baseline_w)
            )
            """,
            "CREATE INDEX flex_loads_portfolio_idx"
            " ON flex_loads(portfolio_id, status, direction)",
            """
            CREATE TABLE flex_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                portfolio_id INTEGER NOT NULL REFERENCES flex_portfolios(id),
                counterparty TEXT NOT NULL,
                market TEXT NOT NULL CHECK (market IN
                    ('capacity','balancing','wholesale','distribution',
                     'ancillary')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                committed_w INTEGER NOT NULL CHECK (committed_w > 0),
                availability_micro_cents_per_kw_hour INTEGER NOT NULL
                    CHECK (availability_micro_cents_per_kw_hour >= 0),
                utilisation_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (utilisation_micro_cents_per_kwh >= 0),
                penalty_bp INTEGER NOT NULL DEFAULT 5000
                    CHECK (penalty_bp BETWEEN 0 AND 10000),
                threshold_bp INTEGER NOT NULL DEFAULT 8000
                    CHECK (threshold_bp BETWEEN 1 AND 10000),
                penalty_cap_cents INTEGER CHECK (penalty_cap_cents IS NULL
                    OR penalty_cap_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status != 'draft' OR approved_by IS NULL)
            )
            """,
            "CREATE INDEX flex_contracts_portfolio_idx"
            " ON flex_contracts(portfolio_id, status, market)",
            """
            CREATE TABLE flex_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL REFERENCES flex_contracts(id),
                direction TEXT NOT NULL CHECK (direction IN
                    ('reduce','increase','shift')),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                target_w INTEGER NOT NULL CHECK (target_w > 0),
                baseline_method TEXT NOT NULL CHECK (baseline_method IN
                    ('rolling_average','x_of_y','meter_before_after')),
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','dispatched','completed','measured',
                     'settled','cancelled')),
                created_by TEXT NOT NULL,
                dispatched_by TEXT,
                dispatched_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((dispatched_by IS NULL) = (dispatched_at IS NULL)),
                CHECK (status != 'scheduled' OR dispatched_by IS NULL),
                CHECK (status NOT IN
                    ('dispatched','completed','measured','settled')
                    OR dispatched_by IS NOT NULL)
            )
            """,
            "CREATE INDEX flex_events_contract_idx"
            " ON flex_events(contract_id, status, starts_at)",
            """
            CREATE TABLE flex_dispatches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                event_id INTEGER NOT NULL REFERENCES flex_events(id),
                load_id INTEGER NOT NULL REFERENCES flex_loads(id),
                instructed_w INTEGER NOT NULL CHECK (instructed_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('instructed','acknowledged','opted_out','failed')),
                acknowledged_at TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (event_id, load_id),
                CHECK ((status = 'acknowledged')
                    = (acknowledged_at IS NOT NULL)
                    OR status IN ('opted_out','failed'))
            )
            """,
            "CREATE INDEX flex_dispatches_event_idx" " ON flex_dispatches(event_id, status)",
            "CREATE INDEX flex_dispatches_load_idx" " ON flex_dispatches(load_id, status)",
            """
            CREATE TABLE flex_baseline_samples (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                load_id INTEGER NOT NULL REFERENCES flex_loads(id),
                sample_on TEXT NOT NULL,
                avg_w INTEGER NOT NULL CHECK (avg_w >= 0),
                excluded INTEGER NOT NULL DEFAULT 0
                    CHECK (excluded IN (0, 1)),
                exclusion_reason TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (load_id, sample_on),
                CHECK (excluded = 0 OR exclusion_reason != '')
            )
            """,
            "CREATE INDEX flex_samples_load_idx" " ON flex_baseline_samples(load_id, sample_on)",
            """
            CREATE TABLE flex_baselines (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                event_id INTEGER NOT NULL REFERENCES flex_events(id),
                load_id INTEGER NOT NULL REFERENCES flex_loads(id),
                method TEXT NOT NULL CHECK (method IN
                    ('rolling_average','x_of_y','meter_before_after')),
                baseline_w INTEGER NOT NULL CHECK (baseline_w >= 0),
                sample_count INTEGER NOT NULL CHECK (sample_count >= 0),
                adjustment_bp INTEGER NOT NULL DEFAULT 0
                    CHECK (adjustment_bp BETWEEN -10000 AND 10000),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (event_id, load_id)
            )
            """,
            "CREATE INDEX flex_baselines_event_idx" " ON flex_baselines(event_id, load_id)",
            """
            CREATE TABLE flex_measurements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                event_id INTEGER NOT NULL REFERENCES flex_events(id),
                load_id INTEGER NOT NULL REFERENCES flex_loads(id),
                actual_w INTEGER NOT NULL CHECK (actual_w >= 0),
                baseline_w INTEGER NOT NULL CHECK (baseline_w >= 0),
                instructed_w INTEGER NOT NULL CHECK (instructed_w > 0),
                delivered_w INTEGER NOT NULL,
                delivered_wh INTEGER NOT NULL,
                performance_bp INTEGER NOT NULL,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (event_id, load_id)
            )
            """,
            "CREATE INDEX flex_measurements_event_idx" " ON flex_measurements(event_id, load_id)",
            """
            CREATE TABLE flex_settlements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                event_id INTEGER NOT NULL REFERENCES flex_events(id),
                committed_w INTEGER NOT NULL CHECK (committed_w > 0),
                instructed_w INTEGER NOT NULL CHECK (instructed_w > 0),
                delivered_w INTEGER NOT NULL,
                performance_bp INTEGER NOT NULL,
                availability_cents INTEGER NOT NULL
                    CHECK (availability_cents >= 0),
                utilisation_cents INTEGER NOT NULL
                    CHECK (utilisation_cents >= 0),
                penalty_cents INTEGER NOT NULL CHECK (penalty_cents >= 0),
                net_cents INTEGER NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','paid','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                paid_on TEXT,
                void_reason TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (net_cents = availability_cents
                    + utilisation_cents - penalty_cents),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (status NOT IN ('confirmed','paid')
                    OR confirmed_by IS NOT NULL),
                CHECK (status != 'paid' OR paid_on IS NOT NULL),
                CHECK (status != 'void' OR void_reason != '')
            )
            """,
            "CREATE INDEX flex_settlements_status_idx" " ON flex_settlements(status, event_id)",
        ),
    ),
)
