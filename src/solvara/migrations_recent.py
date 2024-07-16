"""Recent schema migrations (versions 30+), split from migrations_final.

Append-only; schema.py concatenates early, mid, late, final and
recent tuples in version order and contiguity is checked on apply.
New migrations are appended here, never edited in place.
"""

from __future__ import annotations

RECENT_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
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
    (
        37,
        (
            """
            CREATE TABLE ldes_units (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('thermal','compressed_air','gravity','liquid_air',
                     'pumped_hydro','other')),
                medium TEXT NOT NULL CHECK (medium IN
                    ('molten_salt','steam','rock','compressed_air',
                     'liquid_air','water','raised_mass','other')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','commissioning','operating','maintenance',
                     'suspended','retired')),
                charge_power_w INTEGER NOT NULL CHECK (charge_power_w > 0),
                discharge_power_w INTEGER NOT NULL
                    CHECK (discharge_power_w > 0),
                nameplate_capacity_wh INTEGER NOT NULL
                    CHECK (nameplate_capacity_wh > 0),
                current_capacity_wh INTEGER NOT NULL
                    CHECK (current_capacity_wh > 0),
                stored_wh INTEGER NOT NULL CHECK (stored_wh >= 0),
                min_soc_bp INTEGER NOT NULL
                    CHECK (min_soc_bp BETWEEN 0 AND 9999),
                max_soc_bp INTEGER NOT NULL
                    CHECK (max_soc_bp BETWEEN 1 AND 10000),
                charge_efficiency_bp INTEGER NOT NULL
                    CHECK (charge_efficiency_bp BETWEEN 1 AND 10000),
                discharge_efficiency_bp INTEGER NOT NULL
                    CHECK (discharge_efficiency_bp BETWEEN 1 AND 10000),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (current_capacity_wh <= nameplate_capacity_wh),
                CHECK (stored_wh <= current_capacity_wh),
                CHECK (min_soc_bp < max_soc_bp),
                CHECK (stored_wh * 10000
                    >= min_soc_bp * current_capacity_wh),
                CHECK (stored_wh * 10000
                    <= max_soc_bp * current_capacity_wh)
            )
            """,
            "CREATE INDEX ldes_units_site_idx" " ON ldes_units(site_id, status, kind)",
            """
            CREATE TABLE ldes_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ldes_units(id),
                counterparty TEXT NOT NULL,
                contracted_power_w INTEGER NOT NULL
                    CHECK (contracted_power_w > 0),
                contracted_capacity_wh INTEGER NOT NULL
                    CHECK (contracted_capacity_wh > 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                monthly_fee_cents INTEGER NOT NULL
                    CHECK (monthly_fee_cents >= 0),
                availability_target_bp INTEGER NOT NULL
                    CHECK (availability_target_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK (status != 'draft' OR approved_by IS NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL))
            )
            """,
            "CREATE INDEX ldes_contracts_unit_idx" " ON ldes_contracts(unit_id, status, starts_on)",
            """
            CREATE TABLE ldes_cycles (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ldes_units(id),
                direction TEXT NOT NULL
                    CHECK (direction IN ('charge','discharge')),
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','active','completed','cancelled','failed')),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                planned_power_w INTEGER NOT NULL
                    CHECK (planned_power_w > 0),
                planned_energy_wh INTEGER NOT NULL
                    CHECK (planned_energy_wh > 0),
                planned_stored_delta_wh INTEGER NOT NULL
                    CHECK (planned_stored_delta_wh != 0),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 1 AND 10000),
                soc_before_bp INTEGER NOT NULL
                    CHECK (soc_before_bp BETWEEN 0 AND 10000),
                projected_soc_bp INTEGER NOT NULL
                    CHECK (projected_soc_bp BETWEEN 0 AND 10000),
                realised_energy_wh INTEGER
                    CHECK (realised_energy_wh >= 0),
                realised_stored_delta_wh INTEGER,
                final_soc_bp INTEGER
                    CHECK (final_soc_bp BETWEEN 0 AND 10000),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((direction = 'charge')
                    = (planned_stored_delta_wh > 0)),
                CHECK (realised_stored_delta_wh IS NULL
                    OR realised_stored_delta_wh = 0
                    OR (direction = 'charge')
                        = (realised_stored_delta_wh > 0)),
                CHECK ((status = 'completed')
                    = (realised_energy_wh IS NOT NULL)),
                CHECK ((status IN ('completed','cancelled','failed'))
                    = (closed_by IS NOT NULL)),
                CHECK ((closed_by IS NULL) = (closed_at IS NULL)),
                CHECK ((status = 'completed') = (final_soc_bp IS NOT NULL))
            )
            """,
            "CREATE INDEX ldes_cycles_unit_idx" " ON ldes_cycles(unit_id, status, starts_at)",
            """
            CREATE TABLE ldes_dispatches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ldes_units(id),
                contract_id INTEGER REFERENCES ldes_contracts(id),
                cycle_id INTEGER UNIQUE REFERENCES ldes_cycles(id),
                direction TEXT NOT NULL
                    CHECK (direction IN ('charge','discharge')),
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','dispatched','completed','cancelled',
                     'failed')),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                scheduled_power_w INTEGER NOT NULL
                    CHECK (scheduled_power_w > 0),
                scheduled_energy_wh INTEGER NOT NULL
                    CHECK (scheduled_energy_wh > 0),
                price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kwh >= 0),
                realised_energy_wh INTEGER
                    CHECK (realised_energy_wh >= 0),
                settled_milli_cents INTEGER,
                deviation_note TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                dispatched_by TEXT,
                dispatched_at TEXT,
                closed_by TEXT,
                closed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((status IN ('dispatched','completed','failed'))
                    = (dispatched_by IS NOT NULL)),
                CHECK ((dispatched_by IS NULL)
                    = (dispatched_at IS NULL)),
                CHECK ((status = 'completed')
                    = (realised_energy_wh IS NOT NULL)),
                CHECK ((status = 'completed')
                    = (settled_milli_cents IS NOT NULL)),
                CHECK ((status IN ('completed','cancelled','failed'))
                    = (closed_by IS NOT NULL)),
                CHECK ((closed_by IS NULL) = (closed_at IS NULL)),
                CHECK (cycle_id IS NULL OR status = 'completed')
            )
            """,
            "CREATE INDEX ldes_dispatches_unit_idx"
            " ON ldes_dispatches(unit_id, status, starts_at)",
            """
            CREATE TABLE ldes_augmentations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ldes_units(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('augmentation','refurbishment','capacity_test',
                     'degradation_assessment')),
                scheduled_on TEXT NOT NULL,
                completed_on TEXT,
                capacity_before_wh INTEGER
                    CHECK (capacity_before_wh > 0),
                capacity_after_wh INTEGER
                    CHECK (capacity_after_wh > 0),
                cost_cents INTEGER NOT NULL CHECK (cost_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','approved','in_progress','completed',
                     'cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                completed_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status != 'planned' OR approved_by IS NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL)
                    = (completed_on IS NULL)),
                CHECK ((status = 'completed')
                    = (capacity_after_wh IS NOT NULL)),
                CHECK ((status = 'completed')
                    = (capacity_before_wh IS NOT NULL)),
                CHECK (completed_on IS NULL
                    OR completed_on >= scheduled_on)
            )
            """,
            "CREATE INDEX ldes_augmentations_unit_idx"
            " ON ldes_augmentations(unit_id, status, scheduled_on)",
            """
            CREATE TABLE ldes_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ldes_units(id),
                read_at TEXT NOT NULL,
                measured_stored_wh INTEGER NOT NULL
                    CHECK (measured_stored_wh >= 0),
                book_stored_wh INTEGER NOT NULL
                    CHECK (book_stored_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL)
                    = (verified_at IS NULL))
            )
            """,
            "CREATE INDEX ldes_readings_unit_idx" " ON ldes_readings(unit_id, status, read_at)",
        ),
    ),
    (
        38,
        (
            """
            CREATE TABLE dual_use_plots (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                parcel_id INTEGER NOT NULL REFERENCES land_parcels(id),
                asset_id INTEGER REFERENCES assets(id),
                plot_kind TEXT NOT NULL CHECK (plot_kind IN
                    ('crop','livestock','mixed')),
                area_milli_ha INTEGER NOT NULL CHECK (area_milli_ha > 0),
                array_coverage_bp INTEGER NOT NULL
                    CHECK (array_coverage_bp BETWEEN 0 AND 10000),
                panel_height_milli_m INTEGER NOT NULL
                    CHECK (panel_height_milli_m > 0),
                min_light_bp INTEGER NOT NULL
                    CHECK (min_light_bp BETWEEN 0 AND 10000),
                target_moisture_bp INTEGER NOT NULL
                    CHECK (target_moisture_bp BETWEEN 0 AND 10000),
                min_yield_ratio_bp INTEGER NOT NULL
                    CHECK (min_yield_ratio_bp BETWEEN 0 AND 20000),
                landowner TEXT NOT NULL,
                revenue_share_bp INTEGER NOT NULL
                    CHECK (revenue_share_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (plot_kind != 'livestock' OR min_yield_ratio_bp = 0)
            )
            """,
            "CREATE INDEX dual_use_plots_parcel_idx"
            " ON dual_use_plots(parcel_id, status, plot_kind)",
            """
            CREATE TABLE crop_cycles (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plot_id INTEGER NOT NULL REFERENCES dual_use_plots(id),
                crop_name TEXT NOT NULL,
                season_year INTEGER NOT NULL
                    CHECK (season_year BETWEEN 1990 AND 2100),
                sown_on TEXT NOT NULL,
                expected_harvest_on TEXT NOT NULL,
                reference_yield_milli_t_ha INTEGER NOT NULL
                    CHECK (reference_yield_milli_t_ha > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','sown','growing','harvested',
                     'failed','cancelled')),
                harvested_on TEXT,
                actual_yield_milli_t_ha INTEGER
                    CHECK (actual_yield_milli_t_ha >= 0),
                created_by TEXT NOT NULL,
                harvested_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (expected_harvest_on > sown_on),
                CHECK ((status = 'harvested')
                    = (harvested_by IS NOT NULL)),
                CHECK ((harvested_by IS NULL)
                    = (harvested_on IS NULL)),
                CHECK ((status = 'harvested')
                    = (actual_yield_milli_t_ha IS NOT NULL)),
                CHECK (harvested_on IS NULL
                    OR harvested_on >= sown_on)
            )
            """,
            "CREATE INDEX crop_cycles_plot_idx" " ON crop_cycles(plot_id, status, season_year)",
            """
            CREATE TABLE light_schedules (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plot_id INTEGER NOT NULL REFERENCES dual_use_plots(id),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                tracker_mode TEXT NOT NULL CHECK (tracker_mode IN
                    ('fixed','single_axis','dual_axis','stow')),
                shade_bp INTEGER NOT NULL
                    CHECK (shade_bp BETWEEN 0 AND 10000),
                light_share_bp INTEGER NOT NULL
                    CHECK (light_share_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','superseded','cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK (light_share_bp + shade_bp <= 10000),
                CHECK (status != 'draft' OR approved_by IS NULL),
                CHECK (status NOT IN ('active','superseded')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (approved_on IS NULL
                    OR approved_on >= starts_on)
            )
            """,
            "CREATE INDEX light_schedules_plot_idx"
            " ON light_schedules(plot_id, status, starts_on)",
            """
            CREATE TABLE soil_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plot_id INTEGER NOT NULL REFERENCES dual_use_plots(id),
                recorded_on TEXT NOT NULL,
                moisture_bp INTEGER NOT NULL
                    CHECK (moisture_bp BETWEEN 0 AND 10000),
                irrigation_milli_mm INTEGER NOT NULL
                    CHECK (irrigation_milli_mm >= 0),
                rainfall_milli_mm INTEGER NOT NULL
                    CHECK (rainfall_milli_mm >= 0),
                soil_temp_milli_c INTEGER NOT NULL
                    CHECK (soil_temp_milli_c BETWEEN -40000 AND 80000),
                method TEXT NOT NULL CHECK (method IN
                    ('probe','manual','satellite')),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK (verified_on IS NULL
                    OR verified_on >= recorded_on)
            )
            """,
            "CREATE INDEX soil_records_plot_idx" " ON soil_records(plot_id, status, recorded_on)",
            """
            CREATE TABLE grazing_rotations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plot_id INTEGER NOT NULL REFERENCES dual_use_plots(id),
                paddock TEXT NOT NULL,
                livestock_type TEXT NOT NULL CHECK (livestock_type IN
                    ('sheep','cattle','goats','horses','pigs','other')),
                head_count INTEGER NOT NULL CHECK (head_count > 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL)
                    = (completed_on IS NULL)),
                CHECK (completed_on IS NULL
                    OR completed_on >= starts_on)
            )
            """,
            "CREATE INDEX grazing_rotations_plot_idx"
            " ON grazing_rotations(plot_id, status, starts_on)",
            """
            CREATE TABLE revenue_shares (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plot_id INTEGER NOT NULL REFERENCES dual_use_plots(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                gross_revenue_cents INTEGER NOT NULL
                    CHECK (gross_revenue_cents >= 0),
                crop_revenue_cents INTEGER NOT NULL
                    CHECK (crop_revenue_cents >= 0),
                share_bp INTEGER NOT NULL
                    CHECK (share_bp BETWEEN 0 AND 10000),
                landowner_due_cents INTEGER NOT NULL
                    CHECK (landowner_due_cents >= 0),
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
                CHECK (gross_revenue_cents + crop_revenue_cents > 0),
                CHECK (landowner_due_cents
                    <= gross_revenue_cents + crop_revenue_cents),
                CHECK (status != 'draft' OR confirmed_by IS NULL),
                CHECK (status NOT IN ('confirmed','settled')
                    OR confirmed_by IS NOT NULL),
                CHECK ((confirmed_by IS NULL)
                    = (confirmed_on IS NULL)),
                CHECK ((status = 'settled')
                    = (settled_by IS NOT NULL)),
                CHECK ((settled_by IS NULL) = (settled_on IS NULL)),
                CHECK (confirmed_on IS NULL
                    OR confirmed_on >= period_end),
                CHECK (settled_on IS NULL
                    OR settled_on >= confirmed_on)
            )
            """,
            "CREATE INDEX revenue_shares_plot_idx"
            " ON revenue_shares(plot_id, status, period_start)",
        ),
    ),
    (
        39,
        (
            """
            CREATE TABLE marine_vessels (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                vessel_kind TEXT NOT NULL CHECK (vessel_kind IN
                    ('ctv','sov','jackup','guard','supply')),
                operator TEXT NOT NULL,
                pob_capacity INTEGER NOT NULL CHECK (pob_capacity > 0),
                deck_area_milli_m2 INTEGER NOT NULL
                    CHECK (deck_area_milli_m2 >= 0),
                crane_capacity_kg INTEGER NOT NULL
                    CHECK (crane_capacity_kg >= 0),
                max_wave_milli_m INTEGER NOT NULL
                    CHECK (max_wave_milli_m > 0),
                max_wind_tenths_ms INTEGER NOT NULL
                    CHECK (max_wind_tenths_ms > 0),
                min_visibility_milli_km INTEGER NOT NULL
                    CHECK (min_visibility_milli_km >= 0),
                fuel_capacity_milli_l INTEGER NOT NULL
                    CHECK (fuel_capacity_milli_l > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','maintenance','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (vessel_kind != 'ctv' OR pob_capacity <= 60),
                CHECK (vessel_kind NOT IN ('jackup','supply')
                    OR crane_capacity_kg > 0)
            )
            """,
            "CREATE INDEX marine_vessels_site_idx"
            " ON marine_vessels(site_id, status, vessel_kind)",
            """
            CREATE TABLE marine_charters (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                vessel_id INTEGER NOT NULL REFERENCES marine_vessels(id),
                charterer TEXT NOT NULL,
                charter_kind TEXT NOT NULL CHECK (charter_kind IN
                    ('time','voyage','bareboat')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                day_rate_cents INTEGER NOT NULL CHECK (day_rate_cents > 0),
                offhire_rate_cents INTEGER NOT NULL
                    CHECK (offhire_rate_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','completed',
                     'settled','terminated')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                completed_on TEXT,
                offhire_days INTEGER
                    CHECK (offhire_days IS NULL OR offhire_days >= 0),
                settled_by TEXT,
                settled_on TEXT,
                settled_amount_cents INTEGER
                    CHECK (settled_amount_cents IS NULL
                        OR settled_amount_cents >= 0),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK (offhire_rate_cents <= day_rate_cents),
                CHECK (status != 'draft' OR approved_by IS NULL),
                CHECK (status NOT IN
                        ('active','suspended','completed','settled')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('completed','settled')
                    OR completed_on IS NOT NULL),
                CHECK ((completed_on IS NULL) = (offhire_days IS NULL)),
                CHECK (completed_on IS NULL OR completed_on >= starts_on),
                CHECK ((status = 'settled') = (settled_by IS NOT NULL)),
                CHECK ((settled_by IS NULL) = (settled_on IS NULL)),
                CHECK ((settled_by IS NULL)
                    = (settled_amount_cents IS NULL)),
                CHECK (settled_on IS NULL OR settled_on >= completed_on)
            )
            """,
            "CREATE INDEX marine_charters_vessel_idx"
            " ON marine_charters(vessel_id, status, starts_on)",
            """
            CREATE TABLE marine_weather_windows (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                vessel_id INTEGER REFERENCES marine_vessels(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                forecast_wave_milli_m INTEGER NOT NULL
                    CHECK (forecast_wave_milli_m >= 0),
                forecast_wind_tenths_ms INTEGER NOT NULL
                    CHECK (forecast_wind_tenths_ms >= 0),
                forecast_visibility_milli_km INTEGER NOT NULL
                    CHECK (forecast_visibility_milli_km >= 0),
                limit_wave_milli_m INTEGER NOT NULL
                    CHECK (limit_wave_milli_m > 0),
                limit_wind_tenths_ms INTEGER NOT NULL
                    CHECK (limit_wind_tenths_ms > 0),
                limit_visibility_milli_km INTEGER NOT NULL
                    CHECK (limit_visibility_milli_km >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('proposed','go','no_go','cancelled')),
                decision_reason TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK (status NOT IN ('go','no_go')
                    OR decided_by IS NOT NULL),
                CHECK (status != 'proposed' OR decided_by IS NULL),
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (status != 'no_go' OR decision_reason != ''),
                CHECK (status != 'go'
                    OR (forecast_wave_milli_m <= limit_wave_milli_m
                        AND forecast_wind_tenths_ms
                            <= limit_wind_tenths_ms
                        AND forecast_visibility_milli_km
                            >= limit_visibility_milli_km))
            )
            """,
            "CREATE INDEX marine_weather_windows_site_idx"
            " ON marine_weather_windows(site_id, status, starts_at)",
            """
            CREATE TABLE marine_transfers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                vessel_id INTEGER NOT NULL REFERENCES marine_vessels(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER REFERENCES assets(id),
                window_id INTEGER
                    REFERENCES marine_weather_windows(id),
                person_name TEXT NOT NULL,
                person_role TEXT NOT NULL CHECK (person_role IN
                    ('technician','supervisor','medic','visitor','crew')),
                direction TEXT NOT NULL CHECK (direction IN
                    ('embark','disembark')),
                method TEXT NOT NULL CHECK (method IN
                    ('boat_landing','gangway','helicopter','crane')),
                scheduled_at TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','boarded','completed',
                     'cancelled','aborted')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL)
                    = (completed_at IS NULL)),
                CHECK (completed_at IS NULL
                    OR completed_at >= scheduled_at)
            )
            """,
            "CREATE INDEX marine_transfers_vessel_idx"
            " ON marine_transfers(vessel_id, status, scheduled_at)",
            "CREATE INDEX marine_transfers_person_idx" " ON marine_transfers(person_name, status)",
            """
            CREATE TABLE marine_port_calls (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                vessel_id INTEGER NOT NULL REFERENCES marine_vessels(id),
                port_name TEXT NOT NULL,
                berth TEXT NOT NULL,
                purpose TEXT NOT NULL CHECK (purpose IN
                    ('crew_change','fuel','cargo','maintenance',
                     'shelter','inspection')),
                eta_at TEXT NOT NULL,
                etd_at TEXT NOT NULL,
                cargo_on_kg INTEGER NOT NULL CHECK (cargo_on_kg >= 0),
                cargo_off_kg INTEGER NOT NULL CHECK (cargo_off_kg >= 0),
                fuel_bunkered_milli_l INTEGER NOT NULL
                    CHECK (fuel_bunkered_milli_l >= 0),
                waste_off_kg INTEGER NOT NULL CHECK (waste_off_kg >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','berthed','departed','cancelled')),
                created_by TEXT NOT NULL,
                berthed_at TEXT,
                departed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (etd_at > eta_at),
                CHECK (status NOT IN ('berthed','departed')
                    OR berthed_at IS NOT NULL),
                CHECK (status NOT IN ('scheduled','cancelled')
                    OR berthed_at IS NULL),
                CHECK ((status = 'departed')
                    = (departed_at IS NOT NULL)),
                CHECK (berthed_at IS NULL OR berthed_at >= eta_at),
                CHECK (departed_at IS NULL
                    OR departed_at >= berthed_at),
                CHECK (purpose != 'fuel'
                    OR fuel_bunkered_milli_l > 0),
                CHECK (purpose != 'cargo'
                    OR cargo_on_kg + cargo_off_kg > 0)
            )
            """,
            "CREATE INDEX marine_port_calls_vessel_idx"
            " ON marine_port_calls(vessel_id, status, eta_at)",
            """
            CREATE TABLE marine_permits (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                vessel_id INTEGER REFERENCES marine_vessels(id),
                permit_kind TEXT NOT NULL CHECK (permit_kind IN
                    ('marine_operations','diving','lifting',
                     'cable_work','exclusion_zone','helicopter_ops')),
                authority TEXT NOT NULL,
                reference TEXT NOT NULL,
                valid_from TEXT NOT NULL,
                valid_to TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','revoked')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (valid_to > valid_from),
                CHECK (permit_kind NOT IN
                        ('diving','lifting','helicopter_ops')
                    OR vessel_id IS NOT NULL),
                CHECK (status != 'draft' OR approved_by IS NULL),
                CHECK (status NOT IN ('active','suspended','expired')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (approved_on IS NULL
                    OR approved_on <= valid_to)
            )
            """,
            "CREATE INDEX marine_permits_site_idx"
            " ON marine_permits(site_id, status, valid_from)",
            """
            CREATE TABLE marine_incidents (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                vessel_id INTEGER NOT NULL REFERENCES marine_vessels(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                incident_kind TEXT NOT NULL CHECK (incident_kind IN
                    ('collision','grounding','person_overboard',
                     'medical','fire','pollution','near_miss',
                     'equipment_failure')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                occurred_at TEXT NOT NULL,
                description TEXT NOT NULL,
                persons_involved INTEGER NOT NULL
                    CHECK (persons_involved >= 0),
                lost_time_milli_hours INTEGER NOT NULL
                    CHECK (lost_time_milli_hours >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('reported','investigating','root_cause','closed')),
                root_cause TEXT NOT NULL DEFAULT '',
                corrective_action TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (incident_kind != 'person_overboard'
                    OR persons_involved >= 1),
                CHECK (incident_kind != 'near_miss'
                    OR lost_time_milli_hours = 0),
                CHECK (status NOT IN ('root_cause','closed')
                    OR root_cause != ''),
                CHECK (status != 'closed'
                    OR corrective_action != ''),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL))
            )
            """,
            "CREATE INDEX marine_incidents_vessel_idx"
            " ON marine_incidents(vessel_id, status, occurred_at)",
            """
            CREATE TABLE marine_fuel_logs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                vessel_id INTEGER NOT NULL REFERENCES marine_vessels(id),
                recorded_on TEXT NOT NULL,
                fuel_kind TEXT NOT NULL CHECK (fuel_kind IN
                    ('marine_diesel','hvo','methanol','lng')),
                quantity_milli_l INTEGER NOT NULL
                    CHECK (quantity_milli_l > 0),
                distance_milli_nm INTEGER NOT NULL
                    CHECK (distance_milli_nm >= 0),
                operating_milli_hours INTEGER NOT NULL
                    CHECK (operating_milli_hours > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK (verified_on IS NULL
                    OR verified_on >= recorded_on)
            )
            """,
            "CREATE INDEX marine_fuel_logs_vessel_idx"
            " ON marine_fuel_logs(vessel_id, status, recorded_on)",
        ),
    ),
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
    (
        43,
        (
            """
            CREATE TABLE csp_plants (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                technology TEXT NOT NULL CHECK (technology IN
                    ('tower','trough','fresnel','dish')),
                rated_power_w INTEGER NOT NULL CHECK (rated_power_w > 0),
                thermal_capacity_w INTEGER NOT NULL
                    CHECK (thermal_capacity_w > 0),
                aperture_area_milli_m2 INTEGER NOT NULL
                    CHECK (aperture_area_milli_m2 > 0),
                design_dni_w_m2 INTEGER NOT NULL
                    CHECK (design_dni_w_m2 BETWEEN 1 AND 1500),
                cold_temp_tenths_c INTEGER NOT NULL
                    CHECK (cold_temp_tenths_c BETWEEN -500 AND 12000),
                hot_temp_tenths_c INTEGER NOT NULL
                    CHECK (hot_temp_tenths_c BETWEEN -500 AND 12000),
                min_load_bp INTEGER NOT NULL
                    CHECK (min_load_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','commissioning','operating',
                     'maintenance','decommissioned')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (thermal_capacity_w > rated_power_w),
                CHECK (hot_temp_tenths_c > cold_temp_tenths_c)
            )
            """,
            "CREATE INDEX csp_plants_site_idx" " ON csp_plants(site_id, status, technology)",
            """
            CREATE TABLE heliostat_fields (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES csp_plants(id),
                mirror_count INTEGER NOT NULL CHECK (mirror_count > 0),
                mirror_area_milli_m2 INTEGER NOT NULL
                    CHECK (mirror_area_milli_m2 > 0),
                reflectivity_target_bp INTEGER NOT NULL
                    CHECK (reflectivity_target_bp BETWEEN 1 AND 10000),
                wash_interval_days INTEGER NOT NULL
                    CHECK (wash_interval_days > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX heliostat_fields_plant_idx" " ON heliostat_fields(plant_id, status)",
            """
            CREATE TABLE csp_receivers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES csp_plants(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('external','tubular','volumetric')),
                rated_thermal_w INTEGER NOT NULL
                    CHECK (rated_thermal_w > 0),
                max_temp_tenths_c INTEGER NOT NULL
                    CHECK (max_temp_tenths_c BETWEEN 0 AND 12000),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX csp_receivers_plant_idx" " ON csp_receivers(plant_id, status, kind)",
            """
            CREATE TABLE thermal_storage_units (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES csp_plants(id),
                medium TEXT NOT NULL CHECK (medium IN
                    ('molten_salt','thermal_oil','concrete',
                     'phase_change','steam_accumulator')),
                capacity_thermal_wh INTEGER NOT NULL
                    CHECK (capacity_thermal_wh > 0),
                stored_thermal_wh INTEGER NOT NULL DEFAULT 0
                    CHECK (stored_thermal_wh >= 0),
                charge_rate_w INTEGER NOT NULL CHECK (charge_rate_w > 0),
                discharge_rate_w INTEGER NOT NULL
                    CHECK (discharge_rate_w > 0),
                hot_tank_capacity_kg INTEGER NOT NULL
                    CHECK (hot_tank_capacity_kg >= 0),
                cold_tank_capacity_kg INTEGER NOT NULL
                    CHECK (cold_tank_capacity_kg >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (stored_thermal_wh <= capacity_thermal_wh),
                CHECK (medium != 'molten_salt'
                    OR (hot_tank_capacity_kg > 0
                        AND cold_tank_capacity_kg > 0))
            )
            """,
            "CREATE INDEX thermal_storage_units_plant_idx"
            " ON thermal_storage_units(plant_id, status, medium)",
            """
            CREATE TABLE csp_fluid_stocks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES csp_plants(id),
                fluid_kind TEXT NOT NULL CHECK (fluid_kind IN
                    ('nitrate_salt','synthetic_oil','silicone_oil',
                     'steam_water')),
                capacity_kg INTEGER NOT NULL CHECK (capacity_kg > 0),
                inventory_kg INTEGER NOT NULL DEFAULT 0
                    CHECK (inventory_kg >= 0),
                min_level_kg INTEGER NOT NULL CHECK (min_level_kg >= 0),
                unit_cost_cents_per_kg INTEGER NOT NULL
                    CHECK (unit_cost_cents_per_kg >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (inventory_kg <= capacity_kg),
                CHECK (min_level_kg <= capacity_kg)
            )
            """,
            "CREATE INDEX csp_fluid_stocks_plant_idx"
            " ON csp_fluid_stocks(plant_id, status, fluid_kind)",
            """
            CREATE TABLE csp_fluid_movements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                stock_id INTEGER NOT NULL REFERENCES csp_fluid_stocks(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('receipt','issue','return','loss')),
                quantity_kg INTEGER NOT NULL CHECK (quantity_kg > 0),
                occurred_on TEXT NOT NULL,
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
                CHECK (verified_on IS NULL OR verified_on >= occurred_on)
            )
            """,
            "CREATE INDEX csp_fluid_movements_stock_idx"
            " ON csp_fluid_movements(stock_id, status, occurred_on)",
            """
            CREATE TABLE thermal_dispatches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES csp_plants(id),
                storage_id INTEGER NOT NULL
                    REFERENCES thermal_storage_units(id),
                receiver_id INTEGER REFERENCES csp_receivers(id),
                mode TEXT NOT NULL CHECK (mode IN ('charge','discharge')),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                thermal_wh INTEGER NOT NULL CHECK (thermal_wh > 0),
                electric_wh INTEGER NOT NULL CHECK (electric_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','executed','cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                executed_by TEXT,
                executed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK (mode != 'charge' OR electric_wh = 0),
                CHECK (mode != 'discharge'
                    OR (electric_wh > 0 AND electric_wh <= thermal_wh)),
                CHECK (status NOT IN ('approved','executed')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK ((status = 'executed') = (executed_by IS NOT NULL)),
                CHECK ((executed_by IS NULL) = (executed_on IS NULL)),
                CHECK (executed_on IS NULL OR executed_on >= approved_on)
            )
            """,
            "CREATE INDEX thermal_dispatches_storage_idx"
            " ON thermal_dispatches(storage_id, status, starts_at)",
            "CREATE INDEX thermal_dispatches_plant_idx"
            " ON thermal_dispatches(plant_id, status, starts_at)",
            """
            CREATE TABLE mirror_washes (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                field_id INTEGER NOT NULL REFERENCES heliostat_fields(id),
                method TEXT NOT NULL CHECK (method IN
                    ('wet','dry','robotic_wet','robotic_dry','manual')),
                planned_mirrors INTEGER NOT NULL
                    CHECK (planned_mirrors > 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','in_progress','completed',
                     'cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                completed_by TEXT,
                completed_on TEXT,
                washed_mirrors INTEGER CHECK (washed_mirrors > 0),
                water_milli_l INTEGER CHECK (water_milli_l >= 0),
                cost_cents INTEGER CHECK (cost_cents >= 0),
                reflectivity_before_bp INTEGER
                    CHECK (reflectivity_before_bp BETWEEN 0 AND 10000),
                reflectivity_after_bp INTEGER
                    CHECK (reflectivity_after_bp BETWEEN 0 AND 10000),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on >= starts_on),
                CHECK (planned_mirrors > 0),
                CHECK (status IN ('draft','cancelled')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed')
                    = (washed_mirrors IS NOT NULL)),
                CHECK ((washed_mirrors IS NULL)
                    = (water_milli_l IS NULL)),
                CHECK ((washed_mirrors IS NULL) = (cost_cents IS NULL)),
                CHECK ((washed_mirrors IS NULL)
                    = (reflectivity_before_bp IS NULL)),
                CHECK ((washed_mirrors IS NULL)
                    = (reflectivity_after_bp IS NULL)),
                CHECK (washed_mirrors IS NULL
                    OR washed_mirrors <= planned_mirrors),
                CHECK (method NOT IN ('dry','robotic_dry')
                    OR water_milli_l IS NULL OR water_milli_l = 0),
                CHECK (method NOT IN ('wet','robotic_wet')
                    OR water_milli_l IS NULL OR water_milli_l > 0),
                CHECK (reflectivity_after_bp IS NULL
                    OR reflectivity_after_bp >= reflectivity_before_bp),
                CHECK (completed_on IS NULL
                    OR completed_on >= starts_on)
            )
            """,
            "CREATE INDEX mirror_washes_field_idx" " ON mirror_washes(field_id, status, starts_on)",
            """
            CREATE TABLE reflectivity_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                field_id INTEGER NOT NULL REFERENCES heliostat_fields(id),
                recorded_on TEXT NOT NULL,
                measured_bp INTEGER NOT NULL
                    CHECK (measured_bp BETWEEN 0 AND 10000),
                sample_count INTEGER NOT NULL CHECK (sample_count > 0),
                method TEXT NOT NULL CHECK (method IN
                    ('portable_reflectometer','lab_sample',
                     'visual_estimate')),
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
                CHECK (verified_on IS NULL
                    OR verified_on >= recorded_on)
            )
            """,
            "CREATE INDEX reflectivity_readings_field_idx"
            " ON reflectivity_readings(field_id, status, recorded_on)",
            """
            CREATE TABLE csp_output_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES csp_plants(id),
                period_on TEXT NOT NULL,
                solar_thermal_wh INTEGER NOT NULL
                    CHECK (solar_thermal_wh > 0),
                electric_wh INTEGER NOT NULL CHECK (electric_wh >= 0),
                auxiliary_wh INTEGER NOT NULL
                    CHECK (auxiliary_wh >= 0),
                operating_minutes INTEGER NOT NULL
                    CHECK (operating_minutes BETWEEN 0 AND 1440),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (electric_wh <= solar_thermal_wh),
                CHECK (status NOT IN ('confirmed','locked')
                    OR confirmed_by IS NOT NULL),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (confirmed_on IS NULL
                    OR confirmed_on >= period_on)
            )
            """,
            "CREATE INDEX csp_output_records_plant_idx"
            " ON csp_output_records(plant_id, status, period_on)",
        ),
    ),
    (
        44,
        (
            """
            CREATE TABLE cs_gardens (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                capacity_w INTEGER NOT NULL CHECK (capacity_w > 0),
                share_unit_w INTEGER NOT NULL CHECK (share_unit_w > 0),
                low_income_carveout_bp INTEGER NOT NULL
                    CHECK (low_income_carveout_bp BETWEEN 0 AND 10000),
                max_subscriber_bp INTEGER NOT NULL
                    CHECK (max_subscriber_bp BETWEEN 1 AND 10000),
                credit_rate_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (credit_rate_micro_cents_per_kwh >= 0),
                fee_cents_per_share_month INTEGER NOT NULL
                    CHECK (fee_cents_per_share_month >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','open','suspended','closed','retired')),
                opened_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (capacity_w % share_unit_w = 0),
                CHECK (status = 'draft' OR opened_on IS NOT NULL
                    OR status = 'retired')
            )
            """,
            "CREATE INDEX cs_gardens_site_idx ON cs_gardens(site_id, status)",
            """
            CREATE TABLE cs_subscribers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('residential','commercial','low_income','nonprofit',
                     'municipal')),
                utility_account TEXT NOT NULL UNIQUE,
                email TEXT NOT NULL CHECK (email LIKE '%@%'),
                service_address TEXT NOT NULL,
                income_verified INTEGER NOT NULL DEFAULT 0
                    CHECK (income_verified IN (0, 1)),
                status TEXT NOT NULL CHECK (status IN
                    ('pending','verified','suspended','closed')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (kind = 'low_income' OR income_verified = 0),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK (status != 'pending' OR verified_by IS NULL),
                CHECK (status NOT IN ('verified','suspended')
                    OR verified_by IS NOT NULL)
            )
            """,
            "CREATE INDEX cs_subscribers_status_idx" " ON cs_subscribers(status, kind)",
            """
            CREATE TABLE cs_subscriptions (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                garden_id INTEGER NOT NULL REFERENCES cs_gardens(id),
                subscriber_id INTEGER NOT NULL
                    REFERENCES cs_subscribers(id),
                shares INTEGER NOT NULL CHECK (shares > 0),
                share_unit_w INTEGER NOT NULL CHECK (share_unit_w > 0),
                fee_cents_per_share_month INTEGER NOT NULL
                    CHECK (fee_cents_per_share_month >= 0),
                credit_rate_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (credit_rate_micro_cents_per_kwh >= 0),
                is_low_income INTEGER NOT NULL CHECK (is_low_income IN (0, 1)),
                status TEXT NOT NULL CHECK (status IN
                    ('pending','active','suspended','churned',
                     'transferred','cancelled')),
                starts_on TEXT NOT NULL,
                ends_on TEXT,
                activated_by TEXT,
                activated_on TEXT,
                ended_on TEXT,
                end_reason TEXT NOT NULL DEFAULT '',
                transferred_from_code TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on IS NULL OR ends_on > starts_on),
                CHECK ((activated_by IS NULL) = (activated_on IS NULL)),
                CHECK (status NOT IN ('pending','cancelled')
                    OR activated_by IS NULL),
                CHECK (status IN ('pending','cancelled')
                    OR activated_by IS NOT NULL),
                CHECK (activated_on IS NULL OR activated_on >= starts_on),
                CHECK ((status IN ('churned','transferred','cancelled'))
                    = (ended_on IS NOT NULL)),
                CHECK ((ended_on IS NULL) = (end_reason = '')),
                CHECK (ended_on IS NULL OR ended_on >= starts_on)
            )
            """,
            "CREATE UNIQUE INDEX cs_subscriptions_live_idx"
            " ON cs_subscriptions(garden_id, subscriber_id)"
            " WHERE status IN ('pending','active','suspended')",
            "CREATE INDEX cs_subscriptions_garden_idx" " ON cs_subscriptions(garden_id, status)",
            """
            CREATE TABLE cs_waitlist (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                garden_id INTEGER NOT NULL REFERENCES cs_gardens(id),
                subscriber_id INTEGER NOT NULL
                    REFERENCES cs_subscribers(id),
                requested_shares INTEGER NOT NULL
                    CHECK (requested_shares > 0),
                joined_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('waiting','offered','accepted','declined','expired',
                     'withdrawn')),
                offered_on TEXT,
                offer_expires_on TEXT,
                decided_on TEXT,
                subscription_code TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status != 'waiting' OR offered_on IS NULL),
                CHECK (status NOT IN ('offered','accepted','declined',
                    'expired') OR offered_on IS NOT NULL),
                CHECK ((offered_on IS NULL) = (offer_expires_on IS NULL)),
                CHECK (offer_expires_on IS NULL
                    OR offer_expires_on > offered_on),
                CHECK (offered_on IS NULL OR offered_on >= joined_on),
                CHECK ((status IN ('accepted','declined','expired',
                    'withdrawn')) = (decided_on IS NOT NULL)),
                CHECK (decided_on IS NULL OR decided_on >= joined_on),
                CHECK ((status = 'accepted')
                    = (subscription_code IS NOT NULL))
            )
            """,
            "CREATE UNIQUE INDEX cs_waitlist_live_idx"
            " ON cs_waitlist(garden_id, subscriber_id)"
            " WHERE status IN ('waiting','offered')",
            "CREATE INDEX cs_waitlist_garden_idx" " ON cs_waitlist(garden_id, status, joined_on)",
            """
            CREATE TABLE cs_periods (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                garden_id INTEGER NOT NULL REFERENCES cs_gardens(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                generated_wh INTEGER NOT NULL CHECK (generated_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','allocated','settled','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                allocated_by TEXT,
                allocated_on TEXT,
                settled_by TEXT,
                settled_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((allocated_by IS NULL) = (allocated_on IS NULL)),
                CHECK ((settled_by IS NULL) = (settled_on IS NULL)),
                CHECK (status != 'draft' OR confirmed_by IS NULL),
                CHECK (status NOT IN ('confirmed','allocated','settled')
                    OR confirmed_by IS NOT NULL),
                CHECK (status NOT IN ('allocated','settled')
                    OR allocated_by IS NOT NULL),
                CHECK (status NOT IN ('draft','confirmed','void')
                    OR allocated_by IS NULL),
                CHECK ((status = 'settled') = (settled_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_end),
                CHECK (allocated_on IS NULL OR allocated_on >= confirmed_on),
                CHECK (settled_on IS NULL OR settled_on >= allocated_on)
            )
            """,
            "CREATE UNIQUE INDEX cs_periods_live_idx"
            " ON cs_periods(garden_id, period_start, period_end)"
            " WHERE status != 'void'",
            "CREATE INDEX cs_periods_garden_idx" " ON cs_periods(garden_id, status, period_start)",
            """
            CREATE TABLE cs_bill_credits (
                id INTEGER PRIMARY KEY,
                period_id INTEGER NOT NULL REFERENCES cs_periods(id),
                subscription_id INTEGER NOT NULL
                    REFERENCES cs_subscriptions(id),
                shares INTEGER NOT NULL CHECK (shares > 0),
                allocated_wh INTEGER NOT NULL CHECK (allocated_wh >= 0),
                credit_cents INTEGER NOT NULL CHECK (credit_cents >= 0),
                fee_cents INTEGER NOT NULL CHECK (fee_cents >= 0),
                net_cents INTEGER NOT NULL,
                applied_cents INTEGER NOT NULL DEFAULT 0
                    CHECK (applied_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('pending','settled','partially_applied','applied',
                     'void')),
                applied_on TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (period_id, subscription_id),
                CHECK (net_cents = credit_cents - fee_cents),
                CHECK (applied_cents = 0
                    OR (net_cents > 0 AND applied_cents <= net_cents)),
                CHECK (status NOT IN ('pending','settled','void')
                    OR applied_cents = 0),
                CHECK (status != 'partially_applied'
                    OR (applied_cents > 0 AND applied_cents < net_cents)),
                CHECK (status != 'applied'
                    OR (net_cents > 0 AND applied_cents = net_cents)),
                CHECK ((applied_cents > 0) = (applied_on IS NOT NULL))
            )
            """,
            "CREATE INDEX cs_bill_credits_subscription_idx"
            " ON cs_bill_credits(subscription_id, status)",
            "CREATE INDEX cs_bill_credits_period_idx" " ON cs_bill_credits(period_id, status)",
        ),
    ),
    (
        45,
        (
            """
            CREATE TABLE dh_networks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                generation TEXT NOT NULL CHECK (generation IN
                    ('2g','3g','4g','5g')),
                capacity_w INTEGER NOT NULL CHECK (capacity_w > 0),
                design_supply_tenths_c INTEGER NOT NULL
                    CHECK (design_supply_tenths_c BETWEEN 200 AND 2000),
                design_return_tenths_c INTEGER NOT NULL
                    CHECK (design_return_tenths_c BETWEEN 0 AND 1500),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar > 0),
                loss_target_bp INTEGER NOT NULL
                    CHECK (loss_target_bp BETWEEN 1 AND 5000),
                heat_price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (heat_price_micro_cents_per_kwh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (design_supply_tenths_c
                    >= design_return_tenths_c + 100),
                CHECK (status NOT IN ('active','suspended')
                    OR commissioned_on IS NOT NULL)
            )
            """,
            "CREATE INDEX dh_networks_site_idx ON dh_networks(site_id, status)",
            """
            CREATE TABLE dh_substations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                network_id INTEGER NOT NULL REFERENCES dh_networks(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('customer','booster','pumping')),
                contracted_w INTEGER NOT NULL CHECK (contracted_w > 0),
                design_supply_tenths_c INTEGER NOT NULL,
                design_return_tenths_c INTEGER NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (design_supply_tenths_c
                    >= design_return_tenths_c + 50)
            )
            """,
            "CREATE INDEX dh_substations_network_idx"
            " ON dh_substations(network_id, status, kind)",
            """
            CREATE TABLE dh_exchangers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                substation_id INTEGER NOT NULL
                    REFERENCES dh_substations(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('plate','shell_tube','brazed_plate')),
                rated_w INTEGER NOT NULL CHECK (rated_w > 0),
                approach_tenths_c INTEGER NOT NULL
                    CHECK (approach_tenths_c BETWEEN 1 AND 500),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 5000 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX dh_exchangers_substation_idx" " ON dh_exchangers(substation_id, status)",
            """
            CREATE TABLE dh_heat_sources (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                network_id INTEGER NOT NULL REFERENCES dh_networks(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('waste_heat','geothermal','biomass','heat_pump',
                     'boiler','solar_thermal','electric_boiler')),
                capacity_w INTEGER NOT NULL CHECK (capacity_w > 0),
                supply_tenths_c INTEGER NOT NULL
                    CHECK (supply_tenths_c BETWEEN 200 AND 2000),
                min_output_bp INTEGER NOT NULL
                    CHECK (min_output_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX dh_heat_sources_network_idx"
            " ON dh_heat_sources(network_id, status, kind)",
            """
            CREATE TABLE dh_storage_tanks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                network_id INTEGER NOT NULL REFERENCES dh_networks(id),
                name TEXT NOT NULL,
                volume_milli_m3 INTEGER NOT NULL
                    CHECK (volume_milli_m3 > 0),
                capacity_wh INTEGER NOT NULL CHECK (capacity_wh > 0),
                stored_wh INTEGER NOT NULL DEFAULT 0
                    CHECK (stored_wh >= 0 AND stored_wh <= capacity_wh),
                max_charge_w INTEGER NOT NULL CHECK (max_charge_w > 0),
                max_discharge_w INTEGER NOT NULL
                    CHECK (max_discharge_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX dh_storage_tanks_network_idx" " ON dh_storage_tanks(network_id, status)",
            """
            CREATE TABLE dh_storage_moves (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                tank_id INTEGER NOT NULL REFERENCES dh_storage_tanks(id),
                kind TEXT NOT NULL CHECK (kind IN ('charge','discharge')),
                energy_wh INTEGER NOT NULL CHECK (energy_wh > 0),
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
            "CREATE INDEX dh_storage_moves_tank_idx"
            " ON dh_storage_moves(tank_id, status, occurred_on)",
            """
            CREATE TABLE dh_heat_meters (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                substation_id INTEGER NOT NULL
                    REFERENCES dh_substations(id),
                serial TEXT NOT NULL UNIQUE,
                kind TEXT NOT NULL CHECK (kind IN
                    ('ultrasonic','electromagnetic','mechanical')),
                multiplier INTEGER NOT NULL CHECK (multiplier > 0),
                installed_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('active','faulty','retired')),
                retired_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'retired') = (retired_on IS NOT NULL)),
                CHECK (retired_on IS NULL OR retired_on >= installed_on)
            )
            """,
            "CREATE INDEX dh_heat_meters_substation_idx"
            " ON dh_heat_meters(substation_id, status)",
            """
            CREATE TABLE dh_meter_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                meter_id INTEGER NOT NULL REFERENCES dh_heat_meters(id),
                read_on TEXT NOT NULL,
                cumulative_wh INTEGER NOT NULL CHECK (cumulative_wh >= 0),
                supply_tenths_c INTEGER NOT NULL,
                return_tenths_c INTEGER NOT NULL,
                flow_milli_m3 INTEGER NOT NULL CHECK (flow_milli_m3 >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (supply_tenths_c > return_tenths_c),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= read_on)
            )
            """,
            "CREATE UNIQUE INDEX dh_meter_readings_live_idx"
            " ON dh_meter_readings(meter_id, read_on) WHERE status != 'void'",
            "CREATE INDEX dh_meter_readings_meter_idx"
            " ON dh_meter_readings(meter_id, status, read_on)",
            """
            CREATE TABLE dh_regimes (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                network_id INTEGER NOT NULL REFERENCES dh_networks(id),
                name TEXT NOT NULL,
                season TEXT NOT NULL CHECK (season IN
                    ('heating','shoulder','summer')),
                supply_tenths_c INTEGER NOT NULL,
                return_tenths_c INTEGER NOT NULL,
                effective_from TEXT NOT NULL,
                effective_to TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (supply_tenths_c >= return_tenths_c + 50),
                CHECK (effective_to > effective_from)
            )
            """,
            "CREATE INDEX dh_regimes_network_idx"
            " ON dh_regimes(network_id, season, status, effective_from)",
            """
            CREATE TABLE dh_daily_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                network_id INTEGER NOT NULL REFERENCES dh_networks(id),
                period_on TEXT NOT NULL,
                supplied_wh INTEGER NOT NULL CHECK (supplied_wh >= 0),
                delivered_wh INTEGER NOT NULL CHECK (delivered_wh >= 0),
                peak_w INTEGER NOT NULL CHECK (peak_w >= 0),
                avg_supply_tenths_c INTEGER NOT NULL,
                avg_return_tenths_c INTEGER NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (delivered_wh <= supplied_wh),
                CHECK (avg_supply_tenths_c > avg_return_tenths_c),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (status = 'draft' OR confirmed_by IS NOT NULL),
                CHECK (status != 'draft' OR confirmed_by IS NULL),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_on)
            )
            """,
            "CREATE UNIQUE INDEX dh_daily_records_day_idx"
            " ON dh_daily_records(network_id, period_on)",
            "CREATE INDEX dh_daily_records_network_idx"
            " ON dh_daily_records(network_id, status, period_on)",
            """
            CREATE TABLE dh_peak_shaves (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                network_id INTEGER NOT NULL REFERENCES dh_networks(id),
                tank_id INTEGER NOT NULL REFERENCES dh_storage_tanks(id),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                target_reduction_w INTEGER NOT NULL
                    CHECK (target_reduction_w > 0),
                planned_wh INTEGER NOT NULL CHECK (planned_wh > 0),
                actual_wh INTEGER CHECK (actual_wh > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','approved','executed','cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                executed_by TEXT,
                executed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on >= starts_on),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK ((executed_by IS NULL) = (executed_on IS NULL)),
                CHECK (status NOT IN ('approved','executed')
                    OR approved_by IS NOT NULL),
                CHECK ((status = 'executed') = (executed_by IS NOT NULL)),
                CHECK ((status = 'executed') = (actual_wh IS NOT NULL)),
                CHECK (approved_on IS NULL OR approved_on <= ends_on),
                CHECK (executed_on IS NULL
                    OR (executed_on >= starts_on AND executed_on <= ends_on))
            )
            """,
            "CREATE INDEX dh_peak_shaves_network_idx"
            " ON dh_peak_shaves(network_id, status, starts_on)",
            "CREATE INDEX dh_peak_shaves_tank_idx" " ON dh_peak_shaves(tank_id, status, starts_on)",
            """
            CREATE TABLE dh_isolations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                network_id INTEGER NOT NULL REFERENCES dh_networks(id),
                substation_id INTEGER REFERENCES dh_substations(id),
                reason TEXT NOT NULL,
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','completed','cancelled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX dh_isolations_network_idx"
            " ON dh_isolations(network_id, status, starts_on)",
            "CREATE INDEX dh_isolations_substation_idx"
            " ON dh_isolations(substation_id, status, starts_on)",
            """
            CREATE TABLE dh_seasonal_plans (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                network_id INTEGER NOT NULL REFERENCES dh_networks(id),
                season TEXT NOT NULL CHECK (season IN
                    ('heating','shoulder','summer')),
                year INTEGER NOT NULL CHECK (year BETWEEN 2000 AND 2200),
                forecast_demand_wh INTEGER NOT NULL
                    CHECK (forecast_demand_wh >= 0),
                forecast_peak_w INTEGER NOT NULL
                    CHECK (forecast_peak_w > 0),
                planned_supply_tenths_c INTEGER NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','locked')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status = 'draft' OR approved_by IS NOT NULL),
                CHECK (status != 'draft' OR approved_by IS NULL)
            )
            """,
            "CREATE UNIQUE INDEX dh_seasonal_plans_season_idx"
            " ON dh_seasonal_plans(network_id, season, year)",
            "CREATE INDEX dh_seasonal_plans_network_idx"
            " ON dh_seasonal_plans(network_id, status, year)",
        ),
    ),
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
    (
        49,
        (
            """
            CREATE TABLE retrofit_buildings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('office','retail','warehouse','school','hospital',
                     'residential','industrial','mixed_use','other')),
                floor_area_m2 INTEGER NOT NULL CHECK (floor_area_m2 > 0),
                year_built INTEGER NOT NULL
                    CHECK (year_built BETWEEN 1600 AND 2100),
                baseline_energy_wh INTEGER NOT NULL
                    CHECK (baseline_energy_wh >= 0),
                baseline_year INTEGER NOT NULL
                    CHECK (baseline_year BETWEEN 1990 AND 2100),
                heating_fuel TEXT NOT NULL CHECK (heating_fuel IN
                    ('gas','electric','oil','district_heat','heat_pump',
                     'biomass','other')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                opened_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'draft') = (opened_on IS NULL))
            )
            """,
            "CREATE INDEX retrofit_buildings_site_idx" " ON retrofit_buildings(site_id, status)",
            """
            CREATE TABLE retrofit_audits (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                audit_level TEXT NOT NULL CHECK (audit_level IN
                    ('walkthrough','detailed','investment_grade')),
                auditor TEXT NOT NULL,
                audited_on TEXT NOT NULL,
                baseline_wh INTEGER NOT NULL CHECK (baseline_wh > 0),
                recommended_saving_bp INTEGER NOT NULL
                    CHECK (recommended_saving_bp BETWEEN 0 AND 10000),
                cost_cents INTEGER NOT NULL CHECK (cost_cents >= 0),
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
                CHECK (verified_on IS NULL OR verified_on >= audited_on)
            )
            """,
            "CREATE INDEX retrofit_audits_building_idx"
            " ON retrofit_audits(building_id, status, audited_on)",
            """
            CREATE TABLE retrofit_measures (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                audit_id INTEGER REFERENCES retrofit_audits(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('insulation','glazing','lighting','hvac','heat_pump',
                     'controls','roof','solar_pv','battery','ventilation',
                     'hot_water','other')),
                name TEXT NOT NULL,
                est_cost_cents INTEGER NOT NULL CHECK (est_cost_cents >= 0),
                est_annual_saving_wh INTEGER NOT NULL
                    CHECK (est_annual_saving_wh > 0),
                lifetime_years INTEGER NOT NULL
                    CHECK (lifetime_years BETWEEN 1 AND 60),
                status TEXT NOT NULL CHECK (status IN
                    ('proposed','approved','rejected','installed',
                     'superseded')),
                decided_by TEXT,
                decided_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (status != 'proposed' OR decided_by IS NULL),
                CHECK (status NOT IN ('approved','rejected','installed')
                    OR decided_by IS NOT NULL)
            )
            """,
            "CREATE INDEX retrofit_measures_building_idx"
            " ON retrofit_measures(building_id, status)",
            """
            CREATE TABLE retrofit_packages (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                name TEXT NOT NULL,
                target_saving_bp INTEGER NOT NULL
                    CHECK (target_saving_bp BETWEEN 1 AND 10000),
                budget_cents INTEGER NOT NULL CHECK (budget_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','in_progress','completed',
                     'cancelled')),
                approved_by TEXT,
                approved_on TEXT,
                completed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('approved','in_progress','completed')
                    OR approved_by IS NOT NULL),
                CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
                CHECK (completed_on IS NULL OR completed_on >= approved_on)
            )
            """,
            "CREATE INDEX retrofit_packages_building_idx"
            " ON retrofit_packages(building_id, status)",
            """
            CREATE TABLE retrofit_package_measures (
                id INTEGER PRIMARY KEY,
                package_id INTEGER NOT NULL
                    REFERENCES retrofit_packages(id),
                measure_id INTEGER NOT NULL
                    REFERENCES retrofit_measures(id),
                sequence INTEGER NOT NULL CHECK (sequence > 0),
                created_at TEXT NOT NULL,
                UNIQUE (package_id, measure_id),
                UNIQUE (package_id, sequence)
            )
            """,
            "CREATE INDEX retrofit_package_measures_measure_idx"
            " ON retrofit_package_measures(measure_id)",
        ),
    ),
    (
        50,
        (
            """
            CREATE TABLE retrofit_installations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                package_id INTEGER NOT NULL
                    REFERENCES retrofit_packages(id),
                contractor_id INTEGER NOT NULL REFERENCES contractors(id),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','verified',
                     'cancelled')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                measures_completed INTEGER NOT NULL DEFAULT 0
                    CHECK (measures_completed >= 0),
                actual_cost_cents INTEGER
                    CHECK (actual_cost_cents IS NULL
                        OR actual_cost_cents >= 0),
                completed_on TEXT,
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on >= starts_on),
                CHECK ((status IN ('completed','verified'))
                    = (completed_on IS NOT NULL)),
                CHECK (status NOT IN ('completed','verified')
                    OR actual_cost_cents IS NOT NULL),
                CHECK (completed_on IS NULL OR completed_on >= starts_on),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= completed_on)
            )
            """,
            "CREATE INDEX retrofit_installations_package_idx"
            " ON retrofit_installations(package_id, status)",
            "CREATE INDEX retrofit_installations_contractor_idx"
            " ON retrofit_installations(contractor_id, status)",
            """
            CREATE TABLE retrofit_mv_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                package_id INTEGER REFERENCES retrofit_packages(id),
                method TEXT NOT NULL CHECK (method IN
                    ('ipmvp_option_a','ipmvp_option_b','ipmvp_option_c',
                     'ipmvp_option_d','deemed','metered')),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                baseline_wh INTEGER NOT NULL CHECK (baseline_wh > 0),
                actual_wh INTEGER NOT NULL CHECK (actual_wh >= 0),
                adjustment_wh INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= period_end)
            )
            """,
            "CREATE INDEX retrofit_mv_building_idx"
            " ON retrofit_mv_records(building_id, status, period_start)",
            "CREATE INDEX retrofit_mv_package_idx" " ON retrofit_mv_records(package_id, status)",
            """
            CREATE TABLE retrofit_incentives (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                package_id INTEGER REFERENCES retrofit_packages(id),
                programme TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('grant','rebate','tax_credit','loan','subsidy')),
                applied_cents INTEGER NOT NULL CHECK (applied_cents > 0),
                approved_cents INTEGER
                    CHECK (approved_cents IS NULL OR approved_cents >= 0),
                paid_cents INTEGER
                    CHECK (paid_cents IS NULL OR paid_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('applied','approved','paid','rejected','expired')),
                applied_on TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                paid_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (approved_cents IS NULL
                    OR approved_cents <= applied_cents),
                CHECK (paid_cents IS NULL OR approved_cents IS NOT NULL),
                CHECK (paid_cents IS NULL OR paid_cents <= approved_cents),
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (status NOT IN ('approved','paid','rejected')
                    OR decided_by IS NOT NULL),
                CHECK (status NOT IN ('approved','paid')
                    OR approved_cents IS NOT NULL),
                CHECK (status != 'paid' OR paid_on IS NOT NULL),
                CHECK (status != 'paid' OR paid_cents IS NOT NULL),
                CHECK (decided_on IS NULL OR decided_on >= applied_on),
                CHECK (paid_on IS NULL OR paid_on >= decided_on)
            )
            """,
            "CREATE INDEX retrofit_incentives_building_idx"
            " ON retrofit_incentives(building_id, status)",
            """
            CREATE TABLE retrofit_epc_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                contractor_id INTEGER NOT NULL REFERENCES contractors(id),
                guaranteed_annual_saving_wh INTEGER NOT NULL
                    CHECK (guaranteed_annual_saving_wh > 0),
                annual_fee_cents INTEGER NOT NULL
                    CHECK (annual_fee_cents >= 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX retrofit_epc_building_idx"
            " ON retrofit_epc_contracts(building_id, status)",
            "CREATE INDEX retrofit_epc_contractor_idx"
            " ON retrofit_epc_contracts(contractor_id, status)",
            """
            CREATE TABLE retrofit_complaints (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                category TEXT NOT NULL CHECK (category IN
                    ('too_hot','too_cold','draught','humidity','noise',
                     'air_quality','other')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('low','medium','high','critical')),
                reported_on TEXT NOT NULL,
                description TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('open','investigating','resolved','closed')),
                resolved_by TEXT,
                resolved_on TEXT,
                resolution TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((resolved_by IS NULL) = (resolved_on IS NULL)),
                CHECK ((status IN ('resolved','closed'))
                    = (resolved_by IS NOT NULL)),
                CHECK (resolved_on IS NULL OR resolved_on >= reported_on)
            )
            """,
            "CREATE INDEX retrofit_complaints_building_idx"
            " ON retrofit_complaints(building_id, status, severity)",
        ),
    ),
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
            "CREATE INDEX fpv_reservoirs_idx"
            " ON fpv_reservoirs(site_id, status)",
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
            "CREATE INDEX fpv_arrays_idx"
            " ON fpv_arrays(reservoir_id, status)",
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
            "CREATE INDEX fpv_inverters_idx"
            " ON fpv_inverters(array_id, status)",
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
            "CREATE INDEX fpv_biofouling_idx"
            " ON fpv_biofouling(array_id, status, observed_on)",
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
            "CREATE INDEX fpv_boat_trips_boat_idx"
            " ON fpv_boat_trips(boat_id, status, trip_on)",
            "CREATE INDEX fpv_boat_trips_array_idx"
            " ON fpv_boat_trips(array_id, status, trip_on)",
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
            "CREATE INDEX fpv_generation_idx"
            " ON fpv_generation(array_id, status, period_on)",
            "CREATE UNIQUE INDEX fpv_generation_day_idx"
            " ON fpv_generation(array_id, period_on)",
        ),
    ),
)
