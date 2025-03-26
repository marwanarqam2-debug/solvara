"""Latest schema migrations (versions 51+), split from migrations_recent.

Append-only; schema.py concatenates early, mid, late, later, final,
recent and latest tuples in version order and contiguity is checked
on apply. New migrations are appended here, never edited in place.
"""

from __future__ import annotations

from solvara.migrations_latest_56_58 import LATEST_56_58_MIGRATIONS

from solvara.migrations_latest_53_55 import LATEST_53_55_MIGRATIONS

from solvara.migrations_latest_51_52 import LATEST_51_52_MIGRATIONS

LATEST_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    LATEST_56_58_MIGRATIONS
    + (
    LATEST_53_55_MIGRATIONS
    + (
    LATEST_51_52_MIGRATIONS
    + (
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
