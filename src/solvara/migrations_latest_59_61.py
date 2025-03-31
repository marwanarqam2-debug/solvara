"""Schema migrations (versions 59-61), split from ``migrations_latest``.

Append-only and verbatim: ``migrations_latest`` concatenates the split
modules in version order; shipped migrations are never
edited in place.
"""

from __future__ import annotations

LATEST_59_61_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        59,
        (
            """
            CREATE TABLE gh_wells (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('production','reinjection','observation')),
                depth_milli_m INTEGER NOT NULL CHECK (depth_milli_m > 0),
                wellhead_temp_tenths_c INTEGER NOT NULL
                    CHECK (wellhead_temp_tenths_c BETWEEN 0 AND 2500),
                design_return_tenths_c INTEGER NOT NULL
                    CHECK (design_return_tenths_c BETWEEN 0 AND 2500),
                max_flow_milli_kg_s INTEGER NOT NULL
                    CHECK (max_flow_milli_kg_s > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (design_return_tenths_c < wellhead_temp_tenths_c)
            )
            """,
            "CREATE INDEX gh_wells_idx ON gh_wells(site_id, status, kind)",
            """
            CREATE TABLE gh_exchangers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES gh_wells(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('plate','shell_tube','spiral','downhole')),
                rated_thermal_w INTEGER NOT NULL CHECK (rated_thermal_w > 0),
                primary_in_tenths_c INTEGER NOT NULL
                    CHECK (primary_in_tenths_c BETWEEN 0 AND 2500),
                primary_out_tenths_c INTEGER NOT NULL
                    CHECK (primary_out_tenths_c BETWEEN 0 AND 2500),
                secondary_in_tenths_c INTEGER NOT NULL
                    CHECK (secondary_in_tenths_c BETWEEN 0 AND 2500),
                secondary_out_tenths_c INTEGER NOT NULL
                    CHECK (secondary_out_tenths_c BETWEEN 0 AND 2500),
                approach_tenths_c INTEGER NOT NULL
                    CHECK (approach_tenths_c > 0),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 5000 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (primary_out_tenths_c < primary_in_tenths_c),
                CHECK (secondary_in_tenths_c < secondary_out_tenths_c),
                CHECK (primary_in_tenths_c - secondary_out_tenths_c
                    >= approach_tenths_c),
                CHECK (primary_out_tenths_c - secondary_in_tenths_c
                    >= approach_tenths_c)
            )
            """,
            "CREATE INDEX gh_exchangers_idx ON gh_exchangers(well_id, status)",
            """
            CREATE TABLE gh_loads (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                exchanger_id INTEGER NOT NULL REFERENCES gh_exchangers(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('greenhouse','aquaculture','bathing',
                     'district_heating','process','snow_melting')),
                cascade_order INTEGER NOT NULL
                    CHECK (cascade_order BETWEEN 1 AND 20),
                design_supply_tenths_c INTEGER NOT NULL
                    CHECK (design_supply_tenths_c BETWEEN 0 AND 2500),
                design_return_tenths_c INTEGER NOT NULL
                    CHECK (design_return_tenths_c BETWEEN 0 AND 2500),
                min_supply_tenths_c INTEGER NOT NULL
                    CHECK (min_supply_tenths_c BETWEEN 0 AND 2500),
                peak_thermal_w INTEGER NOT NULL CHECK (peak_thermal_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (design_return_tenths_c < design_supply_tenths_c),
                CHECK (min_supply_tenths_c <= design_supply_tenths_c)
            )
            """,
            "CREATE INDEX gh_loads_idx" " ON gh_loads(exchanger_id, status, cascade_order)",
            "CREATE UNIQUE INDEX gh_loads_order_idx"
            " ON gh_loads(exchanger_id, cascade_order)"
            " WHERE status != 'retired'",
            """
            CREATE TABLE gh_cascade_links (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                upstream_load_id INTEGER NOT NULL REFERENCES gh_loads(id),
                downstream_load_id INTEGER NOT NULL REFERENCES gh_loads(id),
                transfer_temp_tenths_c INTEGER NOT NULL
                    CHECK (transfer_temp_tenths_c BETWEEN 0 AND 2500),
                max_flow_milli_kg_s INTEGER NOT NULL
                    CHECK (max_flow_milli_kg_s > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (upstream_load_id != downstream_load_id)
            )
            """,
            "CREATE INDEX gh_cascade_up_idx" " ON gh_cascade_links(upstream_load_id, status)",
            "CREATE INDEX gh_cascade_down_idx" " ON gh_cascade_links(downstream_load_id, status)",
            """
            CREATE TABLE gh_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                load_id INTEGER NOT NULL REFERENCES gh_loads(id),
                customer TEXT NOT NULL,
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                contracted_thermal_w INTEGER NOT NULL
                    CHECK (contracted_thermal_w > 0),
                price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kwh > 0),
                min_take_bp INTEGER NOT NULL
                    CHECK (min_take_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX gh_contracts_idx" " ON gh_contracts(load_id, status, starts_on)",
            """
            CREATE TABLE gh_deliveries (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL REFERENCES gh_contracts(id),
                period_on TEXT NOT NULL,
                heat_wh INTEGER NOT NULL CHECK (heat_wh >= 0),
                supply_tenths_c INTEGER NOT NULL
                    CHECK (supply_tenths_c BETWEEN 0 AND 2500),
                return_tenths_c INTEGER NOT NULL
                    CHECK (return_tenths_c BETWEEN 0 AND 2500),
                flow_milli_kg_s INTEGER NOT NULL
                    CHECK (flow_milli_kg_s >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (return_tenths_c < supply_tenths_c),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_on)
            )
            """,
            "CREATE INDEX gh_deliveries_idx" " ON gh_deliveries(contract_id, status, period_on)",
            "CREATE UNIQUE INDEX gh_deliveries_day_idx" " ON gh_deliveries(contract_id, period_on)",
            """
            CREATE TABLE gh_reinjections (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES gh_wells(id),
                source_well_id INTEGER NOT NULL REFERENCES gh_wells(id),
                recorded_on TEXT NOT NULL,
                volume_milli_m3 INTEGER NOT NULL CHECK (volume_milli_m3 > 0),
                temp_tenths_c INTEGER NOT NULL
                    CHECK (temp_tenths_c BETWEEN 0 AND 2500),
                pressure_milli_bar INTEGER NOT NULL
                    CHECK (pressure_milli_bar >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (well_id != source_well_id),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= recorded_on)
            )
            """,
            "CREATE INDEX gh_reinjections_idx" " ON gh_reinjections(well_id, status, recorded_on)",
            "CREATE UNIQUE INDEX gh_reinjections_day_idx"
            " ON gh_reinjections(well_id, recorded_on)"
            " WHERE status != 'void'",
            """
            CREATE TABLE gh_scaling_samples (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES gh_wells(id),
                exchanger_id INTEGER REFERENCES gh_exchangers(id),
                sampled_on TEXT NOT NULL,
                silica_milli_mg_l INTEGER NOT NULL
                    CHECK (silica_milli_mg_l >= 0),
                calcium_milli_mg_l INTEGER NOT NULL
                    CHECK (calcium_milli_mg_l >= 0),
                alkalinity_milli_mg_l INTEGER NOT NULL
                    CHECK (alkalinity_milli_mg_l >= 0),
                ph_tenths INTEGER NOT NULL CHECK (ph_tenths BETWEEN 0 AND 140),
                scaling_index_milli INTEGER NOT NULL
                    CHECK (scaling_index_milli BETWEEN -3000 AND 3000),
                inhibitor_dose_milli_mg_l INTEGER NOT NULL
                    CHECK (inhibitor_dose_milli_mg_l >= 0),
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
            "CREATE INDEX gh_scaling_idx" " ON gh_scaling_samples(well_id, status, sampled_on)",
            "CREATE UNIQUE INDEX gh_scaling_day_idx"
            " ON gh_scaling_samples(well_id, sampled_on)"
            " WHERE status != 'void'",
        ),
    ),
    (
        60,
        (
            """
            CREATE TABLE wr_blades (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 3),
                serial TEXT NOT NULL,
                model TEXT NOT NULL,
                length_milli_m INTEGER NOT NULL CHECK (length_milli_m > 0),
                root_diameter_milli_m INTEGER NOT NULL
                    CHECK (root_diameter_milli_m > 0),
                mass_kg INTEGER NOT NULL CHECK (mass_kg > 0),
                design_life_years INTEGER NOT NULL
                    CHECK (design_life_years BETWEEN 1 AND 60),
                installed_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (root_diameter_milli_m < length_milli_m)
            )
            """,
            "CREATE INDEX wr_blades_asset_idx ON wr_blades(asset_id, status)",
            "CREATE UNIQUE INDEX wr_blades_position_idx"
            " ON wr_blades(asset_id, position) WHERE status != 'retired'",
            """
            CREATE TABLE wr_inspections (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                blade_id INTEGER NOT NULL REFERENCES wr_blades(id),
                method TEXT NOT NULL CHECK (method IN
                    ('drone','rope','platform','ground','internal')),
                inspected_on TEXT NOT NULL,
                inspector TEXT NOT NULL,
                coverage_bp INTEGER NOT NULL
                    CHECK (coverage_bp BETWEEN 1 AND 10000),
                findings_count INTEGER NOT NULL CHECK (findings_count >= 0),
                wind_tenths_ms INTEGER NOT NULL CHECK (wind_tenths_ms >= 0),
                crew_count INTEGER NOT NULL CHECK (crew_count > 0),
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
                CHECK (verified_on IS NULL OR verified_on >= inspected_on)
            )
            """,
            "CREATE INDEX wr_inspections_idx" " ON wr_inspections(blade_id, status, inspected_on)",
            """
            CREATE TABLE wr_damage (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                blade_id INTEGER NOT NULL REFERENCES wr_blades(id),
                inspection_id INTEGER REFERENCES wr_inspections(id),
                damage_class TEXT NOT NULL CHECK (damage_class IN
                    ('leading_edge_erosion','crack','delamination',
                     'lightning','gelcoat','bond_line','root_insert',
                     'tip','surface','trailing_edge')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','moderate','major','critical')),
                radial_milli_m INTEGER NOT NULL CHECK (radial_milli_m >= 0),
                length_milli_m INTEGER NOT NULL CHECK (length_milli_m > 0),
                width_milli_m INTEGER NOT NULL CHECK (width_milli_m > 0),
                reported_on TEXT NOT NULL,
                due_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('reported','assessed','planned','repaired',
                     'deferred','closed')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (due_on >= reported_on),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK (closed_on IS NULL OR closed_on >= reported_on)
            )
            """,
            "CREATE INDEX wr_damage_idx" " ON wr_damage(blade_id, status, severity, due_on)",
            """
            CREATE TABLE wr_campaigns (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('repair','leading_edge','life_extension','mixed')),
                contractor TEXT NOT NULL,
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                budget_cents INTEGER NOT NULL CHECK (budget_cents > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','approved','in_progress','completed',
                     'cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on >= starts_on),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL))
            )
            """,
            "CREATE INDEX wr_campaigns_idx ON wr_campaigns(site_id, status)",
            """
            CREATE TABLE wr_repair_jobs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                campaign_id INTEGER NOT NULL REFERENCES wr_campaigns(id),
                damage_id INTEGER NOT NULL REFERENCES wr_damage(id),
                technique TEXT NOT NULL CHECK (technique IN
                    ('scarf_patch','laminate_patch','lep_shell',
                     'tip_rebuild','lightning_repair','gelcoat',
                     'structural','bond_repair')),
                planned_start_on TEXT NOT NULL,
                planned_end_on TEXT NOT NULL,
                estimated_cents INTEGER NOT NULL
                    CHECK (estimated_cents >= 0),
                actual_cents INTEGER CHECK (actual_cents >= 0),
                downtime_tenths_h INTEGER NOT NULL DEFAULT 0
                    CHECK (downtime_tenths_h >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (planned_end_on >= planned_start_on),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK ((status = 'completed') = (actual_cents IS NOT NULL)),
                CHECK (completed_on IS NULL
                    OR completed_on >= planned_start_on)
            )
            """,
            "CREATE INDEX wr_repair_jobs_campaign_idx" " ON wr_repair_jobs(campaign_id, status)",
            "CREATE INDEX wr_repair_jobs_damage_idx" " ON wr_repair_jobs(damage_id, status)",
            """
            CREATE TABLE wr_lep (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                blade_id INTEGER NOT NULL REFERENCES wr_blades(id),
                product TEXT NOT NULL CHECK (product IN
                    ('tape','coating','shell','paint','film')),
                applied_on TEXT NOT NULL,
                coverage_milli_m INTEGER NOT NULL
                    CHECK (coverage_milli_m > 0),
                thickness_milli_mm INTEGER NOT NULL
                    CHECK (thickness_milli_mm > 0),
                warranty_months INTEGER NOT NULL
                    CHECK (warranty_months BETWEEN 0 AND 240),
                status TEXT NOT NULL CHECK (status IN
                    ('applied','verified','removed','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK (status != 'verified' OR verified_by IS NOT NULL),
                CHECK (verified_on IS NULL OR verified_on >= applied_on)
            )
            """,
            "CREATE INDEX wr_lep_idx ON wr_lep(blade_id, status, applied_on)",
            """
            CREATE TABLE wr_life_assessments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                blade_id INTEGER NOT NULL REFERENCES wr_blades(id),
                assessed_on TEXT NOT NULL,
                method TEXT NOT NULL CHECK (method IN
                    ('load_analysis','inspection_review','aeroelastic',
                     'combined')),
                remaining_tenths_years INTEGER NOT NULL
                    CHECK (remaining_tenths_years >= 0),
                extension_tenths_years INTEGER NOT NULL
                    CHECK (extension_tenths_years >= 0),
                confidence_bp INTEGER NOT NULL
                    CHECK (confidence_bp BETWEEN 1 AND 10000),
                recommendation TEXT NOT NULL CHECK (recommendation IN
                    ('extend','monitor','repair','retire','repower')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status IN ('confirmed','locked'))
                    = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= assessed_on),
                CHECK (extension_tenths_years
                    <= remaining_tenths_years),
                CHECK ((recommendation = 'extend')
                    = (extension_tenths_years > 0))
            )
            """,
            "CREATE INDEX wr_life_idx" " ON wr_life_assessments(blade_id, status, assessed_on)",
            """
            CREATE TABLE wr_warranties (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                blade_id INTEGER NOT NULL REFERENCES wr_blades(id),
                provider TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('blade','leading_edge','repair','full_service')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                limit_cents INTEGER NOT NULL CHECK (limit_cents > 0),
                deductible_cents INTEGER NOT NULL
                    CHECK (deductible_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK (deductible_cents < limit_cents)
            )
            """,
            "CREATE INDEX wr_warranties_idx" " ON wr_warranties(blade_id, kind, status)",
            """
            CREATE TABLE wr_warranty_claims (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                warranty_id INTEGER NOT NULL REFERENCES wr_warranties(id),
                damage_id INTEGER REFERENCES wr_damage(id),
                claimed_cents INTEGER NOT NULL CHECK (claimed_cents > 0),
                approved_cents INTEGER CHECK (approved_cents >= 0),
                settled_cents INTEGER CHECK (settled_cents >= 0),
                reported_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('reported','submitted','approved','rejected',
                     'settled','withdrawn')),
                created_by TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (decided_on IS NULL OR decided_on >= reported_on),
                CHECK (approved_cents IS NULL
                    OR approved_cents <= claimed_cents),
                CHECK (settled_cents IS NULL
                    OR settled_cents <= approved_cents),
                CHECK ((status IN ('approved','rejected','settled'))
                    = (decided_by IS NOT NULL)),
                CHECK ((status = 'settled')
                    = (settled_cents IS NOT NULL))
            )
            """,
            "CREATE INDEX wr_claims_idx" " ON wr_warranty_claims(warranty_id, status)",
        ),
    ),
    (
        61,
        (
            """
            CREATE TABLE bf_enclosures (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                name TEXT NOT NULL,
                chemistry TEXT NOT NULL CHECK (chemistry IN
                    ('lfp','nmc','nca','lto','sodium_ion')),
                rack_count INTEGER NOT NULL CHECK (rack_count > 0),
                capacity_wh INTEGER NOT NULL CHECK (capacity_wh > 0),
                separation_milli_m INTEGER NOT NULL
                    CHECK (separation_milli_m >= 0),
                fire_rating_minutes INTEGER NOT NULL
                    CHECK (fire_rating_minutes BETWEEN 0 AND 240),
                commissioned_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX bf_enclosures_idx ON bf_enclosures(asset_id, status)",
            """
            CREATE TABLE bf_suppression (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                enclosure_id INTEGER NOT NULL REFERENCES bf_enclosures(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('clean_agent','aerosol','water_mist','co2',
                     'dry_chemical')),
                agent_grams INTEGER NOT NULL CHECK (agent_grams > 0),
                coverage_bp INTEGER NOT NULL
                    CHECK (coverage_bp BETWEEN 1 AND 10000),
                discharge_seconds INTEGER NOT NULL
                    CHECK (discharge_seconds > 0),
                installed_on TEXT NOT NULL,
                last_test_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (last_test_on >= installed_on)
            )
            """,
            "CREATE INDEX bf_suppression_idx" " ON bf_suppression(enclosure_id, kind, status)",
            """
            CREATE TABLE bf_thermal_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                enclosure_id INTEGER NOT NULL REFERENCES bf_enclosures(id),
                source TEXT NOT NULL CHECK (source IN
                    ('cell_sensor','bms','thermal_camera','gas_sensor',
                     'manual')),
                detected_on TEXT NOT NULL,
                rack_ref TEXT NOT NULL,
                peak_temp_tenths_c INTEGER NOT NULL
                    CHECK (peak_temp_tenths_c BETWEEN -400 AND 4000),
                rise_tenths_c_min INTEGER NOT NULL
                    CHECK (rise_tenths_c_min >= 0),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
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
                CHECK (verified_on IS NULL OR verified_on >= detected_on)
            )
            """,
            "CREATE INDEX bf_thermal_idx"
            " ON bf_thermal_events(enclosure_id, status, detected_on)",
            """
            CREATE TABLE bf_gas_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                enclosure_id INTEGER NOT NULL REFERENCES bf_enclosures(id),
                gas TEXT NOT NULL CHECK (gas IN
                    ('hydrogen','carbon_monoxide','hydrogen_fluoride',
                     'voc','methane')),
                sensor TEXT NOT NULL,
                sampled_on TEXT NOT NULL,
                concentration_ppm INTEGER NOT NULL
                    CHECK (concentration_ppm >= 0),
                threshold_ppm INTEGER NOT NULL CHECK (threshold_ppm > 0),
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
            "CREATE INDEX bf_gas_idx" " ON bf_gas_readings(enclosure_id, gas, status, sampled_on)",
            """
            CREATE TABLE bf_drills (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                enclosure_id INTEGER NOT NULL REFERENCES bf_enclosures(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('evacuation','suppression','isolation','thermal')),
                scheduled_on TEXT NOT NULL,
                participants INTEGER NOT NULL CHECK (participants > 0),
                duration_minutes INTEGER NOT NULL
                    CHECK (duration_minutes > 0),
                evacuation_seconds INTEGER NOT NULL
                    CHECK (evacuation_seconds >= 0),
                outcome TEXT NOT NULL CHECK (outcome IN
                    ('pass','partial','fail')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed') = (completed_by IS NOT NULL)),
                CHECK (completed_on IS NULL
                    OR completed_on >= scheduled_on),
                CHECK (kind != 'evacuation' OR evacuation_seconds > 0)
            )
            """,
            "CREATE INDEX bf_drills_idx ON bf_drills(enclosure_id, status, scheduled_on)",
            """
            CREATE TABLE bf_incidents (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                enclosure_id INTEGER NOT NULL REFERENCES bf_enclosures(id),
                thermal_event_id INTEGER REFERENCES bf_thermal_events(id),
                occurred_on TEXT NOT NULL,
                cause TEXT NOT NULL CHECK (cause IN
                    ('cell_failure','cooling_failure','electrical',
                     'external','maintenance','unknown')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                damage_cents INTEGER NOT NULL CHECK (damage_cents >= 0),
                downtime_tenths_h INTEGER NOT NULL
                    CHECK (downtime_tenths_h >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('reported','investigating','closed')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK (closed_on IS NULL OR closed_on >= occurred_on)
            )
            """,
            "CREATE INDEX bf_incidents_idx" " ON bf_incidents(enclosure_id, status, occurred_on)",
            """
            CREATE TABLE bf_insurance_inspections (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                enclosure_id INTEGER NOT NULL REFERENCES bf_enclosures(id),
                insurer TEXT NOT NULL,
                inspected_on TEXT NOT NULL,
                score_bp INTEGER NOT NULL
                    CHECK (score_bp BETWEEN 0 AND 10000),
                findings_count INTEGER NOT NULL
                    CHECK (findings_count >= 0),
                critical_count INTEGER NOT NULL
                    CHECK (critical_count >= 0),
                premium_cents INTEGER NOT NULL CHECK (premium_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (critical_count <= findings_count),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= inspected_on)
            )
            """,
            "CREATE INDEX bf_insurance_idx"
            " ON bf_insurance_inspections(enclosure_id, status, inspected_on)",
        ),
    ),
)
