"""Schema migrations (versions 43-45), split from ``migrations_recent``.

Append-only and verbatim: ``migrations_recent`` concatenates the split
modules in version order; shipped migrations are never
edited in place.
"""

from __future__ import annotations

RECENT_43_45_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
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
)
