"""Schema migrations (versions 40-42), split from ``migrations_recent``.

Append-only and verbatim: ``migrations_recent`` concatenates the split
modules in version order; shipped migrations are never
edited in place.
"""

from __future__ import annotations

RECENT_40_42_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        40,
        (
            """
            CREATE TABLE geo_plants (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                plant_kind TEXT NOT NULL CHECK (plant_kind IN
                    ('flash','binary','dry_steam','enhanced')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                rated_power_w INTEGER NOT NULL CHECK (rated_power_w > 0),
                thermal_capacity_w INTEGER NOT NULL
                    CHECK (thermal_capacity_w > 0),
                design_flow_milli_kg_s INTEGER NOT NULL
                    CHECK (design_flow_milli_kg_s > 0),
                reinjection_target_bp INTEGER NOT NULL
                    CHECK (reinjection_target_bp BETWEEN 1 AND 10000),
                min_pressure_milli_bar INTEGER NOT NULL
                    CHECK (min_pressure_milli_bar > 0),
                max_silica_milli_mg_l INTEGER NOT NULL
                    CHECK (max_silica_milli_mg_l > 0),
                scaling_limit_milli INTEGER NOT NULL
                    CHECK (scaling_limit_milli BETWEEN -5000 AND 5000),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX geo_plants_site_idx ON geo_plants(site_id, status)",
            """
            CREATE TABLE geo_wells (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES geo_plants(id),
                well_kind TEXT NOT NULL CHECK (well_kind IN
                    ('production','injection','monitoring')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','drilling','completed','active','shut_in',
                     'workover','abandoned')),
                depth_milli_m INTEGER NOT NULL CHECK (depth_milli_m > 0),
                max_flow_milli_kg_s INTEGER NOT NULL
                    CHECK (max_flow_milli_kg_s >= 0),
                design_temp_milli_c INTEGER NOT NULL
                    CHECK (design_temp_milli_c BETWEEN 0 AND 400000),
                drilled_on TEXT,
                completed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((well_kind = 'monitoring')
                    = (max_flow_milli_kg_s = 0)),
                CHECK (completed_on IS NULL OR drilled_on IS NOT NULL),
                CHECK (completed_on IS NULL OR completed_on >= drilled_on)
            )
            """,
            "CREATE INDEX geo_wells_plant_idx" " ON geo_wells(plant_id, status, well_kind)",
            """
            CREATE TABLE geo_reservoir_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES geo_wells(id),
                read_at TEXT NOT NULL,
                pressure_milli_bar INTEGER NOT NULL
                    CHECK (pressure_milli_bar > 0),
                temp_milli_c INTEGER NOT NULL
                    CHECK (temp_milli_c BETWEEN 0 AND 400000),
                flow_milli_kg_s INTEGER NOT NULL
                    CHECK (flow_milli_kg_s >= 0),
                enthalpy_milli_kj_kg INTEGER NOT NULL
                    CHECK (enthalpy_milli_kj_kg > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL) = (verified_at IS NULL))
            )
            """,
            "CREATE INDEX geo_readings_well_idx"
            " ON geo_reservoir_readings(well_id, status, read_at)",
            """
            CREATE TABLE geo_brine_samples (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES geo_wells(id),
                sampled_on TEXT NOT NULL,
                ph_milli INTEGER NOT NULL CHECK (ph_milli BETWEEN 0 AND 14000),
                silica_milli_mg_l INTEGER NOT NULL
                    CHECK (silica_milli_mg_l >= 0),
                chloride_milli_mg_l INTEGER NOT NULL
                    CHECK (chloride_milli_mg_l >= 0),
                tds_milli_mg_l INTEGER NOT NULL CHECK (tds_milli_mg_l >= 0),
                scaling_index_milli INTEGER NOT NULL
                    CHECK (scaling_index_milli BETWEEN -5000 AND 5000),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK (verified_on IS NULL OR verified_on >= sampled_on)
            )
            """,
            "CREATE INDEX geo_brine_well_idx" " ON geo_brine_samples(well_id, status, sampled_on)",
            """
            CREATE TABLE geo_reinjection_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES geo_plants(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                produced_kg INTEGER NOT NULL CHECK (produced_kg > 0),
                reinjected_kg INTEGER NOT NULL CHECK (reinjected_kg >= 0),
                vented_kg INTEGER NOT NULL CHECK (vented_kg >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','void')),
                waiver_reason TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK (reinjected_kg + vented_kg <= produced_kg),
                CHECK ((status = 'confirmed') = (confirmed_by IS NOT NULL)),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_end)
            )
            """,
            "CREATE INDEX geo_reinjection_plant_idx"
            " ON geo_reinjection_records(plant_id, status, period_start)",
            """
            CREATE TABLE geo_workovers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES geo_wells(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('scale_removal','pump_replacement','casing_repair',
                     'stimulation','inspection','other')),
                scheduled_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','approved','in_progress','completed',
                     'cancelled')),
                cost_cents INTEGER NOT NULL CHECK (cost_cents >= 0),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status != 'planned' OR approved_by IS NULL),
                CHECK (status NOT IN ('approved','in_progress','completed')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK ((status = 'completed') = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK (completed_on IS NULL OR completed_on >= scheduled_on)
            )
            """,
            "CREATE INDEX geo_workovers_well_idx"
            " ON geo_workovers(well_id, status, scheduled_on)",
            """
            CREATE TABLE geo_output_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES geo_plants(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                electric_wh INTEGER NOT NULL CHECK (electric_wh >= 0),
                heat_wh INTEGER NOT NULL CHECK (heat_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK (electric_wh + heat_wh > 0),
                CHECK ((status = 'confirmed') = (confirmed_by IS NOT NULL)),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_end)
            )
            """,
            "CREATE INDEX geo_output_plant_idx"
            " ON geo_output_records(plant_id, status, period_start)",
            """
            CREATE TABLE geo_heat_sales (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES geo_plants(id),
                output_id INTEGER NOT NULL REFERENCES geo_output_records(id),
                buyer TEXT NOT NULL,
                heat_wh INTEGER NOT NULL CHECK (heat_wh > 0),
                price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kwh >= 0),
                amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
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
                CHECK (status != 'draft' OR confirmed_by IS NULL),
                CHECK (status NOT IN ('confirmed','settled')
                    OR confirmed_by IS NOT NULL),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'settled') = (settled_by IS NOT NULL)),
                CHECK ((settled_by IS NULL) = (settled_on IS NULL)),
                CHECK (settled_on IS NULL OR settled_on >= confirmed_on)
            )
            """,
            "CREATE INDEX geo_heat_sales_plant_idx"
            " ON geo_heat_sales(plant_id, status, output_id)",
        ),
    ),
    (
        41,
        (
            """
            CREATE TABLE soiling_stations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER REFERENCES assets(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('reference_cell','paired_module','dust_sensor',
                     'optical')),
                tilt_tenths_deg INTEGER NOT NULL
                    CHECK (tilt_tenths_deg BETWEEN 0 AND 900),
                trigger_loss_bp INTEGER NOT NULL
                    CHECK (trigger_loss_bp BETWEEN 1 AND 10000),
                reference_capacity_w INTEGER NOT NULL
                    CHECK (reference_capacity_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX soiling_stations_site_idx" " ON soiling_stations(site_id, status, kind)",
            """
            CREATE TABLE soiling_measurements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                station_id INTEGER NOT NULL
                    REFERENCES soiling_stations(id),
                recorded_on TEXT NOT NULL,
                clean_yield_wh INTEGER NOT NULL
                    CHECK (clean_yield_wh > 0),
                soiled_yield_wh INTEGER NOT NULL
                    CHECK (soiled_yield_wh >= 0),
                dust_density_milli_g_m2 INTEGER NOT NULL
                    CHECK (dust_density_milli_g_m2 >= 0),
                rainfall_milli_mm INTEGER NOT NULL
                    CHECK (rainfall_milli_mm >= 0),
                method TEXT NOT NULL CHECK (method IN
                    ('paired_reference','iv_curve','optical','manual')),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (soiled_yield_wh <= clean_yield_wh),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK (verified_on IS NULL
                    OR verified_on >= recorded_on)
            )
            """,
            "CREATE INDEX soiling_measurements_station_idx"
            " ON soiling_measurements(station_id, status, recorded_on)",
            """
            CREATE TABLE cleaning_robots (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('dry_brush','wet_wash','hybrid','tractor_mounted')),
                coverage_milli_ha_day INTEGER NOT NULL
                    CHECK (coverage_milli_ha_day > 0),
                water_tank_milli_l INTEGER NOT NULL
                    CHECK (water_tank_milli_l >= 0),
                energy_per_ha_wh INTEGER NOT NULL
                    CHECK (energy_per_ha_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (kind != 'dry_brush' OR water_tank_milli_l = 0),
                CHECK (kind NOT IN ('wet_wash','hybrid')
                    OR water_tank_milli_l > 0)
            )
            """,
            "CREATE INDEX cleaning_robots_site_idx" " ON cleaning_robots(site_id, status, kind)",
            """
            CREATE TABLE cleaning_campaigns (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                robot_id INTEGER REFERENCES cleaning_robots(id),
                asset_id INTEGER REFERENCES assets(id),
                station_id INTEGER REFERENCES soiling_stations(id),
                method TEXT NOT NULL CHECK (method IN
                    ('robot_dry','robot_wet','manual_wet','manual_dry',
                     'tractor')),
                planned_area_milli_ha INTEGER NOT NULL
                    CHECK (planned_area_milli_ha > 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                energy_price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (energy_price_micro_cents_per_kwh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','in_progress','completed',
                     'settled','cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                completed_by TEXT,
                completed_on TEXT,
                cleaned_area_milli_ha INTEGER
                    CHECK (cleaned_area_milli_ha > 0),
                water_used_milli_l INTEGER
                    CHECK (water_used_milli_l >= 0),
                cost_cents INTEGER CHECK (cost_cents >= 0),
                recovered_energy_wh INTEGER
                    CHECK (recovered_energy_wh >= 0),
                settled_by TEXT,
                settled_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK (method NOT IN ('robot_dry','robot_wet','tractor')
                    OR robot_id IS NOT NULL),
                CHECK (method NOT IN ('manual_wet','manual_dry')
                    OR robot_id IS NULL),
                CHECK (status = 'draft' OR status = 'cancelled'
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('completed','settled')
                    OR completed_by IS NOT NULL),
                CHECK ((completed_by IS NULL)
                    = (completed_on IS NULL)),
                CHECK ((status IN ('completed','settled'))
                    = (cleaned_area_milli_ha IS NOT NULL)),
                CHECK ((cleaned_area_milli_ha IS NULL)
                    = (water_used_milli_l IS NULL)),
                CHECK ((cleaned_area_milli_ha IS NULL)
                    = (cost_cents IS NULL)),
                CHECK ((cleaned_area_milli_ha IS NULL)
                    = (recovered_energy_wh IS NULL)),
                CHECK (cleaned_area_milli_ha IS NULL
                    OR cleaned_area_milli_ha
                        <= planned_area_milli_ha),
                CHECK (method NOT IN ('robot_dry','manual_dry')
                    OR water_used_milli_l IS NULL
                    OR water_used_milli_l = 0),
                CHECK ((status = 'settled')
                    = (settled_by IS NOT NULL)),
                CHECK ((settled_by IS NULL) = (settled_on IS NULL)),
                CHECK (completed_on IS NULL
                    OR completed_on >= starts_on),
                CHECK (settled_on IS NULL
                    OR settled_on >= completed_on)
            )
            """,
            "CREATE INDEX cleaning_campaigns_site_idx"
            " ON cleaning_campaigns(site_id, status, starts_on)",
            "CREATE INDEX cleaning_campaigns_robot_idx"
            " ON cleaning_campaigns(robot_id, status, starts_on)",
            """
            CREATE TABLE tracker_fleets (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER REFERENCES assets(id),
                axis_kind TEXT NOT NULL CHECK (axis_kind IN
                    ('single_axis','dual_axis')),
                tracker_count INTEGER NOT NULL
                    CHECK (tracker_count > 0),
                rated_power_w INTEGER NOT NULL
                    CHECK (rated_power_w > 0),
                stow_wind_tenths_ms INTEGER NOT NULL
                    CHECK (stow_wind_tenths_ms > 0),
                stow_angle_tenths_deg INTEGER NOT NULL
                    CHECK (stow_angle_tenths_deg BETWEEN -900 AND 900),
                min_angle_tenths_deg INTEGER NOT NULL
                    CHECK (min_angle_tenths_deg BETWEEN -900 AND 900),
                max_angle_tenths_deg INTEGER NOT NULL
                    CHECK (max_angle_tenths_deg BETWEEN -900 AND 900),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (min_angle_tenths_deg < max_angle_tenths_deg),
                CHECK (stow_angle_tenths_deg
                    BETWEEN min_angle_tenths_deg
                    AND max_angle_tenths_deg)
            )
            """,
            "CREATE INDEX tracker_fleets_site_idx" " ON tracker_fleets(site_id, status, axis_kind)",
            """
            CREATE TABLE tracker_stow_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                fleet_id INTEGER NOT NULL REFERENCES tracker_fleets(id),
                reason TEXT NOT NULL CHECK (reason IN
                    ('wind','hail','snow','maintenance','grid')),
                starts_at TEXT NOT NULL,
                ends_at TEXT,
                peak_wind_tenths_ms INTEGER NOT NULL
                    CHECK (peak_wind_tenths_ms >= 0),
                angle_tenths_deg INTEGER NOT NULL
                    CHECK (angle_tenths_deg BETWEEN -900 AND 900),
                status TEXT NOT NULL CHECK (status IN
                    ('active','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                lost_energy_wh INTEGER CHECK (lost_energy_wh >= 0),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at IS NULL OR ends_at > starts_at),
                CHECK ((status = 'completed') = (ends_at IS NOT NULL)),
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK ((status = 'completed')
                    = (lost_energy_wh IS NOT NULL))
            )
            """,
            "CREATE INDEX tracker_stow_events_fleet_idx"
            " ON tracker_stow_events(fleet_id, status, starts_at)",
        ),
    ),
    (
        42,
        (
            """
            CREATE TABLE tidal_devices (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER REFERENCES assets(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('tidal_turbine','wave_point_absorber',
                     'wave_oscillating_column','wave_attenuator')),
                rated_power_w INTEGER NOT NULL
                    CHECK (rated_power_w > 0),
                dimension_milli_m INTEGER NOT NULL
                    CHECK (dimension_milli_m > 0),
                depth_milli_m INTEGER NOT NULL
                    CHECK (depth_milli_m > 0),
                min_resource_milli INTEGER NOT NULL
                    CHECK (min_resource_milli > 0),
                rated_resource_milli INTEGER NOT NULL
                    CHECK (rated_resource_milli > 0),
                max_resource_milli INTEGER NOT NULL
                    CHECK (max_resource_milli > 0),
                availability_target_bp INTEGER NOT NULL
                    CHECK (availability_target_bp BETWEEN 1 AND 10000),
                cleaning_trigger_bp INTEGER NOT NULL
                    CHECK (cleaning_trigger_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (min_resource_milli < rated_resource_milli),
                CHECK (rated_resource_milli <= max_resource_milli)
            )
            """,
            "CREATE INDEX tidal_devices_site_idx" " ON tidal_devices(site_id, status, kind)",
            """
            CREATE TABLE tidal_cables (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                device_id INTEGER NOT NULL
                    REFERENCES tidal_devices(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('export_cable','array_cable','mooring_line',
                     'umbilical')),
                length_milli_m INTEGER NOT NULL
                    CHECK (length_milli_m > 0),
                voltage_milli_kv INTEGER NOT NULL
                    CHECK (voltage_milli_kv >= 0),
                burial_milli_m INTEGER NOT NULL
                    CHECK (burial_milli_m >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','faulted','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (kind != 'mooring_line'
                    OR voltage_milli_kv = 0),
                CHECK (kind = 'mooring_line'
                    OR voltage_milli_kv > 0),
                CHECK (kind != 'mooring_line'
                    OR burial_milli_m = 0)
            )
            """,
            "CREATE INDEX tidal_cables_device_idx" " ON tidal_cables(device_id, status, kind)",
            """
            CREATE TABLE tidal_windows (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                device_id INTEGER NOT NULL
                    REFERENCES tidal_devices(id),
                phase TEXT NOT NULL CHECK (phase IN
                    ('flood','ebb','high_slack','low_slack')),
                regime TEXT NOT NULL CHECK (regime IN
                    ('spring','neap','mean')),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                predicted_resource_milli INTEGER NOT NULL
                    CHECK (predicted_resource_milli >= 0),
                predicted_energy_wh INTEGER NOT NULL
                    CHECK (predicted_energy_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('open','closed','cancelled')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                actual_resource_milli INTEGER
                    CHECK (actual_resource_milli >= 0),
                actual_energy_wh INTEGER
                    CHECK (actual_energy_wh >= 0),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((status = 'closed')
                    = (closed_by IS NOT NULL)),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'closed')
                    = (actual_energy_wh IS NOT NULL)),
                CHECK ((actual_energy_wh IS NULL)
                    = (actual_resource_milli IS NULL))
            )
            """,
            "CREATE INDEX tidal_windows_device_idx"
            " ON tidal_windows(device_id, status, starts_at)",
            """
            CREATE TABLE tidal_output (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                device_id INTEGER NOT NULL
                    REFERENCES tidal_devices(id),
                window_id INTEGER REFERENCES tidal_windows(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                gross_energy_wh INTEGER NOT NULL
                    CHECK (gross_energy_wh >= 0),
                parasitic_energy_wh INTEGER NOT NULL
                    CHECK (parasitic_energy_wh >= 0),
                available_minutes INTEGER NOT NULL
                    CHECK (available_minutes >= 0),
                resource_minutes INTEGER NOT NULL
                    CHECK (resource_minutes >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK (parasitic_energy_wh <= gross_energy_wh),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL)
                    = (verified_on IS NULL))
            )
            """,
            "CREATE INDEX tidal_output_device_idx"
            " ON tidal_output(device_id, status, period_start)",
            """
            CREATE TABLE subsea_inspections (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                device_id INTEGER NOT NULL
                    REFERENCES tidal_devices(id),
                cable_id INTEGER REFERENCES tidal_cables(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('mooring','cable','connector','foundation',
                     'scour','device')),
                method TEXT NOT NULL CHECK (method IN
                    ('rov','diver','sonar','visual')),
                scheduled_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                result TEXT CHECK (result IN
                    ('pass','attention','fail')),
                marine_growth_bp INTEGER
                    CHECK (marine_growth_bp BETWEEN 0 AND 10000),
                exposure_milli_m INTEGER
                    CHECK (exposure_milli_m >= 0),
                next_due_on TEXT,
                finding TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL)
                    = (completed_on IS NULL)),
                CHECK ((status = 'completed')
                    = (result IS NOT NULL)),
                CHECK ((result IS NULL)
                    = (marine_growth_bp IS NULL)),
                CHECK ((result IS NULL)
                    = (exposure_milli_m IS NULL)),
                CHECK ((result IS NULL) = (next_due_on IS NULL)),
                CHECK (completed_on IS NULL
                    OR completed_on >= scheduled_on),
                CHECK (next_due_on IS NULL
                    OR next_due_on > completed_on),
                CHECK (result IS NULL OR result = 'pass'
                    OR finding != '')
            )
            """,
            "CREATE INDEX subsea_inspections_device_idx"
            " ON subsea_inspections(device_id, status, scheduled_on)",
            "CREATE INDEX subsea_inspections_cable_idx"
            " ON subsea_inspections(cable_id, status, scheduled_on)",
            """
            CREATE TABLE marine_cleanings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                device_id INTEGER NOT NULL
                    REFERENCES tidal_devices(id),
                method TEXT NOT NULL CHECK (method IN
                    ('rov_brush','diver_manual','water_jet')),
                planned_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','approved','completed','cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                completed_by TEXT,
                completed_on TEXT,
                growth_before_bp INTEGER
                    CHECK (growth_before_bp BETWEEN 0 AND 10000),
                growth_after_bp INTEGER
                    CHECK (growth_after_bp BETWEEN 0 AND 10000),
                removed_mass_grams INTEGER
                    CHECK (removed_mass_grams >= 0),
                cost_cents INTEGER CHECK (cost_cents >= 0),
                downtime_minutes INTEGER
                    CHECK (downtime_minutes >= 0),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status = 'planned' OR status = 'cancelled'
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL)
                    = (approved_on IS NULL)),
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL)
                    = (completed_on IS NULL)),
                CHECK ((status = 'completed')
                    = (growth_before_bp IS NOT NULL)),
                CHECK ((growth_before_bp IS NULL)
                    = (growth_after_bp IS NULL)),
                CHECK ((growth_before_bp IS NULL)
                    = (removed_mass_grams IS NULL)),
                CHECK ((growth_before_bp IS NULL)
                    = (cost_cents IS NULL)),
                CHECK ((growth_before_bp IS NULL)
                    = (downtime_minutes IS NULL)),
                CHECK (growth_after_bp IS NULL
                    OR growth_after_bp <= growth_before_bp),
                CHECK (approved_on IS NULL
                    OR completed_on IS NULL
                    OR approved_on <= completed_on),
                CHECK (completed_on IS NULL
                    OR completed_on >= planned_on)
            )
            """,
            "CREATE INDEX marine_cleanings_device_idx"
            " ON marine_cleanings(device_id, status, planned_on)",
        ),
    ),
)
