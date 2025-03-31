"""Schema migrations (versions 46-48), split from ``migrations_recent``.

Append-only and verbatim: ``migrations_recent`` concatenates the split
modules in version order; shipped migrations are never
edited in place.
"""

from __future__ import annotations

RECENT_46_48_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        46,
        (
            """
            CREATE TABLE ev_hubs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                grid_connection_w INTEGER NOT NULL
                    CHECK (grid_connection_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','suspended','closed')),
                opened_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status NOT IN ('active','suspended')
                    OR opened_on IS NOT NULL)
            )
            """,
            "CREATE INDEX ev_hubs_site_idx ON ev_hubs(site_id, status)",
            "ALTER TABLE ev_chargers ADD COLUMN hub_id INTEGER" " REFERENCES ev_hubs(id)",
            "CREATE INDEX ev_chargers_hub_idx ON ev_chargers(hub_id, status)",
            """
            CREATE TABLE ev_connectors (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                charger_id INTEGER NOT NULL REFERENCES ev_chargers(id),
                connector_type TEXT NOT NULL CHECK (connector_type IN
                    ('ccs','chademo','type2','type1','nacs')),
                max_power_w INTEGER NOT NULL CHECK (max_power_w > 0),
                bidirectional INTEGER NOT NULL DEFAULT 0
                    CHECK (bidirectional IN (0, 1)),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','available','faulted','maintenance',
                     'retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ev_connectors_charger_idx"
            " ON ev_connectors(charger_id, status, connector_type)",
            "ALTER TABLE ev_vehicles ADD COLUMN connector_type TEXT"
            " CHECK (connector_type IS NULL OR connector_type IN"
            " ('ccs','chademo','type2','type1','nacs'))",
            "ALTER TABLE charging_sessions ADD COLUMN connector_id"
            " INTEGER REFERENCES ev_connectors(id)",
            "ALTER TABLE charging_sessions ADD COLUMN session_fee_cents"
            " INTEGER NOT NULL DEFAULT 0 CHECK (session_fee_cents >= 0)",
            """
            CREATE TABLE ev_tariffs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('retail','fleet','roaming')),
                price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kwh >= 0),
                export_price_micro_cents_per_kwh INTEGER
                    CHECK (export_price_micro_cents_per_kwh IS NULL
                        OR export_price_micro_cents_per_kwh >= 0),
                session_fee_cents INTEGER NOT NULL DEFAULT 0
                    CHECK (session_fee_cents >= 0),
                valid_from TEXT NOT NULL,
                valid_to TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (valid_to IS NULL OR valid_to > valid_from)
            )
            """,
            "CREATE INDEX ev_tariffs_site_idx" " ON ev_tariffs(site_id, kind, status, valid_from)",
            """
            CREATE TABLE ev_load_caps (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                hub_id INTEGER NOT NULL REFERENCES ev_hubs(id),
                cap_w INTEGER NOT NULL CHECK (cap_w > 0),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                reason TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((approved_by IS NULL) = (approved_at IS NULL)),
                CHECK (status != 'active' OR approved_by IS NOT NULL)
            )
            """,
            "CREATE INDEX ev_load_caps_hub_idx" " ON ev_load_caps(hub_id, status, starts_at)",
            """
            CREATE TABLE ev_roaming_partners (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                country_code TEXT NOT NULL,
                commission_bp INTEGER NOT NULL
                    CHECK (commission_bp BETWEEN 0 AND 10000),
                starts_on TEXT NOT NULL,
                ends_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on IS NULL OR ends_on > starts_on)
            )
            """,
            "CREATE INDEX ev_roaming_partners_status_idx"
            " ON ev_roaming_partners(status, country_code)",
            """
            CREATE TABLE ev_roaming_usage (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                partner_id INTEGER NOT NULL
                    REFERENCES ev_roaming_partners(id),
                vehicle_id INTEGER REFERENCES ev_vehicles(id),
                external_ref TEXT NOT NULL,
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                energy_wh INTEGER NOT NULL CHECK (energy_wh > 0),
                amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
                commission_cents INTEGER NOT NULL
                    CHECK (commission_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','settled','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK (commission_cents <= amount_cents),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK (status NOT IN ('verified','settled')
                    OR verified_by IS NOT NULL),
                CHECK (status NOT IN ('recorded','void')
                    OR verified_by IS NULL)
            )
            """,
            "CREATE UNIQUE INDEX ev_roaming_usage_ref_idx"
            " ON ev_roaming_usage(partner_id, external_ref)"
            " WHERE status != 'void'",
            "CREATE INDEX ev_roaming_usage_partner_idx"
            " ON ev_roaming_usage(partner_id, status, starts_at)",
            """
            CREATE TABLE ev_drivers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                licence_ref TEXT NOT NULL,
                licence_expires_on TEXT NOT NULL,
                fleet_name TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ev_drivers_fleet_idx" " ON ev_drivers(fleet_name, status)",
            """
            CREATE TABLE ev_driver_assignments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                driver_id INTEGER NOT NULL REFERENCES ev_drivers(id),
                vehicle_id INTEGER NOT NULL REFERENCES ev_vehicles(id),
                starts_on TEXT NOT NULL,
                ends_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('assigned','completed','cancelled')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on IS NULL OR ends_on > starts_on),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'assigned') = (closed_by IS NULL)),
                CHECK (closed_on IS NULL OR closed_on >= starts_on)
            )
            """,
            "CREATE INDEX ev_driver_assignments_driver_idx"
            " ON ev_driver_assignments(driver_id, status, starts_on)",
            "CREATE INDEX ev_driver_assignments_vehicle_idx"
            " ON ev_driver_assignments(vehicle_id, status, starts_on)",
            """
            CREATE TABLE ev_tariff_bands (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                tariff_id INTEGER NOT NULL REFERENCES ev_tariffs(id),
                start_minute INTEGER NOT NULL
                    CHECK (start_minute BETWEEN 0 AND 1439),
                end_minute INTEGER NOT NULL
                    CHECK (end_minute BETWEEN 1 AND 1440),
                price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kwh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('active','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (end_minute > start_minute)
            )
            """,
            "CREATE INDEX ev_tariff_bands_tariff_idx"
            " ON ev_tariff_bands(tariff_id, status, start_minute)",
            """
            CREATE TABLE ev_reservations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                connector_id INTEGER NOT NULL
                    REFERENCES ev_connectors(id),
                vehicle_id INTEGER NOT NULL REFERENCES ev_vehicles(id),
                driver_id INTEGER REFERENCES ev_drivers(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('reserved','checked_in','completed','cancelled',
                     'no_show')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((closed_by IS NULL) = (closed_at IS NULL)),
                CHECK ((status IN ('reserved','checked_in'))
                    = (closed_by IS NULL))
            )
            """,
            "CREATE INDEX ev_reservations_connector_idx"
            " ON ev_reservations(connector_id, status, starts_at)",
            "CREATE INDEX ev_reservations_vehicle_idx"
            " ON ev_reservations(vehicle_id, status, starts_at)",
            """
            CREATE TABLE ev_charge_cards (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                driver_id INTEGER NOT NULL REFERENCES ev_drivers(id),
                token_ref TEXT NOT NULL,
                issued_on TEXT NOT NULL,
                expires_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('active','suspended','revoked','expired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (expires_on IS NULL OR expires_on > issued_on)
            )
            """,
            "CREATE UNIQUE INDEX ev_charge_cards_token_idx"
            " ON ev_charge_cards(token_ref)"
            " WHERE status IN ('active','suspended')",
            "CREATE INDEX ev_charge_cards_driver_idx" " ON ev_charge_cards(driver_id, status)",
            """
            CREATE TABLE ev_roaming_settlements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                partner_id INTEGER NOT NULL
                    REFERENCES ev_roaming_partners(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                usage_count INTEGER NOT NULL CHECK (usage_count > 0),
                energy_wh INTEGER NOT NULL CHECK (energy_wh > 0),
                gross_cents INTEGER NOT NULL CHECK (gross_cents >= 0),
                commission_cents INTEGER NOT NULL
                    CHECK (commission_cents >= 0),
                net_cents INTEGER NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','paid','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                paid_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK (net_cents = gross_cents - commission_cents),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (status NOT IN ('confirmed','paid')
                    OR confirmed_by IS NOT NULL),
                CHECK (status != 'paid' OR paid_on IS NOT NULL),
                CHECK (confirmed_on IS NULL
                    OR confirmed_on >= period_end),
                CHECK (paid_on IS NULL OR paid_on >= confirmed_on)
            )
            """,
            "CREATE UNIQUE INDEX ev_roaming_settlements_live_idx"
            " ON ev_roaming_settlements(partner_id, period_start,"
            " period_end) WHERE status != 'void'",
            "CREATE INDEX ev_roaming_settlements_partner_idx"
            " ON ev_roaming_settlements(partner_id, status)",
            "ALTER TABLE ev_roaming_usage ADD COLUMN settlement_id"
            " INTEGER REFERENCES ev_roaming_settlements(id)",
            """
            CREATE TABLE ev_battery_health (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                vehicle_id INTEGER NOT NULL REFERENCES ev_vehicles(id),
                measured_on TEXT NOT NULL,
                capacity_wh INTEGER NOT NULL CHECK (capacity_wh > 0),
                cycle_count INTEGER NOT NULL DEFAULT 0
                    CHECK (cycle_count >= 0),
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
                CHECK (verified_on IS NULL OR verified_on >= measured_on)
            )
            """,
            "CREATE INDEX ev_battery_health_vehicle_idx"
            " ON ev_battery_health(vehicle_id, status, measured_on)",
        ),
    ),
    (
        47,
        (
            """
            CREATE TABLE pvm_lines (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                technology TEXT NOT NULL CHECK (technology IN
                    ('mono_perc','topcon','hjt','backcontact','thin_film')),
                capacity_modules_per_day INTEGER NOT NULL
                    CHECK (capacity_modules_per_day > 0),
                target_yield_bp INTEGER NOT NULL
                    CHECK (target_yield_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                opened_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status = 'draft' OR opened_on IS NOT NULL
                    OR status = 'retired')
            )
            """,
            "CREATE INDEX pvm_lines_site_idx ON pvm_lines(site_id, status)",
            """
            CREATE TABLE pvm_stations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL REFERENCES pvm_lines(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('cell_sorting','stringer','layup','laminator',
                     'framing','junction_box','flash_test',
                     'el_inspection','packing')),
                sequence INTEGER NOT NULL CHECK (sequence > 0),
                throughput_per_hour INTEGER NOT NULL
                    CHECK (throughput_per_hour > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE UNIQUE INDEX pvm_stations_sequence_idx"
            " ON pvm_stations(line_id, sequence) WHERE status != 'retired'",
            "CREATE INDEX pvm_stations_line_idx ON pvm_stations(line_id, status)",
            """
            CREATE TABLE pvm_batches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL REFERENCES pvm_lines(id),
                model TEXT NOT NULL,
                module_power_w INTEGER NOT NULL CHECK (module_power_w > 0),
                planned_modules INTEGER NOT NULL CHECK (planned_modules > 0),
                warranty_years INTEGER NOT NULL
                    CHECK (warranty_years BETWEEN 1 AND 40),
                degradation_bp_per_year INTEGER NOT NULL
                    CHECK (degradation_bp_per_year BETWEEN 0 AND 1000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_production','qc_hold','completed',
                     'shipped','closed','cancelled')),
                started_on TEXT,
                completed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status IN ('planned','cancelled'))
                    = (started_on IS NULL)),
                CHECK ((status IN ('completed','shipped','closed'))
                    = (completed_on IS NOT NULL)),
                CHECK (completed_on IS NULL OR completed_on >= started_on)
            )
            """,
            "CREATE INDEX pvm_batches_line_idx ON pvm_batches(line_id, status)",
            """
            CREATE TABLE pvm_flash_tests (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES pvm_batches(id),
                station_id INTEGER NOT NULL REFERENCES pvm_stations(id),
                tested_on TEXT NOT NULL,
                sample_modules INTEGER NOT NULL CHECK (sample_modules > 0),
                passed_modules INTEGER NOT NULL CHECK (passed_modules >= 0),
                failed_modules INTEGER NOT NULL CHECK (failed_modules >= 0),
                mean_power_w INTEGER NOT NULL CHECK (mean_power_w > 0),
                min_power_w INTEGER NOT NULL CHECK (min_power_w > 0),
                max_power_w INTEGER NOT NULL CHECK (max_power_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (passed_modules + failed_modules = sample_modules),
                CHECK (min_power_w <= mean_power_w
                    AND mean_power_w <= max_power_w),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= tested_on)
            )
            """,
            "CREATE INDEX pvm_flash_batch_idx" " ON pvm_flash_tests(batch_id, status, tested_on)",
            """
            CREATE TABLE pvm_defects (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES pvm_batches(id),
                station_id INTEGER REFERENCES pvm_stations(id),
                defect_class TEXT NOT NULL CHECK (defect_class IN
                    ('microcrack','snail_trail','delamination','hot_spot',
                     'solder_joint','cell_mismatch','frame_damage',
                     'junction_box','glass_break','pid','other')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                disposition TEXT NOT NULL CHECK (disposition IN
                    ('rework','scrap','use_as_is','return_to_supplier')),
                status TEXT NOT NULL CHECK (status IN
                    ('open','contained','resolved','closed')),
                detected_on TEXT NOT NULL,
                resolved_by TEXT,
                resolved_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((resolved_by IS NULL) = (resolved_on IS NULL)),
                CHECK ((status IN ('resolved','closed'))
                    = (resolved_by IS NOT NULL)),
                CHECK (resolved_on IS NULL OR resolved_on >= detected_on)
            )
            """,
            "CREATE INDEX pvm_defects_batch_idx" " ON pvm_defects(batch_id, status, defect_class)",
            """
            CREATE TABLE pvm_certifications (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES pvm_batches(id),
                standard TEXT NOT NULL CHECK (standard IN
                    ('iec_61215','iec_61730','ul_61730','iec_61701',
                     'iec_62716','iec_62804','iec_61215_2')),
                cert_body TEXT NOT NULL,
                certificate_no TEXT NOT NULL UNIQUE,
                issued_on TEXT NOT NULL,
                expires_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','withdrawn')),
                approved_by TEXT,
                approved_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (expires_on > issued_on),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status = 'draft' OR approved_by IS NOT NULL
                    OR status = 'withdrawn'),
                CHECK (approved_on IS NULL OR approved_on >= issued_on)
            )
            """,
            "CREATE INDEX pvm_certs_batch_idx"
            " ON pvm_certifications(batch_id, status, expires_on)",
            """
            CREATE TABLE pvm_shipments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES pvm_batches(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                modules INTEGER NOT NULL CHECK (modules > 0),
                carrier TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','dispatched','in_transit','delivered',
                     'rejected','cancelled')),
                shipped_on TEXT,
                delivered_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status IN ('planned','cancelled'))
                    = (shipped_on IS NULL)),
                CHECK ((status IN ('delivered','rejected'))
                    = (delivered_on IS NOT NULL)),
                CHECK (delivered_on IS NULL OR delivered_on >= shipped_on)
            )
            """,
            "CREATE INDEX pvm_shipments_batch_idx" " ON pvm_shipments(batch_id, status)",
            "CREATE INDEX pvm_shipments_site_idx" " ON pvm_shipments(site_id, status)",
            """
            CREATE TABLE pvm_claims (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES pvm_batches(id),
                shipment_id INTEGER REFERENCES pvm_shipments(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                claim_type TEXT NOT NULL CHECK (claim_type IN
                    ('product_warranty','performance_degradation',
                     'shipping_damage','connector','fire_safety','other')),
                modules_affected INTEGER NOT NULL
                    CHECK (modules_affected > 0),
                reported_on TEXT NOT NULL,
                measured_loss_bp INTEGER
                    CHECK (measured_loss_bp IS NULL
                        OR measured_loss_bp BETWEEN 0 AND 10000),
                claim_amount_cents INTEGER NOT NULL
                    CHECK (claim_amount_cents >= 0),
                approved_amount_cents INTEGER
                    CHECK (approved_amount_cents IS NULL
                        OR approved_amount_cents >= 0),
                remedy TEXT NOT NULL DEFAULT 'none' CHECK (remedy IN
                    ('none','replace','repair','refund','credit')),
                rma_code TEXT UNIQUE,
                status TEXT NOT NULL CHECK (status IN
                    ('submitted','under_review','approved','rejected',
                     'rma_issued','replaced','closed')),
                decided_by TEXT,
                decided_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (claim_type != 'performance_degradation'
                    OR measured_loss_bp IS NOT NULL),
                CHECK (approved_amount_cents IS NULL
                    OR approved_amount_cents <= claim_amount_cents),
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (status IN ('submitted','under_review')
                    OR decided_by IS NOT NULL),
                CHECK (decided_on IS NULL OR decided_on >= reported_on),
                CHECK (status NOT IN ('rma_issued','replaced')
                    OR rma_code IS NOT NULL)
            )
            """,
            "CREATE INDEX pvm_claims_batch_idx ON pvm_claims(batch_id, status)",
            "CREATE INDEX pvm_claims_site_idx ON pvm_claims(site_id, status)",
            """
            CREATE TABLE pvm_scorecards (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
                period TEXT NOT NULL CHECK (length(period) = 7),
                lots_received INTEGER NOT NULL CHECK (lots_received > 0),
                lots_rejected INTEGER NOT NULL CHECK (lots_rejected >= 0),
                defect_ppm INTEGER NOT NULL
                    CHECK (defect_ppm BETWEEN 0 AND 1000000),
                on_time_bp INTEGER NOT NULL
                    CHECK (on_time_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                confirmed_by TEXT,
                confirmed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (lots_rejected <= lots_received),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'draft') = (confirmed_by IS NULL))
            )
            """,
            "CREATE UNIQUE INDEX pvm_scorecards_period_idx"
            " ON pvm_scorecards(supplier_id, period)",
            "CREATE INDEX pvm_scorecards_supplier_idx"
            " ON pvm_scorecards(supplier_id, status, period)",
        ),
    ),
    (
        48,
        (
            """
            CREATE TABLE ef_plants (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                product TEXT NOT NULL CHECK (product IN
                    ('green_ammonia','e_methanol','e_methane','e_kerosene')),
                route TEXT NOT NULL CHECK (route IN
                    ('haber_bosch','methanol_synthesis','methanation',
                     'fischer_tropsch')),
                capacity_tonnes_per_day INTEGER NOT NULL
                    CHECK (capacity_tonnes_per_day > 0),
                design_specific_energy_kwh_per_tonne INTEGER NOT NULL
                    CHECK (design_specific_energy_kwh_per_tonne > 0),
                carbon_limit_tenths_g_per_mj INTEGER NOT NULL
                    CHECK (carbon_limit_tenths_g_per_mj > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                opened_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status = 'draft' OR opened_on IS NOT NULL
                    OR status = 'retired')
            )
            """,
            "CREATE INDEX ef_plants_site_idx ON ef_plants(site_id, status)",
            """
            CREATE TABLE ef_loops (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES ef_plants(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('synthesis','air_separation','refrigeration',
                     'compression','purification','cracking')),
                sequence INTEGER NOT NULL CHECK (sequence > 0),
                capacity_tonnes_per_day INTEGER NOT NULL
                    CHECK (capacity_tonnes_per_day > 0),
                design_pressure_tenths_bar INTEGER NOT NULL
                    CHECK (design_pressure_tenths_bar > 0),
                design_temp_c INTEGER NOT NULL
                    CHECK (design_temp_c BETWEEN -100 AND 600),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE UNIQUE INDEX ef_loops_sequence_idx"
            " ON ef_loops(plant_id, sequence) WHERE status != 'retired'",
            "CREATE INDEX ef_loops_plant_idx ON ef_loops(plant_id, status)",
            """
            CREATE TABLE ef_catalysts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                loop_id INTEGER NOT NULL REFERENCES ef_loops(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('iron','ruthenium','copper_zinc','nickel','cobalt',
                     'zeolite')),
                supplier TEXT NOT NULL,
                installed_on TEXT NOT NULL,
                design_life_days INTEGER NOT NULL
                    CHECK (design_life_days > 0),
                initial_activity_bp INTEGER NOT NULL
                    CHECK (initial_activity_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('installed','active','degraded','spent','removed')),
                activated_by TEXT,
                activated_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((activated_by IS NULL) = (activated_on IS NULL)),
                CHECK (status = 'installed' OR activated_by IS NOT NULL
                    OR status = 'removed'),
                CHECK (activated_on IS NULL OR activated_on >= installed_on)
            )
            """,
            "CREATE UNIQUE INDEX ef_catalysts_active_idx"
            " ON ef_catalysts(loop_id) WHERE status = 'active'",
            "CREATE INDEX ef_catalysts_loop_idx ON ef_catalysts(loop_id, status)",
            """
            CREATE TABLE ef_tanks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES ef_plants(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('refrigerated','pressurised','cryogenic','ambient')),
                capacity_tonnes INTEGER NOT NULL
                    CHECK (capacity_tonnes > 0),
                heel_tonnes INTEGER NOT NULL CHECK (heel_tonnes >= 0),
                inventory_tonnes INTEGER NOT NULL DEFAULT 0
                    CHECK (inventory_tonnes >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (heel_tonnes < capacity_tonnes),
                CHECK (inventory_tonnes <= capacity_tonnes)
            )
            """,
            "CREATE INDEX ef_tanks_plant_idx ON ef_tanks(plant_id, status)",
            """
            CREATE TABLE ef_tank_moves (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                tank_id INTEGER NOT NULL REFERENCES ef_tanks(id),
                kind TEXT NOT NULL CHECK (kind IN ('fill','draw')),
                quantity_tonnes INTEGER NOT NULL
                    CHECK (quantity_tonnes > 0),
                occurred_on TEXT NOT NULL,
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
                CHECK (verified_on IS NULL OR verified_on >= occurred_on)
            )
            """,
            "CREATE INDEX ef_tank_moves_tank_idx" " ON ef_tank_moves(tank_id, status, occurred_on)",
            """
            CREATE TABLE ef_terminals (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                mode TEXT NOT NULL CHECK (mode IN
                    ('marine','rail','road','pipeline')),
                berths INTEGER NOT NULL CHECK (berths > 0),
                max_loading_tonnes_per_day INTEGER NOT NULL
                    CHECK (max_loading_tonnes_per_day > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                opened_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status = 'draft' OR opened_on IS NOT NULL
                    OR status = 'retired')
            )
            """,
            "CREATE INDEX ef_terminals_site_idx" " ON ef_terminals(site_id, status)",
            """
            CREATE TABLE ef_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES ef_plants(id),
                buyer TEXT NOT NULL,
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                total_tonnes INTEGER NOT NULL CHECK (total_tonnes > 0),
                price_cents_per_tonne INTEGER NOT NULL
                    CHECK (price_cents_per_tonne >= 0),
                take_or_pay_bp INTEGER NOT NULL
                    CHECK (take_or_pay_bp BETWEEN 0 AND 10000),
                max_carbon_tenths_g_per_mj INTEGER NOT NULL
                    CHECK (max_carbon_tenths_g_per_mj > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX ef_contracts_plant_idx" " ON ef_contracts(plant_id, status, starts_on)",
            """
            CREATE TABLE ef_shipments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL REFERENCES ef_contracts(id),
                terminal_id INTEGER NOT NULL REFERENCES ef_terminals(id),
                tank_id INTEGER NOT NULL REFERENCES ef_tanks(id),
                quantity_tonnes INTEGER NOT NULL
                    CHECK (quantity_tonnes > 0),
                carrier TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','loading','loaded','in_transit','delivered',
                     'rejected','cancelled')),
                loaded_on TEXT,
                delivered_on TEXT,
                carbon_tenths_g_per_mj INTEGER
                    CHECK (carbon_tenths_g_per_mj IS NULL
                        OR carbon_tenths_g_per_mj > 0),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status IN ('planned','loading','cancelled'))
                    = (loaded_on IS NULL)),
                CHECK ((status IN ('delivered','rejected'))
                    = (delivered_on IS NOT NULL)),
                CHECK (delivered_on IS NULL OR delivered_on >= loaded_on),
                CHECK (loaded_on IS NULL
                    OR carbon_tenths_g_per_mj IS NOT NULL)
            )
            """,
            "CREATE INDEX ef_shipments_contract_idx" " ON ef_shipments(contract_id, status)",
            "CREATE INDEX ef_shipments_terminal_idx" " ON ef_shipments(terminal_id, status)",
            "CREATE INDEX ef_shipments_tank_idx" " ON ef_shipments(tank_id, status)",
            """
            CREATE TABLE ef_safety_cases (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES ef_plants(id),
                title TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('process_safety','marine_loading','storage',
                     'transport','environmental')),
                issued_on TEXT NOT NULL,
                expires_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','withdrawn')),
                approved_by TEXT,
                approved_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (expires_on > issued_on),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status = 'draft' OR approved_by IS NOT NULL
                    OR status = 'withdrawn'),
                CHECK (approved_on IS NULL OR approved_on >= issued_on)
            )
            """,
            "CREATE INDEX ef_safety_cases_plant_idx"
            " ON ef_safety_cases(plant_id, status, expires_on)",
            """
            CREATE TABLE ef_intensity_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES ef_plants(id),
                period TEXT NOT NULL CHECK (length(period) = 7),
                production_tonnes INTEGER NOT NULL
                    CHECK (production_tonnes > 0),
                renewable_energy_mwh INTEGER NOT NULL
                    CHECK (renewable_energy_mwh >= 0),
                grid_energy_mwh INTEGER NOT NULL
                    CHECK (grid_energy_mwh >= 0),
                hydrogen_tonnes INTEGER NOT NULL
                    CHECK (hydrogen_tonnes >= 0),
                co2_captured_tonnes INTEGER NOT NULL
                    CHECK (co2_captured_tonnes >= 0),
                co2_emitted_tonnes INTEGER NOT NULL
                    CHECK (co2_emitted_tonnes >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (renewable_energy_mwh + grid_energy_mwh > 0),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL))
            )
            """,
            "CREATE UNIQUE INDEX ef_intensity_period_idx"
            " ON ef_intensity_records(plant_id, period)"
            " WHERE status != 'void'",
            "CREATE INDEX ef_intensity_plant_idx"
            " ON ef_intensity_records(plant_id, status, period)",
        ),
    ),
)
