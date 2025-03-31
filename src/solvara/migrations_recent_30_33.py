"""Schema migrations (versions 30-33), split from ``migrations_recent``.

Append-only and verbatim: ``migrations_recent`` concatenates the split
modules in version order; shipped migrations are never
edited in place.
"""

from __future__ import annotations

RECENT_30_33_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        30,
        (
            """
            CREATE TABLE electrolysers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                technology TEXT NOT NULL CHECK (technology IN
                    ('pem','alkaline','soec')),
                rated_capacity_kw INTEGER NOT NULL
                    CHECK (rated_capacity_kw > 0),
                stack_count INTEGER NOT NULL CHECK (stack_count > 0),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 3000 AND 9500),
                status TEXT NOT NULL CHECK (status IN
                    ('commissioning','operational','maintenance',
                     'decommissioned')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX electrolysers_site_idx" " ON electrolysers(site_id, status)",
            """
            CREATE TABLE hydrogen_production (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                electrolyser_id INTEGER NOT NULL
                    REFERENCES electrolysers(id),
                period_on TEXT NOT NULL,
                operating_hours_milli INTEGER NOT NULL
                    CHECK (operating_hours_milli BETWEEN 1 AND 24000),
                electricity_kwh INTEGER NOT NULL
                    CHECK (electricity_kwh > 0),
                hydrogen_kg_milli INTEGER NOT NULL
                    CHECK (hydrogen_kg_milli > 0),
                water_litres INTEGER NOT NULL CHECK (water_litres > 0),
                specific_milli_kwh_per_kg INTEGER NOT NULL
                    CHECK (specific_milli_kwh_per_kg > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (electrolyser_id, period_on),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL))
            )
            """,
            "CREATE INDEX hydrogen_production_electrolyser_idx"
            " ON hydrogen_production(electrolyser_id, period_on, status)",
            """
            CREATE TABLE hydrogen_storage (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                storage_type TEXT NOT NULL CHECK (storage_type IN
                    ('compressed','liquid','metal_hydride')),
                capacity_kg_milli INTEGER NOT NULL
                    CHECK (capacity_kg_milli > 0),
                inventory_kg_milli INTEGER NOT NULL DEFAULT 0
                    CHECK (inventory_kg_milli >= 0
                        AND inventory_kg_milli <= capacity_kg_milli),
                pressure_bar_milli INTEGER NOT NULL
                    CHECK (pressure_bar_milli > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('in_service','inspection','out_of_service')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX hydrogen_storage_site_idx" " ON hydrogen_storage(site_id, status)",
            """
            CREATE TABLE storage_movements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                storage_id INTEGER NOT NULL REFERENCES hydrogen_storage(id),
                direction TEXT NOT NULL CHECK (direction IN ('in','out')),
                quantity_kg_milli INTEGER NOT NULL
                    CHECK (quantity_kg_milli > 0),
                reference TEXT NOT NULL DEFAULT '',
                movement_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','cancelled')),
                recorded_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                cancelled_by TEXT,
                cancelled_on TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((cancelled_by IS NULL) = (cancelled_on IS NULL)),
                CHECK ((status = 'cancelled') = (cancelled_by IS NOT NULL))
            )
            """,
            "CREATE INDEX storage_movements_storage_idx"
            " ON storage_movements(storage_id, movement_on, status)",
            """
            CREATE TABLE offtake_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                counterparty TEXT NOT NULL,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                contracted_kg_milli INTEGER NOT NULL
                    CHECK (contracted_kg_milli > 0),
                price_micro_cents_per_kg INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kg > 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                take_or_pay_bp INTEGER NOT NULL
                    CHECK (take_or_pay_bp BETWEEN 0 AND 10000),
                created_by TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX offtake_contracts_site_idx"
            " ON offtake_contracts(site_id, status, starts_on)",
            """
            CREATE TABLE offtake_deliveries (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL REFERENCES offtake_contracts(id),
                storage_id INTEGER NOT NULL REFERENCES hydrogen_storage(id),
                delivery_on TEXT NOT NULL,
                quantity_kg_milli INTEGER NOT NULL
                    CHECK (quantity_kg_milli > 0),
                invoiced_cents INTEGER CHECK (invoiced_cents IS NULL
                    OR invoiced_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','delivered','invoiced','cancelled')),
                created_by TEXT NOT NULL,
                delivered_by TEXT,
                invoiced_by TEXT,
                cancelled_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status NOT IN ('delivered','invoiced')
                    OR delivered_by IS NOT NULL),
                CHECK ((status = 'invoiced') = (invoiced_by IS NOT NULL)),
                CHECK ((status = 'invoiced') = (invoiced_cents IS NOT NULL)),
                CHECK ((status = 'cancelled') = (cancelled_by IS NOT NULL))
            )
            """,
            "CREATE INDEX offtake_deliveries_contract_idx"
            " ON offtake_deliveries(contract_id, delivery_on, status)",
            "CREATE INDEX offtake_deliveries_storage_idx"
            " ON offtake_deliveries(storage_id, status)",
            """
            CREATE TABLE quality_tests (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                storage_id INTEGER REFERENCES hydrogen_storage(id),
                production_id INTEGER REFERENCES hydrogen_production(id),
                test_on TEXT NOT NULL,
                purity_bp INTEGER NOT NULL
                    CHECK (purity_bp BETWEEN 0 AND 10000),
                contaminants TEXT NOT NULL DEFAULT '',
                result TEXT NOT NULL CHECK (result IN ('pass','fail')),
                tester TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((storage_id IS NULL) != (production_id IS NULL)),
                CHECK (result = 'fail' OR purity_bp >= 9900)
            )
            """,
            "CREATE INDEX quality_tests_storage_idx"
            " ON quality_tests(storage_id, test_on, result)",
            "CREATE INDEX quality_tests_production_idx"
            " ON quality_tests(production_id, test_on, result)",
        ),
    ),
    (
        31,
        (
            """
            CREATE TABLE ev_chargers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                connector_type TEXT NOT NULL CHECK (connector_type IN
                    ('ccs','chademo','type2')),
                max_power_w INTEGER NOT NULL CHECK (max_power_w > 0),
                bidirectional INTEGER NOT NULL DEFAULT 0
                    CHECK (bidirectional IN (0, 1)),
                status TEXT NOT NULL CHECK (status IN
                    ('commissioning','available','faulted',
                     'maintenance','decommissioned')),
                installed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ev_chargers_site_idx" " ON ev_chargers(site_id, status, connector_type)",
            """
            CREATE TABLE ev_vehicles (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                fleet_name TEXT NOT NULL,
                battery_capacity_wh INTEGER NOT NULL
                    CHECK (battery_capacity_wh > 0),
                max_charge_w INTEGER NOT NULL CHECK (max_charge_w > 0),
                max_discharge_w INTEGER NOT NULL
                    CHECK (max_discharge_w >= 0),
                v2g_capable INTEGER NOT NULL DEFAULT 0
                    CHECK (v2g_capable IN (0, 1)),
                status TEXT NOT NULL CHECK (status IN
                    ('active','maintenance','retired')),
                odometer_milli_km INTEGER NOT NULL DEFAULT 0
                    CHECK (odometer_milli_km >= 0),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((v2g_capable = 1) = (max_discharge_w > 0))
            )
            """,
            "CREATE INDEX ev_vehicles_fleet_idx" " ON ev_vehicles(fleet_name, status)",
            """
            CREATE TABLE charging_sessions (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                charger_id INTEGER NOT NULL REFERENCES ev_chargers(id),
                vehicle_id INTEGER NOT NULL REFERENCES ev_vehicles(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT,
                energy_delivered_wh INTEGER NOT NULL DEFAULT 0
                    CHECK (energy_delivered_wh >= 0),
                energy_exported_wh INTEGER NOT NULL DEFAULT 0
                    CHECK (energy_exported_wh >= 0),
                tariff_id INTEGER REFERENCES tariffs(id),
                tariff_reference TEXT NOT NULL DEFAULT '',
                price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kwh >= 0),
                export_price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (export_price_micro_cents_per_kwh >= 0),
                cost_milli_cents INTEGER NOT NULL DEFAULT 0,
                soc_start_bp INTEGER NOT NULL
                    CHECK (soc_start_bp BETWEEN 0 AND 10000),
                soc_end_bp INTEGER
                    CHECK (soc_end_bp IS NULL
                        OR soc_end_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('active','completed','interrupted','cancelled')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at IS NULL OR ends_at > starts_at),
                CHECK ((status = 'active') = (ends_at IS NULL)),
                CHECK ((status IN ('completed','interrupted'))
                    = (soc_end_bp IS NOT NULL)),
                CHECK ((status = 'active') = (closed_by IS NULL)),
                CHECK (status != 'cancelled'
                    OR (energy_delivered_wh = 0
                        AND energy_exported_wh = 0
                        AND cost_milli_cents = 0)),
                CHECK (status != 'completed'
                    OR energy_delivered_wh + energy_exported_wh > 0)
            )
            """,
            "CREATE INDEX charging_sessions_charger_idx"
            " ON charging_sessions(charger_id, starts_at, status)",
            "CREATE INDEX charging_sessions_vehicle_idx"
            " ON charging_sessions(vehicle_id, starts_at, status)",
            """
            CREATE TABLE v2g_dispatches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                vehicle_id INTEGER NOT NULL REFERENCES ev_vehicles(id),
                charger_id INTEGER NOT NULL REFERENCES ev_chargers(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                committed_w INTEGER NOT NULL CHECK (committed_w > 0),
                delivered_wh INTEGER NOT NULL DEFAULT 0
                    CHECK (delivered_wh >= 0),
                price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kwh >= 0),
                revenue_milli_cents INTEGER NOT NULL DEFAULT 0
                    CHECK (revenue_milli_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','dispatched','completed','failed',
                     'cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_at TEXT,
                closed_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((approved_by IS NULL) = (approved_at IS NULL)),
                CHECK (status NOT IN ('dispatched','completed','failed')
                    OR approved_by IS NOT NULL),
                CHECK ((status IN ('completed','failed','cancelled'))
                    = (closed_by IS NOT NULL)),
                CHECK (status = 'completed' OR delivered_wh = 0),
                CHECK (status = 'completed' OR revenue_milli_cents = 0)
            )
            """,
            "CREATE INDEX v2g_dispatches_vehicle_idx"
            " ON v2g_dispatches(vehicle_id, starts_at, status)",
            "CREATE INDEX v2g_dispatches_charger_idx"
            " ON v2g_dispatches(charger_id, starts_at, status)",
            """
            CREATE TABLE charger_faults (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                charger_id INTEGER NOT NULL REFERENCES ev_chargers(id),
                reported_on TEXT NOT NULL,
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                description TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('open','in_repair','resolved')),
                resolved_on TEXT,
                created_by TEXT NOT NULL,
                resolved_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (resolved_on IS NULL
                    OR resolved_on >= reported_on),
                CHECK ((status = 'resolved')
                    = (resolved_on IS NOT NULL)),
                CHECK ((resolved_on IS NULL)
                    = (resolved_by IS NULL))
            )
            """,
            "CREATE INDEX charger_faults_charger_idx"
            " ON charger_faults(charger_id, status, severity, reported_on)",
            """
            CREATE TABLE depot_energy (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                period_on TEXT NOT NULL,
                solar_self_consumed_wh INTEGER NOT NULL
                    CHECK (solar_self_consumed_wh >= 0),
                grid_import_wh INTEGER NOT NULL
                    CHECK (grid_import_wh >= 0),
                grid_export_wh INTEGER NOT NULL
                    CHECK (grid_export_wh >= 0),
                fleet_consumption_wh INTEGER NOT NULL
                    CHECK (fleet_consumption_wh >= 0),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (site_id, period_on),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK ((confirmed_by IS NULL)
                    = (confirmed_on IS NULL)),
                CHECK (fleet_consumption_wh
                    <= solar_self_consumed_wh + grid_import_wh)
            )
            """,
            "CREATE INDEX depot_energy_site_idx" " ON depot_energy(site_id, period_on, status)",
        ),
    ),
    (
        32,
        (
            """
            CREATE TABLE land_parcels (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                area_milli_ha INTEGER NOT NULL CHECK (area_milli_ha > 0),
                current_use TEXT NOT NULL CHECK (current_use IN
                    ('array','grazing','habitat','access','other')),
                land_grade TEXT NOT NULL CHECK (land_grade IN
                    ('1','2','3a','3b','4','5')),
                acquired_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('acquired','managed','restoration','returned')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX land_parcels_site_idx" " ON land_parcels(site_id, status, current_use)",
            """
            CREATE TABLE habitat_units (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                parcel_id INTEGER NOT NULL REFERENCES land_parcels(id),
                habitat_type TEXT NOT NULL CHECK (habitat_type IN
                    ('grassland','woodland','wetland','hedgerow','other')),
                baseline_units_milli INTEGER NOT NULL
                    CHECK (baseline_units_milli >= 0),
                current_units_milli INTEGER NOT NULL
                    CHECK (current_units_milli >= 0),
                target_units_milli INTEGER NOT NULL
                    CHECK (target_units_milli >= baseline_units_milli),
                condition TEXT NOT NULL CHECK (condition IN
                    ('poor','moderate','good')),
                status TEXT NOT NULL CHECK (status IN
                    ('baseline','managed','achieved','failed')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status != 'achieved'
                    OR current_units_milli >= target_units_milli)
            )
            """,
            "CREATE INDEX habitat_units_parcel_idx"
            " ON habitat_units(parcel_id, status, habitat_type)",
            """
            CREATE TABLE biodiversity_surveys (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                parcel_id INTEGER NOT NULL REFERENCES land_parcels(id),
                survey_on TEXT NOT NULL,
                surveyor TEXT NOT NULL,
                species_count INTEGER NOT NULL CHECK (species_count >= 0),
                method TEXT NOT NULL CHECK (method IN
                    ('transect','quadrat','point_count','camera_trap','other')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','verified','locked')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                notable_species TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'draft') = (verified_by IS NULL)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL))
            )
            """,
            "CREATE INDEX biodiversity_surveys_parcel_idx"
            " ON biodiversity_surveys(parcel_id, survey_on, status)",
            """
            CREATE TABLE land_works (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                parcel_id INTEGER NOT NULL REFERENCES land_parcels(id),
                work_type TEXT NOT NULL CHECK (work_type IN
                    ('seeding','planting','fencing','drainage',
                     'grazing_rotation','other')),
                planned_on TEXT NOT NULL,
                completed_on TEXT,
                contractor TEXT NOT NULL,
                cost_cents INTEGER NOT NULL CHECK (cost_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'completed') = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK (completed_on IS NULL OR completed_on >= planned_on)
            )
            """,
            "CREATE INDEX land_works_parcel_idx" " ON land_works(parcel_id, status, planned_on)",
            """
            CREATE TABLE community_funds (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                annual_amount_cents INTEGER NOT NULL
                    CHECK (annual_amount_cents > 0),
                currency TEXT NOT NULL DEFAULT 'USD',
                start_year INTEGER NOT NULL
                    CHECK (start_year BETWEEN 1990 AND 2100),
                status TEXT NOT NULL CHECK (status IN
                    ('active','paused','closed')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX community_funds_site_idx"
            " ON community_funds(site_id, status, start_year)",
            """
            CREATE TABLE community_grants (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                fund_id INTEGER NOT NULL REFERENCES community_funds(id),
                beneficiary TEXT NOT NULL,
                purpose TEXT NOT NULL,
                amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                application_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('applied','approved','rejected','paid')),
                created_by TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                paid_by TEXT,
                paid_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'applied') = (decided_by IS NULL)),
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK ((status = 'paid') = (paid_by IS NOT NULL)),
                CHECK ((paid_by IS NULL) = (paid_on IS NULL)),
                CHECK (decided_on IS NULL OR decided_on >= application_on),
                CHECK (paid_on IS NULL OR paid_on >= decided_on)
            )
            """,
            "CREATE INDEX community_grants_fund_idx"
            " ON community_grants(fund_id, status, application_on)",
            """
            CREATE TABLE grazing_agreements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                parcel_id INTEGER NOT NULL REFERENCES land_parcels(id),
                grazier TEXT NOT NULL,
                livestock_type TEXT NOT NULL CHECK (livestock_type IN
                    ('sheep','cattle','goats','horses','pigs','other')),
                head_count INTEGER NOT NULL CHECK (head_count > 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                rent_cents INTEGER NOT NULL CHECK (rent_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX grazing_agreements_parcel_idx"
            " ON grazing_agreements(parcel_id, status, starts_on)",
        ),
    ),
    (
        33,
        (
            """
            CREATE TABLE recycling_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                recycler TEXT NOT NULL,
                facility TEXT NOT NULL,
                permit_ref TEXT NOT NULL,
                scope TEXT NOT NULL CHECK (scope IN ('panel','turbine','both')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                target_recovery_bp INTEGER NOT NULL
                    CHECK (target_recovery_bp > 0 AND target_recovery_bp <= 10000),
                gate_fee_cents_per_tonne INTEGER NOT NULL
                    CHECK (gate_fee_cents_per_tonne >= 0),
                hazardous_licensed INTEGER NOT NULL DEFAULT 0
                    CHECK (hazardous_licensed IN (0, 1)),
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
                CHECK (status = 'draft' OR approved_by IS NOT NULL)
            )
            """,
            "CREATE INDEX recycling_contracts_status_idx"
            " ON recycling_contracts(status, starts_on, ends_on)",
            """
            CREATE TABLE eol_batches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER REFERENCES assets(id),
                contract_id INTEGER REFERENCES recycling_contracts(id),
                source_kind TEXT NOT NULL CHECK (source_kind IN
                    ('panel','turbine_blade','turbine_nacelle','inverter',
                     'battery','mounting','other')),
                origin TEXT NOT NULL CHECK (origin IN
                    ('end_of_life','repowering','damage','decommissioning')),
                unit_count INTEGER NOT NULL CHECK (unit_count > 0),
                unit_mass_grams INTEGER NOT NULL CHECK (unit_mass_grams > 0),
                retired_on TEXT NOT NULL,
                assigned_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('collected','stored','in_transit','at_recycler',
                     'processing','processed','quarantined','closed',
                     'cancelled')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((contract_id IS NULL) = (assigned_on IS NULL)),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK (closed_on IS NULL OR closed_on >= retired_on)
            )
            """,
            "CREATE INDEX eol_batches_site_idx" " ON eol_batches(site_id, status, source_kind)",
            "CREATE INDEX eol_batches_contract_idx" " ON eol_batches(contract_id, status)",
            """
            CREATE TABLE batch_compositions (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES eol_batches(id),
                material TEXT NOT NULL CHECK (material IN
                    ('glass','silicon','silver','copper','steel',
                     'blade_composite','aluminium','plastic','hazardous',
                     'residue','other')),
                expected_mass_grams INTEGER NOT NULL
                    CHECK (expected_mass_grams > 0),
                status TEXT NOT NULL CHECK (status IN ('declared','verified')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (batch_id, material),
                CHECK ((status = 'declared') = (verified_by IS NULL)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL))
            )
            """,
            "CREATE INDEX batch_compositions_batch_idx"
            " ON batch_compositions(batch_id, material, status)",
            """
            CREATE TABLE material_recoveries (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES eol_batches(id),
                material TEXT NOT NULL CHECK (material IN
                    ('glass','silicon','silver','copper','steel',
                     'blade_composite','aluminium','plastic','hazardous',
                     'residue','other')),
                disposition TEXT NOT NULL CHECK (disposition IN
                    ('reused','recycled','energy_recovery','landfill',
                     'hazardous_treatment')),
                mass_grams INTEGER NOT NULL CHECK (mass_grams > 0),
                purity_bp INTEGER CHECK (purity_bp IS NULL
                    OR (purity_bp >= 0 AND purity_bp <= 10000)),
                price_cents_per_tonne INTEGER
                    CHECK (price_cents_per_tonne IS NULL
                        OR price_cents_per_tonne >= 0),
                value_cents INTEGER NOT NULL CHECK (value_cents >= 0),
                recovered_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','rejected')),
                created_by TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'recorded') = (decided_by IS NULL)),
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (decided_on IS NULL OR decided_on >= recovered_on),
                CHECK ((material = 'hazardous')
                    = (disposition = 'hazardous_treatment'))
            )
            """,
            "CREATE INDEX material_recoveries_batch_idx"
            " ON material_recoveries(batch_id, material, status)",
            """
            CREATE TABLE custody_transfers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES eol_batches(id),
                contract_id INTEGER NOT NULL
                    REFERENCES recycling_contracts(id),
                from_party TEXT NOT NULL,
                to_party TEXT NOT NULL,
                dispatched_on TEXT,
                received_on TEXT,
                dispatched_mass_grams INTEGER NOT NULL
                    CHECK (dispatched_mass_grams > 0),
                received_mass_grams INTEGER
                    CHECK (received_mass_grams IS NULL
                        OR received_mass_grams > 0),
                vehicle_ref TEXT NOT NULL DEFAULT '',
                seal_ref TEXT NOT NULL DEFAULT '',
                discrepancy_accepted INTEGER NOT NULL DEFAULT 0
                    CHECK (discrepancy_accepted IN (0, 1)),
                status TEXT NOT NULL CHECK (status IN
                    ('prepared','dispatched','received','rejected',
                     'cancelled')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (from_party != to_party),
                CHECK ((status IN ('dispatched','received','rejected'))
                    = (dispatched_on IS NOT NULL)),
                CHECK ((status = 'received') = (received_on IS NOT NULL)),
                CHECK ((received_on IS NULL)
                    = (received_mass_grams IS NULL)),
                CHECK ((received_on IS NULL) = (confirmed_by IS NULL)),
                CHECK (received_on IS NULL OR received_on >= dispatched_on)
            )
            """,
            "CREATE INDEX custody_transfers_batch_idx"
            " ON custody_transfers(batch_id, status, dispatched_on)",
            """
            CREATE TABLE hazardous_lots (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES eol_batches(id),
                hazard_class TEXT NOT NULL CHECK (hazard_class IN
                    ('lead','cadmium','selenium','oil','resin_dust',
                     'battery_electrolyte','other')),
                mass_grams INTEGER NOT NULL CHECK (mass_grams > 0),
                containment TEXT NOT NULL CHECK (containment IN
                    ('sealed_container','drum','ibc','bunded_area','other')),
                storage_location TEXT NOT NULL,
                identified_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('identified','contained','in_transit','treated',
                     'disposed','quarantined')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                disposal_ref TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status IN ('treated','disposed'))
                    = (closed_by IS NOT NULL)),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK (closed_on IS NULL OR closed_on >= identified_on),
                CHECK (status != 'disposed' OR disposal_ref != '')
            )
            """,
            "CREATE INDEX hazardous_lots_batch_idx"
            " ON hazardous_lots(batch_id, status, hazard_class)",
            """
            CREATE TABLE recycled_certificates (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES eol_batches(id),
                contract_id INTEGER NOT NULL
                    REFERENCES recycling_contracts(id),
                issuer TEXT NOT NULL,
                issued_on TEXT NOT NULL,
                input_mass_grams INTEGER NOT NULL
                    CHECK (input_mass_grams > 0),
                accounted_mass_grams INTEGER NOT NULL
                    CHECK (accounted_mass_grams >= 0),
                recovered_mass_grams INTEGER NOT NULL
                    CHECK (recovered_mass_grams >= 0),
                recovery_rate_bp INTEGER NOT NULL
                    CHECK (recovery_rate_bp >= 0
                        AND recovery_rate_bp <= 10000),
                recycled_content_bp INTEGER NOT NULL
                    CHECK (recycled_content_bp >= 0
                        AND recycled_content_bp <= 10000),
                meets_target INTEGER NOT NULL CHECK (meets_target IN (0, 1)),
                status TEXT NOT NULL CHECK (status IN
                    ('issued','verified','revoked')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                revoked_by TEXT,
                revoked_on TEXT,
                revoke_reason TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (recovered_mass_grams <= accounted_mass_grams),
                CHECK (accounted_mass_grams <= input_mass_grams),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'revoked') = (revoked_by IS NOT NULL)),
                CHECK ((revoked_by IS NULL) = (revoked_on IS NULL)),
                CHECK (status != 'revoked' OR revoke_reason != ''),
                CHECK (verified_on IS NULL OR verified_on >= issued_on),
                CHECK (revoked_on IS NULL OR revoked_on >= issued_on)
            )
            """,
            "CREATE INDEX recycled_certificates_batch_idx"
            " ON recycled_certificates(batch_id, status, issued_on)",
        ),
    ),
)
