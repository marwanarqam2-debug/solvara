"""Latest schema migrations (versions 51+), split from migrations_recent.

Append-only; schema.py concatenates early, mid, late, later, final,
recent and latest tuples in version order and contiguity is checked
on apply. New migrations are appended here, never edited in place.
"""

from __future__ import annotations

LATEST_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        51,
        (
            """
            CREATE TABLE ccus_capture_units (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                technology TEXT NOT NULL CHECK (technology IN
                    ('amine','membrane','calcium_looping','oxy_fuel',
                     'direct_air','solid_sorbent')),
                capacity_grams_per_day INTEGER NOT NULL
                    CHECK (capacity_grams_per_day > 0),
                capture_target_bp INTEGER NOT NULL
                    CHECK (capture_target_bp BETWEEN 5000 AND 10000),
                min_load_bp INTEGER NOT NULL
                    CHECK (min_load_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ccus_capture_units_idx" " ON ccus_capture_units(site_id, status)",
            """
            CREATE TABLE ccus_solvent_stocks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ccus_capture_units(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('amine_solvent','solid_sorbent','activated_carbon',
                     'membrane_module','catalyst')),
                capacity_grams INTEGER NOT NULL CHECK (capacity_grams > 0),
                on_hand_grams INTEGER NOT NULL DEFAULT 0
                    CHECK (on_hand_grams >= 0),
                reorder_grams INTEGER NOT NULL CHECK (reorder_grams >= 0),
                cost_cents_per_tonne INTEGER NOT NULL
                    CHECK (cost_cents_per_tonne >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (on_hand_grams <= capacity_grams),
                CHECK (reorder_grams <= capacity_grams)
            )
            """,
            "CREATE INDEX ccus_solvent_stocks_idx" " ON ccus_solvent_stocks(unit_id, status)",
            """
            CREATE TABLE ccus_solvent_moves (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                stock_id INTEGER NOT NULL REFERENCES ccus_solvent_stocks(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('receipt','consume','reclaim','dispose')),
                quantity_grams INTEGER NOT NULL CHECK (quantity_grams > 0),
                occurred_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'confirmed') = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= occurred_on)
            )
            """,
            "CREATE INDEX ccus_solvent_moves_idx"
            " ON ccus_solvent_moves(stock_id, status, occurred_on)",
            """
            CREATE TABLE ccus_capture_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ccus_capture_units(id),
                period_on TEXT NOT NULL,
                flue_grams INTEGER NOT NULL CHECK (flue_grams > 0),
                captured_grams INTEGER NOT NULL CHECK (captured_grams >= 0),
                energy_wh INTEGER NOT NULL CHECK (energy_wh >= 0),
                solvent_grams INTEGER NOT NULL CHECK (solvent_grams >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (captured_grams <= flue_grams),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_on)
            )
            """,
            "CREATE INDEX ccus_capture_records_idx"
            " ON ccus_capture_records(unit_id, status, period_on)",
            """
            CREATE TABLE ccus_storage_sites (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                geology TEXT NOT NULL CHECK (geology IN
                    ('saline_aquifer','depleted_gas','depleted_oil',
                     'basalt','coal_seam')),
                capacity_grams INTEGER NOT NULL CHECK (capacity_grams > 0),
                max_injection_grams_per_day INTEGER NOT NULL
                    CHECK (max_injection_grams_per_day > 0),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar > 0),
                permit_expires_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ccus_storage_sites_idx" " ON ccus_storage_sites(site_id, status)",
            """
            CREATE TABLE ccus_injection_wells (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                storage_id INTEGER NOT NULL REFERENCES ccus_storage_sites(id),
                name TEXT NOT NULL,
                max_rate_grams_per_day INTEGER NOT NULL
                    CHECK (max_rate_grams_per_day > 0),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar > 0),
                depth_milli_m INTEGER NOT NULL CHECK (depth_milli_m > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ccus_injection_wells_idx" " ON ccus_injection_wells(storage_id, status)",
            """
            CREATE TABLE ccus_monitoring_wells (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                storage_id INTEGER NOT NULL REFERENCES ccus_storage_sites(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('pressure','groundwater','soil_gas','temperature')),
                depth_milli_m INTEGER NOT NULL CHECK (depth_milli_m > 0),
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
            "CREATE INDEX ccus_monitoring_wells_idx"
            " ON ccus_monitoring_wells(storage_id, status)",
            """
            CREATE TABLE ccus_monitoring_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES ccus_monitoring_wells(id),
                read_on TEXT NOT NULL,
                pressure_milli_bar INTEGER NOT NULL
                    CHECK (pressure_milli_bar >= 0),
                co2_bp INTEGER NOT NULL CHECK (co2_bp BETWEEN 0 AND 10000),
                temperature_tenths_c INTEGER NOT NULL
                    CHECK (temperature_tenths_c BETWEEN -200 AND 2000),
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
                CHECK (verified_on IS NULL OR verified_on >= read_on)
            )
            """,
            "CREATE INDEX ccus_monitoring_readings_idx"
            " ON ccus_monitoring_readings(well_id, status, read_on)",
            """
            CREATE TABLE ccus_transport_routes (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER REFERENCES ccus_capture_units(id),
                storage_id INTEGER NOT NULL REFERENCES ccus_storage_sites(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('pipeline','ship','rail','truck')),
                max_consignment_grams INTEGER NOT NULL
                    CHECK (max_consignment_grams > 0),
                length_milli_km INTEGER NOT NULL CHECK (length_milli_km >= 0),
                tariff_cents_per_tonne INTEGER NOT NULL
                    CHECK (tariff_cents_per_tonne >= 0),
                loss_target_bp INTEGER NOT NULL
                    CHECK (loss_target_bp BETWEEN 0 AND 5000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ccus_transport_routes_idx"
            " ON ccus_transport_routes(storage_id, status)",
            "CREATE INDEX ccus_transport_routes_2_idx" " ON ccus_transport_routes(unit_id, status)",
            """
            CREATE TABLE ccus_shipments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                route_id INTEGER NOT NULL REFERENCES ccus_transport_routes(id),
                quantity_grams INTEGER NOT NULL CHECK (quantity_grams > 0),
                delivered_grams INTEGER
                    CHECK (delivered_grams IS NULL OR delivered_grams >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','dispatched','in_transit','delivered',
                     'rejected','cancelled')),
                shipped_on TEXT,
                delivered_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (delivered_grams IS NULL
                    OR delivered_grams <= quantity_grams),
                CHECK ((status IN ('planned','cancelled'))
                    = (shipped_on IS NULL)),
                CHECK ((status IN ('delivered','rejected'))
                    = (delivered_on IS NOT NULL)),
                CHECK ((status = 'delivered') = (delivered_grams IS NOT NULL)),
                CHECK (delivered_on IS NULL OR delivered_on >= shipped_on)
            )
            """,
            "CREATE INDEX ccus_shipments_idx" " ON ccus_shipments(route_id, status)",
            """
            CREATE TABLE ccus_injections (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES ccus_injection_wells(id),
                injected_on TEXT NOT NULL,
                quantity_grams INTEGER NOT NULL CHECK (quantity_grams > 0),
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
                CHECK (confirmed_on IS NULL OR confirmed_on >= injected_on)
            )
            """,
            "CREATE INDEX ccus_injections_idx" " ON ccus_injections(well_id, status, injected_on)",
            """
            CREATE TABLE ccus_leakage_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                storage_id INTEGER NOT NULL REFERENCES ccus_storage_sites(id),
                source TEXT NOT NULL CHECK (source IN
                    ('injection_well','monitoring_well','caprock',
                     'pipeline','unknown')),
                detected_on TEXT NOT NULL,
                estimated_grams INTEGER NOT NULL CHECK (estimated_grams > 0),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                status TEXT NOT NULL CHECK (status IN
                    ('reported','investigating','contained',
                     'remediated','closed')),
                contained_on TEXT,
                closed_by TEXT,
                closed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (contained_on IS NULL OR contained_on >= detected_on),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK (closed_on IS NULL OR closed_on >= detected_on)
            )
            """,
            "CREATE INDEX ccus_leakage_events_idx"
            " ON ccus_leakage_events(storage_id, status, detected_on)",
            """
            CREATE TABLE ccus_credits (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                kind TEXT NOT NULL CHECK (kind IN ('credit','allowance')),
                vintage_year INTEGER NOT NULL
                    CHECK (vintage_year BETWEEN 2000 AND 2100),
                quantity_grams INTEGER NOT NULL CHECK (quantity_grams > 0),
                price_cents_per_tonne INTEGER NOT NULL
                    CHECK (price_cents_per_tonne >= 0),
                issued_on TEXT NOT NULL,
                expires_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('issued','active','suspended','cancelled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (expires_on > issued_on)
            )
            """,
            "CREATE INDEX ccus_credits_idx" " ON ccus_credits(status, expires_on)",
            """
            CREATE TABLE ccus_credit_moves (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                credit_id INTEGER NOT NULL REFERENCES ccus_credits(id),
                kind TEXT NOT NULL CHECK (kind IN ('surrender','sale')),
                quantity_grams INTEGER NOT NULL CHECK (quantity_grams > 0),
                occurred_on TEXT NOT NULL,
                counterparty TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'confirmed') = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= occurred_on)
            )
            """,
            "CREATE INDEX ccus_credit_moves_idx"
            " ON ccus_credit_moves(credit_id, status, occurred_on)",
            """
            CREATE TABLE ccus_mrv_reports (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                storage_id INTEGER NOT NULL REFERENCES ccus_storage_sites(id),
                period TEXT NOT NULL CHECK (length(period) = 7),
                reported_injected_grams INTEGER NOT NULL
                    CHECK (reported_injected_grams >= 0),
                reported_leaked_grams INTEGER NOT NULL
                    CHECK (reported_leaked_grams >= 0),
                tolerance_bp INTEGER NOT NULL
                    CHECK (tolerance_bp BETWEEN 0 AND 5000),
                verifier TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK (status IN
                    ('draft','submitted','verified','rejected')),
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
            "CREATE INDEX ccus_mrv_reports_idx" " ON ccus_mrv_reports(storage_id, status, period)",
            "CREATE UNIQUE INDEX ccus_capture_records_day_idx"
            " ON ccus_capture_records(unit_id, period_on) WHERE status != 'void'",
            "CREATE UNIQUE INDEX ccus_monitoring_readings_day_idx"
            " ON ccus_monitoring_readings(well_id, read_on) WHERE status != 'void'",
            "CREATE UNIQUE INDEX ccus_injections_day_idx"
            " ON ccus_injections(well_id, injected_on)",
            "CREATE UNIQUE INDEX ccus_mrv_reports_period_idx"
            " ON ccus_mrv_reports(storage_id, period) WHERE status != 'rejected'",
        ),
    ),
    (
        52,
        (
            """
            CREATE TABLE sl_packs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                source TEXT NOT NULL CHECK (source IN
                    ('ev_fleet','stationary_storage','warranty_return',
                     'decommissioned_asset')),
                chemistry TEXT NOT NULL CHECK (chemistry IN
                    ('lfp','nmc','nca','lmo','lead_acid')),
                manufacturer TEXT NOT NULL,
                original_capacity_wh INTEGER NOT NULL
                    CHECK (original_capacity_wh > 0),
                module_count INTEGER NOT NULL CHECK (module_count > 0),
                received_on TEXT NOT NULL,
                acquisition_cost_cents INTEGER NOT NULL
                    CHECK (acquisition_cost_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('received','quarantine','testing','graded',
                     'repurposing','repurposed','rejected','recycled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX sl_packs_idx" " ON sl_packs(site_id, status, received_on)",
            """
            CREATE TABLE sl_grades (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pack_id INTEGER NOT NULL REFERENCES sl_packs(id),
                assessed_on TEXT NOT NULL,
                measured_capacity_wh INTEGER NOT NULL
                    CHECK (measured_capacity_wh >= 0),
                soh_bp INTEGER NOT NULL CHECK (soh_bp BETWEEN 0 AND 10000),
                grade TEXT NOT NULL CHECK (grade IN ('A','B','C','D','reject')),
                resistance_milliohm INTEGER NOT NULL
                    CHECK (resistance_milliohm > 0),
                cycle_count INTEGER NOT NULL CHECK (cycle_count >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= assessed_on)
            )
            """,
            "CREATE INDEX sl_grades_idx" " ON sl_grades(pack_id, status, assessed_on)",
            """
            CREATE TABLE sl_modules (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pack_id INTEGER NOT NULL REFERENCES sl_packs(id),
                position INTEGER NOT NULL CHECK (position > 0),
                nominal_wh INTEGER NOT NULL CHECK (nominal_wh > 0),
                usable_wh INTEGER NOT NULL DEFAULT 0
                    CHECK (usable_wh >= 0 AND usable_wh <= nominal_wh),
                status TEXT NOT NULL CHECK (status IN
                    ('harvested','testing','passed','failed','allocated',
                     'installed','recycled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (pack_id, position)
            )
            """,
            "CREATE INDEX sl_modules_idx" " ON sl_modules(pack_id, status)",
            """
            CREATE TABLE sl_module_tests (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES sl_modules(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('capacity','impedance','insulation','self_discharge')),
                tested_on TEXT NOT NULL,
                measured_milli INTEGER NOT NULL CHECK (measured_milli >= 0),
                limit_milli INTEGER NOT NULL CHECK (limit_milli > 0),
                result TEXT NOT NULL CHECK (result IN ('pass','fail')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= tested_on)
            )
            """,
            "CREATE INDEX sl_module_tests_idx"
            " ON sl_module_tests(module_id, kind, status, tested_on)",
            """
            CREATE TABLE sl_lines (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                process TEXT NOT NULL CHECK (process IN
                    ('disassembly','testing','reassembly','full')),
                daily_capacity_modules INTEGER NOT NULL
                    CHECK (daily_capacity_modules > 0),
                min_grade TEXT NOT NULL CHECK (min_grade IN ('A','B','C','D')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX sl_lines_idx" " ON sl_lines(site_id, status)",
            """
            CREATE TABLE sl_batches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL REFERENCES sl_lines(id),
                name TEXT NOT NULL,
                application TEXT NOT NULL CHECK (application IN
                    ('stationary_storage','backup_power','microgrid',
                     'ev_charging_buffer','telecom')),
                target_capacity_wh INTEGER NOT NULL
                    CHECK (target_capacity_wh > 0),
                min_soh_bp INTEGER NOT NULL
                    CHECK (min_soh_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','certified',
                     'cancelled')),
                created_by TEXT NOT NULL,
                certified_by TEXT,
                certified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((certified_by IS NULL) = (certified_on IS NULL)),
                CHECK ((status = 'certified') = (certified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX sl_batches_idx" " ON sl_batches(line_id, status)",
            """
            CREATE TABLE sl_batch_modules (
                id INTEGER PRIMARY KEY,
                batch_id INTEGER NOT NULL REFERENCES sl_batches(id),
                module_id INTEGER NOT NULL UNIQUE REFERENCES sl_modules(id),
                allocated_on TEXT NOT NULL,
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (batch_id, module_id)
            )
            """,
            "CREATE INDEX sl_batch_modules_idx" " ON sl_batch_modules(batch_id)",
            """
            CREATE TABLE sl_deployments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES sl_batches(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                customer TEXT NOT NULL,
                installed_on TEXT,
                contracted_capacity_wh INTEGER NOT NULL
                    CHECK (contracted_capacity_wh > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','suspended','decommissioned',
                     'returned')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status = 'planned' OR installed_on IS NOT NULL)
            )
            """,
            "CREATE INDEX sl_deployments_idx" " ON sl_deployments(batch_id, status)",
            """
            CREATE TABLE sl_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                deployment_id INTEGER NOT NULL REFERENCES sl_deployments(id),
                kind TEXT NOT NULL CHECK (kind IN ('sale','lease')),
                counterparty TEXT NOT NULL,
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                price_cents INTEGER NOT NULL CHECK (price_cents > 0),
                deposit_cents INTEGER NOT NULL CHECK (deposit_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX sl_contracts_idx" " ON sl_contracts(deployment_id, status, starts_on)",
            """
            CREATE TABLE sl_warranties (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                deployment_id INTEGER NOT NULL REFERENCES sl_deployments(id),
                provider TEXT NOT NULL,
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                coverage_bp INTEGER NOT NULL
                    CHECK (coverage_bp BETWEEN 1 AND 10000),
                capacity_floor_bp INTEGER NOT NULL
                    CHECK (capacity_floor_bp BETWEEN 1 AND 10000),
                claim_limit_cents INTEGER NOT NULL
                    CHECK (claim_limit_cents > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX sl_warranties_idx" " ON sl_warranties(deployment_id, status, ends_on)",
            """
            CREATE TABLE sl_warranty_claims (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                warranty_id INTEGER NOT NULL REFERENCES sl_warranties(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('capacity_shortfall','defect','safety')),
                claimed_on TEXT NOT NULL,
                measured_soh_bp INTEGER NOT NULL
                    CHECK (measured_soh_bp BETWEEN 0 AND 10000),
                claimed_cents INTEGER NOT NULL CHECK (claimed_cents > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('reported','under_review','approved','rejected',
                     'paid','closed')),
                created_by TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                paid_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (decided_on IS NULL OR decided_on >= claimed_on),
                CHECK (status != 'paid' OR paid_on IS NOT NULL),
                CHECK (paid_on IS NULL OR paid_on >= claimed_on)
            )
            """,
            "CREATE INDEX sl_warranty_claims_idx"
            " ON sl_warranty_claims(warranty_id, status, claimed_on)",
            """
            CREATE TABLE sl_incidents (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pack_id INTEGER REFERENCES sl_packs(id),
                deployment_id INTEGER REFERENCES sl_deployments(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('thermal','swelling','leak','short_circuit','fire',
                     'mechanical')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                detected_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('reported','investigating','contained','resolved',
                     'closed')),
                contained_on TEXT,
                closed_by TEXT,
                closed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((pack_id IS NULL) != (deployment_id IS NULL)),
                CHECK (contained_on IS NULL OR contained_on >= detected_on),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK (closed_on IS NULL OR closed_on >= detected_on)
            )
            """,
            "CREATE INDEX sl_incidents_idx" " ON sl_incidents(status, severity, detected_on)",
            """
            CREATE TABLE sl_dispositions (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pack_id INTEGER NOT NULL REFERENCES sl_packs(id),
                method TEXT NOT NULL CHECK (method IN
                    ('recycling','energy_recovery','hazardous_disposal')),
                occurred_on TEXT NOT NULL,
                mass_grams INTEGER NOT NULL CHECK (mass_grams > 0),
                recovered_bp INTEGER NOT NULL
                    CHECK (recovered_bp BETWEEN 0 AND 10000),
                proceeds_cents INTEGER NOT NULL CHECK (proceeds_cents >= 0),
                cost_cents INTEGER NOT NULL CHECK (cost_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'confirmed') = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= occurred_on)
            )
            """,
            "CREATE INDEX sl_dispositions_idx" " ON sl_dispositions(pack_id, status, occurred_on)",
            "CREATE UNIQUE INDEX sl_deployments_live_idx"
            " ON sl_deployments(batch_id)"
            " WHERE status IN ('planned','active','suspended')",
        ),
    ),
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
    (
        56,
        (
            """
            CREATE TABLE p2p_communities (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                pricing_model TEXT NOT NULL CHECK (pricing_model IN
                    ('midpoint','seller','buyer')),
                floor_price_micro INTEGER NOT NULL
                    CHECK (floor_price_micro > 0),
                ceiling_price_micro INTEGER NOT NULL
                    CHECK (ceiling_price_micro >= floor_price_micro),
                platform_fee_bp INTEGER NOT NULL
                    CHECK (platform_fee_bp BETWEEN 0 AND 2000),
                max_members INTEGER NOT NULL CHECK (max_members > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                opened_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX p2p_communities_idx" " ON p2p_communities(site_id, status)",
            """
            CREATE TABLE p2p_members (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                community_id INTEGER NOT NULL
                    REFERENCES p2p_communities(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('household','business','community')),
                role TEXT NOT NULL CHECK (role IN
                    ('prosumer','consumer','producer')),
                credit_limit_cents INTEGER NOT NULL
                    CHECK (credit_limit_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('invited','active','suspended','left')),
                joined_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX p2p_members_idx" " ON p2p_members(community_id, status)",
            "CREATE UNIQUE INDEX p2p_members_name_idx"
            " ON p2p_members(community_id, name) WHERE status != 'left'",
            """
            CREATE TABLE p2p_member_meters (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                member_id INTEGER NOT NULL REFERENCES p2p_members(id),
                name TEXT NOT NULL,
                direction TEXT NOT NULL CHECK (direction IN
                    ('import','export','bidirectional')),
                capacity_w INTEGER NOT NULL CHECK (capacity_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                installed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX p2p_member_meters_idx" " ON p2p_member_meters(member_id, status)",
            "CREATE UNIQUE INDEX p2p_member_meters_active_idx"
            " ON p2p_member_meters(member_id, direction)"
            " WHERE status = 'active'",
            """
            CREATE TABLE p2p_price_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                community_id INTEGER NOT NULL
                    REFERENCES p2p_communities(id),
                effective_on TEXT NOT NULL,
                reference_price_micro INTEGER NOT NULL
                    CHECK (reference_price_micro > 0),
                source TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (status = 'draft' OR confirmed_by IS NOT NULL)
            )
            """,
            "CREATE INDEX p2p_price_records_idx"
            " ON p2p_price_records(community_id, status, effective_on)",
            "CREATE UNIQUE INDEX p2p_price_records_day_idx"
            " ON p2p_price_records(community_id, effective_on)"
            " WHERE status IN ('confirmed','locked')",
            """
            CREATE TABLE p2p_orders (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                member_id INTEGER NOT NULL REFERENCES p2p_members(id),
                side TEXT NOT NULL CHECK (side IN ('sell','buy')),
                delivery_on TEXT NOT NULL,
                start_hour INTEGER NOT NULL
                    CHECK (start_hour BETWEEN 0 AND 23),
                end_hour INTEGER NOT NULL
                    CHECK (end_hour BETWEEN 1 AND 24),
                quantity_wh INTEGER NOT NULL CHECK (quantity_wh > 0),
                min_quantity_wh INTEGER NOT NULL
                    CHECK (min_quantity_wh > 0
                           AND min_quantity_wh <= quantity_wh),
                price_micro INTEGER NOT NULL CHECK (price_micro > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','open','filled','cancelled','expired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (end_hour > start_hour)
            )
            """,
            "CREATE INDEX p2p_orders_idx" " ON p2p_orders(member_id, side, status, delivery_on)",
            """
            CREATE TABLE p2p_trades (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                community_id INTEGER NOT NULL
                    REFERENCES p2p_communities(id),
                offer_id INTEGER NOT NULL REFERENCES p2p_orders(id),
                bid_id INTEGER NOT NULL REFERENCES p2p_orders(id),
                quantity_wh INTEGER NOT NULL CHECK (quantity_wh > 0),
                price_micro INTEGER NOT NULL CHECK (price_micro > 0),
                delivery_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('matched','delivered','cancelled')),
                delivered_wh INTEGER
                    CHECK (delivered_wh IS NULL
                           OR (delivered_wh > 0
                               AND delivered_wh <= quantity_wh)),
                delivered_by TEXT,
                delivered_on TEXT,
                cancelled_by TEXT,
                cancelled_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (offer_id != bid_id),
                CHECK ((delivered_wh IS NULL) = (delivered_by IS NULL)),
                CHECK ((delivered_by IS NULL) = (delivered_on IS NULL)),
                CHECK ((status = 'delivered') = (delivered_wh IS NOT NULL)),
                CHECK ((cancelled_by IS NULL) = (cancelled_on IS NULL)),
                CHECK ((status = 'cancelled') = (cancelled_by IS NOT NULL))
            )
            """,
            "CREATE INDEX p2p_trades_idx" " ON p2p_trades(community_id, status, delivery_on)",
            "CREATE INDEX p2p_trades_offer_idx ON p2p_trades(offer_id)",
            "CREATE INDEX p2p_trades_bid_idx ON p2p_trades(bid_id)",
            """
            CREATE TABLE p2p_settlements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                trade_id INTEGER NOT NULL REFERENCES p2p_trades(id),
                due_on TEXT NOT NULL,
                amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
                fee_cents INTEGER NOT NULL
                    CHECK (fee_cents >= 0 AND fee_cents <= amount_cents),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','issued','paid','void')),
                issued_by TEXT,
                issued_on TEXT,
                paid_by TEXT,
                paid_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((issued_by IS NULL) = (issued_on IS NULL)),
                CHECK (status IN ('draft','void') OR issued_by IS NOT NULL),
                CHECK ((paid_by IS NULL) = (paid_on IS NULL)),
                CHECK ((status = 'paid') = (paid_by IS NOT NULL))
            )
            """,
            "CREATE INDEX p2p_settlements_idx" " ON p2p_settlements(trade_id, status, due_on)",
            "CREATE UNIQUE INDEX p2p_settlements_live_idx"
            " ON p2p_settlements(trade_id) WHERE status != 'void'",
            """
            CREATE TABLE p2p_disputes (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                trade_id INTEGER NOT NULL REFERENCES p2p_trades(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('shortfall','price','metering','other')),
                claimed_cents INTEGER NOT NULL CHECK (claimed_cents > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('open','investigating','resolved','rejected')),
                raised_by TEXT NOT NULL,
                resolved_by TEXT,
                resolved_on TEXT,
                resolution_cents INTEGER
                    CHECK (resolution_cents IS NULL
                           OR (resolution_cents >= 0
                               AND resolution_cents <= claimed_cents)),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((resolved_by IS NULL) = (resolved_on IS NULL)),
                CHECK ((status IN ('resolved','rejected'))
                       = (resolved_by IS NOT NULL)),
                CHECK (status != 'rejected' OR resolution_cents = 0),
                CHECK (status != 'resolved' OR resolution_cents IS NOT NULL)
            )
            """,
            "CREATE INDEX p2p_disputes_idx" " ON p2p_disputes(trade_id, status)",
        ),
    ),
    (
        57,
        (
            """
            CREATE TABLE fpv_reservoirs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('reservoir','lake','pond','quarry','tailings_dam',
                     'irrigation')),
                surface_area_m2 INTEGER NOT NULL CHECK (surface_area_m2 > 0),
                max_coverage_bp INTEGER NOT NULL
                    CHECK (max_coverage_bp BETWEEN 1 AND 10000),
                min_level_milli_m INTEGER NOT NULL
                    CHECK (min_level_milli_m >= 0),
                max_level_milli_m INTEGER NOT NULL
                    CHECK (max_level_milli_m > 0),
                max_depth_milli_m INTEGER NOT NULL
                    CHECK (max_depth_milli_m > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (min_level_milli_m < max_level_milli_m)
            )
            """,
            "CREATE INDEX fpv_reservoirs_idx" " ON fpv_reservoirs(site_id, status)",
            """
            CREATE TABLE fpv_arrays (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                reservoir_id INTEGER NOT NULL REFERENCES fpv_reservoirs(id),
                name TEXT NOT NULL,
                module_count INTEGER NOT NULL CHECK (module_count > 0),
                module_rated_w INTEGER NOT NULL CHECK (module_rated_w > 0),
                float_count INTEGER NOT NULL CHECK (float_count > 0),
                footprint_m2 INTEGER NOT NULL CHECK (footprint_m2 > 0),
                tilt_tenths_deg INTEGER NOT NULL
                    CHECK (tilt_tenths_deg BETWEEN 0 AND 600),
                azimuth_deg INTEGER NOT NULL
                    CHECK (azimuth_deg BETWEEN 0 AND 359),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX fpv_arrays_idx" " ON fpv_arrays(reservoir_id, status)",
            """
            CREATE TABLE fpv_moorings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                array_id INTEGER NOT NULL REFERENCES fpv_arrays(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('anchor_line','elastic_line','pile','shore_line')),
                anchor_type TEXT NOT NULL CHECK (anchor_type IN
                    ('deadweight','screw','drag_embedment','pile','shore')),
                rated_load_milli_kn INTEGER NOT NULL
                    CHECK (rated_load_milli_kn > 0),
                line_length_milli_m INTEGER NOT NULL
                    CHECK (line_length_milli_m > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX fpv_moorings_idx ON fpv_moorings(array_id, status)",
            """
            CREATE TABLE fpv_inverters (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                array_id INTEGER NOT NULL REFERENCES fpv_arrays(id),
                name TEXT NOT NULL,
                rated_power_w INTEGER NOT NULL CHECK (rated_power_w > 0),
                max_dc_voltage_v INTEGER NOT NULL
                    CHECK (max_dc_voltage_v > 0),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 5000 AND 10000),
                platform TEXT NOT NULL CHECK (platform IN
                    ('central_float','string_float','shore')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX fpv_inverters_idx" " ON fpv_inverters(array_id, status)",
            """
            CREATE TABLE fpv_water_levels (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                reservoir_id INTEGER NOT NULL REFERENCES fpv_reservoirs(id),
                recorded_on TEXT NOT NULL,
                level_milli_m INTEGER NOT NULL CHECK (level_milli_m >= 0),
                temperature_tenths_c INTEGER NOT NULL
                    CHECK (temperature_tenths_c BETWEEN -100 AND 600),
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
            "CREATE INDEX fpv_water_levels_idx"
            " ON fpv_water_levels(reservoir_id, status, recorded_on)",
            "CREATE UNIQUE INDEX fpv_water_levels_day_idx"
            " ON fpv_water_levels(reservoir_id, recorded_on)"
            " WHERE status != 'void'",
            """
            CREATE TABLE fpv_biofouling (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                array_id INTEGER NOT NULL REFERENCES fpv_arrays(id),
                observed_on TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('algae','biofilm','mussels','weed','debris')),
                coverage_bp INTEGER NOT NULL
                    CHECK (coverage_bp BETWEEN 1 AND 10000),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                status TEXT NOT NULL CHECK (status IN
                    ('reported','investigating','cleaning','cleared',
                     'closed')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK (closed_on IS NULL OR closed_on >= observed_on)
            )
            """,
            "CREATE INDEX fpv_biofouling_idx" " ON fpv_biofouling(array_id, status, observed_on)",
            """
            CREATE TABLE fpv_boats (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                reservoir_id INTEGER NOT NULL REFERENCES fpv_reservoirs(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('workboat','catamaran','barge','rib')),
                crew_capacity INTEGER NOT NULL CHECK (crew_capacity > 0),
                max_wave_tenths_m INTEGER NOT NULL
                    CHECK (max_wave_tenths_m >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX fpv_boats_idx ON fpv_boats(reservoir_id, status)",
            """
            CREATE TABLE fpv_boat_trips (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                boat_id INTEGER NOT NULL REFERENCES fpv_boats(id),
                array_id INTEGER REFERENCES fpv_arrays(id),
                biofouling_id INTEGER REFERENCES fpv_biofouling(id),
                purpose TEXT NOT NULL CHECK (purpose IN
                    ('inspection','cleaning','repair','survey')),
                trip_on TEXT NOT NULL,
                crew_count INTEGER NOT NULL CHECK (crew_count > 0),
                wave_tenths_m INTEGER NOT NULL CHECK (wave_tenths_m >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (biofouling_id IS NULL OR array_id IS NOT NULL),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK (completed_on IS NULL OR completed_on >= trip_on)
            )
            """,
            "CREATE INDEX fpv_boat_trips_boat_idx" " ON fpv_boat_trips(boat_id, status, trip_on)",
            "CREATE INDEX fpv_boat_trips_array_idx" " ON fpv_boat_trips(array_id, status, trip_on)",
            """
            CREATE TABLE fpv_mooring_inspections (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                mooring_id INTEGER NOT NULL REFERENCES fpv_moorings(id),
                inspected_on TEXT NOT NULL,
                tension_milli_kn INTEGER NOT NULL
                    CHECK (tension_milli_kn >= 0),
                wear_bp INTEGER NOT NULL CHECK (wear_bp BETWEEN 0 AND 10000),
                result TEXT NOT NULL CHECK (result IN ('pass','fail')),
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
            "CREATE INDEX fpv_mooring_inspections_idx"
            " ON fpv_mooring_inspections(mooring_id, status, inspected_on)",
            """
            CREATE TABLE fpv_generation (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                array_id INTEGER NOT NULL REFERENCES fpv_arrays(id),
                period_on TEXT NOT NULL,
                generated_wh INTEGER NOT NULL CHECK (generated_wh >= 0),
                exported_wh INTEGER NOT NULL CHECK (exported_wh >= 0),
                irradiation_wh_m2 INTEGER NOT NULL
                    CHECK (irradiation_wh_m2 >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (exported_wh <= generated_wh),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_on)
            )
            """,
            "CREATE INDEX fpv_generation_idx" " ON fpv_generation(array_id, status, period_on)",
            "CREATE UNIQUE INDEX fpv_generation_day_idx" " ON fpv_generation(array_id, period_on)",
        ),
    ),
    (
        58,
        (
            """
            CREATE TABLE des_plants (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('seawater_ro','brackish_ro','thermal_med',
                     'thermal_msf','electrodialysis')),
                feed_source TEXT NOT NULL CHECK (feed_source IN
                    ('sea','estuary','borehole','river','wastewater')),
                design_capacity_m3_day INTEGER NOT NULL
                    CHECK (design_capacity_m3_day > 0),
                recovery_target_bp INTEGER NOT NULL
                    CHECK (recovery_target_bp BETWEEN 1 AND 9500),
                sec_target_milli_kwh_m3 INTEGER NOT NULL
                    CHECK (sec_target_milli_kwh_m3 > 0),
                max_brine_salinity_mg_l INTEGER NOT NULL
                    CHECK (max_brine_salinity_mg_l > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX des_plants_idx ON des_plants(site_id, status)",
            """
            CREATE TABLE des_trains (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('ro','nf','med','msf','edr')),
                capacity_m3_day INTEGER NOT NULL
                    CHECK (capacity_m3_day > 0),
                vessel_count INTEGER NOT NULL CHECK (vessel_count > 0),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX des_trains_idx ON des_trains(plant_id, status)",
            """
            CREATE TABLE des_membranes (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                train_id INTEGER NOT NULL REFERENCES des_trains(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('spiral_wound','hollow_fiber','plate_frame',
                     'tubular')),
                element_count INTEGER NOT NULL CHECK (element_count > 0),
                area_milli_m2 INTEGER NOT NULL CHECK (area_milli_m2 > 0),
                installed_on TEXT NOT NULL,
                design_life_months INTEGER NOT NULL
                    CHECK (design_life_months > 0),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX des_membranes_idx ON des_membranes(train_id, status)",
            """
            CREATE TABLE des_cleanings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                membrane_id INTEGER NOT NULL REFERENCES des_membranes(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('cip','backwash','chemical','flush')),
                planned_on TEXT NOT NULL,
                chemical TEXT NOT NULL DEFAULT '',
                flux_recovery_bp INTEGER
                    CHECK (flux_recovery_bp IS NULL
                           OR flux_recovery_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK (completed_on IS NULL OR completed_on >= planned_on),
                CHECK (flux_recovery_bp IS NULL OR status = 'completed')
            )
            """,
            "CREATE INDEX des_cleanings_idx" " ON des_cleanings(membrane_id, status, planned_on)",
            """
            CREATE TABLE des_intakes (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('open_ocean','subsurface','beach_well','estuary',
                     'riverside')),
                max_flow_m3_day INTEGER NOT NULL
                    CHECK (max_flow_m3_day > 0),
                screen_tenths_mm INTEGER NOT NULL
                    CHECK (screen_tenths_mm > 0),
                depth_milli_m INTEGER NOT NULL CHECK (depth_milli_m >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX des_intakes_idx ON des_intakes(plant_id, status)",
            """
            CREATE TABLE des_outfalls (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('diffuser','single_port','channel',
                     'evaporation_pond','deep_well')),
                max_brine_m3_day INTEGER NOT NULL
                    CHECK (max_brine_m3_day > 0),
                diffuser_ports INTEGER NOT NULL
                    CHECK (diffuser_ports >= 0),
                min_dilution_tenths INTEGER NOT NULL
                    CHECK (min_dilution_tenths > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (kind != 'diffuser' OR diffuser_ports > 0)
            )
            """,
            "CREATE INDEX des_outfalls_idx ON des_outfalls(plant_id, status)",
            """
            CREATE TABLE des_brine (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                outfall_id INTEGER NOT NULL REFERENCES des_outfalls(id),
                disposed_on TEXT NOT NULL,
                volume_milli_m3 INTEGER NOT NULL
                    CHECK (volume_milli_m3 > 0),
                salinity_mg_l INTEGER NOT NULL CHECK (salinity_mg_l >= 0),
                temperature_tenths_c INTEGER NOT NULL
                    CHECK (temperature_tenths_c BETWEEN -100 AND 600),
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
                CHECK (verified_on IS NULL OR verified_on >= disposed_on)
            )
            """,
            "CREATE INDEX des_brine_idx" " ON des_brine(plant_id, status, disposed_on)",
            "CREATE INDEX des_brine_outfall_idx" " ON des_brine(outfall_id, status, disposed_on)",
            """
            CREATE TABLE des_tanks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('product','permeate','feed','brine')),
                capacity_milli_m3 INTEGER NOT NULL
                    CHECK (capacity_milli_m3 > 0),
                level_milli_m3 INTEGER NOT NULL DEFAULT 0
                    CHECK (level_milli_m3 >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (level_milli_m3 <= capacity_milli_m3)
            )
            """,
            "CREATE INDEX des_tanks_idx ON des_tanks(plant_id, status)",
            """
            CREATE TABLE des_tank_moves (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                tank_id INTEGER NOT NULL REFERENCES des_tanks(id),
                kind TEXT NOT NULL CHECK (kind IN ('fill','draw')),
                quantity_milli_m3 INTEGER NOT NULL
                    CHECK (quantity_milli_m3 > 0),
                occurred_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'confirmed')
                    = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= occurred_on)
            )
            """,
            "CREATE INDEX des_tank_moves_idx" " ON des_tank_moves(tank_id, status, occurred_on)",
            """
            CREATE TABLE des_energy_links (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                name TEXT NOT NULL,
                source TEXT NOT NULL CHECK (source IN
                    ('solar_pv','wind','csp','battery','grid','hybrid')),
                contracted_power_w INTEGER NOT NULL
                    CHECK (contracted_power_w > 0),
                max_daily_energy_wh INTEGER NOT NULL
                    CHECK (max_daily_energy_wh > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (max_daily_energy_wh <= contracted_power_w * 24)
            )
            """,
            "CREATE INDEX des_energy_links_idx" " ON des_energy_links(plant_id, status)",
            """
            CREATE TABLE des_production (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                train_id INTEGER REFERENCES des_trains(id),
                energy_link_id INTEGER REFERENCES des_energy_links(id),
                period_on TEXT NOT NULL,
                feed_milli_m3 INTEGER NOT NULL CHECK (feed_milli_m3 > 0),
                permeate_milli_m3 INTEGER NOT NULL
                    CHECK (permeate_milli_m3 > 0),
                brine_milli_m3 INTEGER NOT NULL
                    CHECK (brine_milli_m3 >= 0),
                energy_wh INTEGER NOT NULL CHECK (energy_wh >= 0),
                renewable_wh INTEGER NOT NULL CHECK (renewable_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (permeate_milli_m3 + brine_milli_m3
                    <= feed_milli_m3),
                CHECK (renewable_wh <= energy_wh),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_on)
            )
            """,
            "CREATE INDEX des_production_idx" " ON des_production(plant_id, status, period_on)",
            "CREATE UNIQUE INDEX des_production_train_day_idx"
            " ON des_production(train_id, period_on)"
            " WHERE train_id IS NOT NULL",
            "CREATE UNIQUE INDEX des_production_plant_day_idx"
            " ON des_production(plant_id, period_on)"
            " WHERE train_id IS NULL",
            """
            CREATE TABLE des_quality (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                point TEXT NOT NULL CHECK (point IN
                    ('feed','permeate','product','brine','distribution')),
                sampled_on TEXT NOT NULL,
                tds_mg_l INTEGER NOT NULL CHECK (tds_mg_l >= 0),
                ph_tenths INTEGER NOT NULL
                    CHECK (ph_tenths BETWEEN 0 AND 140),
                turbidity_milli_ntu INTEGER NOT NULL
                    CHECK (turbidity_milli_ntu >= 0),
                chlorine_milli_mg_l INTEGER NOT NULL
                    CHECK (chlorine_milli_mg_l >= 0),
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
            "CREATE INDEX des_quality_idx" " ON des_quality(plant_id, status, sampled_on)",
            """
            CREATE TABLE des_offtakes (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                buyer TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('municipal','industrial','agricultural','mining',
                     'utility')),
                contracted_m3_day INTEGER NOT NULL
                    CHECK (contracted_m3_day > 0),
                price_cents_per_m3 INTEGER NOT NULL
                    CHECK (price_cents_per_m3 >= 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired',
                     'terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX des_offtakes_idx ON des_offtakes(plant_id, status)",
            """
            CREATE TABLE des_deliveries (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                offtake_id INTEGER NOT NULL REFERENCES des_offtakes(id),
                delivered_on TEXT NOT NULL,
                volume_milli_m3 INTEGER NOT NULL
                    CHECK (volume_milli_m3 > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'confirmed')
                    = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL
                    OR confirmed_on >= delivered_on)
            )
            """,
            "CREATE INDEX des_deliveries_idx"
            " ON des_deliveries(offtake_id, status, delivered_on)",
        ),
    ),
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
            "CREATE INDEX dlr_lines_idx"
            " ON dlr_lines(site_id, status)",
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
            "CREATE INDEX dlr_sensors_idx"
            " ON dlr_sensors(line_id, status, kind)",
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
            "CREATE INDEX dlr_assessments_idx"
            " ON dlr_assessments(line_id, status, assessed_on)",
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
            "CREATE INDEX dlr_bookings_idx"
            " ON dlr_bookings(line_id, status, starts_on)",
        ),
    ),
)
