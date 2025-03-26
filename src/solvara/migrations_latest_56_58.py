"""Schema migrations (versions 56-58), split from ``migrations_latest``.

Append-only and verbatim: ``migrations_latest`` concatenates the split
modules in version order; shipped migrations are never
edited in place.
"""

from __future__ import annotations

LATEST_56_58_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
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
)
