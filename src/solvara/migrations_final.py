"""Final schema migrations (versions 22+), split from migrations_late.

Append-only; schema.py concatenates early, mid, late, later and final
tuples in version order and contiguity is checked on apply. New
migrations are appended here, never edited in place.
"""

from __future__ import annotations

FINAL_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        22,
        (
            """
            CREATE TABLE suppliers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('oem','distributor','manufacturer')),
                lead_time_days INTEGER NOT NULL CHECK (lead_time_days >= 0),
                status TEXT NOT NULL
                    CHECK (status IN ('active','suspended','terminated')),
                rating_bp INTEGER CHECK (rating_bp IS NULL
                    OR (rating_bp >= 0 AND rating_bp <= 10000)),
                contact_email TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX suppliers_status_idx ON suppliers(status, kind)",
            """
            CREATE TABLE supplier_parts (
                id INTEGER PRIMARY KEY,
                supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
                part_id INTEGER NOT NULL REFERENCES spare_parts(id),
                lead_time_days INTEGER CHECK (lead_time_days IS NULL
                    OR lead_time_days >= 0),
                unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents >= 0),
                min_order_quantity INTEGER NOT NULL DEFAULT 1
                    CHECK (min_order_quantity > 0),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (supplier_id, part_id)
            )
            """,
            "CREATE INDEX supplier_parts_part_idx" " ON supplier_parts(part_id, unit_price_cents)",
            """
            CREATE TABLE purchase_orders (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','placed','partially_received',
                     'received','cancelled')),
                ordered_on TEXT NOT NULL,
                placed_on TEXT,
                created_by TEXT NOT NULL,
                approved_by TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (placed_on IS NULL OR placed_on >= ordered_on)
            )
            """,
            "CREATE INDEX purchase_orders_supplier_idx"
            " ON purchase_orders(supplier_id, status, ordered_on)",
            "CREATE INDEX purchase_orders_site_idx"
            " ON purchase_orders(site_id, status, ordered_on)",
            """
            CREATE TABLE purchase_lines (
                id INTEGER PRIMARY KEY,
                po_id INTEGER NOT NULL REFERENCES purchase_orders(id),
                part_id INTEGER NOT NULL REFERENCES spare_parts(id),
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents >= 0),
                received_quantity INTEGER NOT NULL DEFAULT 0
                    CHECK (received_quantity >= 0),
                lead_time_days INTEGER NOT NULL CHECK (lead_time_days >= 0),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (received_quantity <= quantity),
                UNIQUE (po_id, part_id)
            )
            """,
            "CREATE INDEX purchase_lines_part_idx ON purchase_lines(part_id, po_id)",
            """
            CREATE TABLE goods_receipts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                po_id INTEGER NOT NULL REFERENCES purchase_orders(id),
                received_on TEXT NOT NULL,
                received_by TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('recorded','void')),
                voided_by TEXT NOT NULL DEFAULT '',
                void_reason TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX goods_receipts_po_idx" " ON goods_receipts(po_id, status, received_on)",
            """
            CREATE TABLE receipt_lines (
                id INTEGER PRIMARY KEY,
                receipt_id INTEGER NOT NULL REFERENCES goods_receipts(id),
                part_id INTEGER NOT NULL REFERENCES spare_parts(id),
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                movement_code TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (receipt_id, part_id)
            )
            """,
            "CREATE INDEX receipt_lines_part_idx ON receipt_lines(part_id, receipt_id)",
            """
            CREATE TABLE documents (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL,
                revision INTEGER NOT NULL CHECK (revision > 0),
                site_id INTEGER REFERENCES sites(id),
                asset_id INTEGER REFERENCES assets(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('manual','drawing','certificate','report','procedure','other')),
                title TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','superseded','withdrawn')),
                created_by TEXT NOT NULL,
                approved_by TEXT NOT NULL DEFAULT '',
                effective_on TEXT,
                review_due_on TEXT NOT NULL,
                supersedes_code TEXT,
                withdraw_reason TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (code, revision),
                CHECK (effective_on IS NULL OR review_due_on > effective_on)
            )
            """,
            "CREATE INDEX documents_family_idx ON documents(code, revision)",
            "CREATE INDEX documents_status_idx" " ON documents(status, kind, review_due_on)",
            "CREATE INDEX documents_asset_idx ON documents(asset_id, kind, status)",
            "CREATE INDEX documents_site_idx ON documents(site_id, kind, status)",
        ),
    ),
    (
        23,
        (
            """
            CREATE TABLE training_courses (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                provider TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('electrical','working_at_height','lockout_tagout',
                     'battery','wind_turbine','solar_array','operations',
                     'height_work','battery_work')),
                level INTEGER NOT NULL DEFAULT 1
                    CHECK (level >= 1 AND level <= 5),
                duration_hours_milli INTEGER NOT NULL
                    CHECK (duration_hours_milli > 0),
                validity_months INTEGER NOT NULL DEFAULT 0
                    CHECK (validity_months >= 0 AND validity_months <= 600),
                status TEXT NOT NULL CHECK (status IN ('active','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX training_courses_kind_idx" " ON training_courses(kind, status, level)",
            """
            CREATE TABLE competency_requirements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                role TEXT NOT NULL CHECK (role IN
                    ('operator','electrician','technician','supervisor')),
                kind TEXT NOT NULL CHECK (kind IN ('electrical',
                    'working_at_height','lockout_tagout','battery',
                    'wind_turbine','solar_array','operations',
                    'height_work','battery_work')),
                level_required INTEGER NOT NULL DEFAULT 1
                    CHECK (level_required >= 1 AND level_required <= 5),
                site_id INTEGER REFERENCES sites(id),
                status TEXT NOT NULL CHECK (status IN ('active','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX competency_req_role_idx"
            " ON competency_requirements(role, status, kind)",
            "CREATE INDEX competency_req_site_idx" " ON competency_requirements(site_id, status)",
            """
            CREATE TABLE training_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                crew_id INTEGER NOT NULL REFERENCES crew_members(id),
                course_id INTEGER NOT NULL REFERENCES training_courses(id),
                completed_on TEXT NOT NULL,
                expires_on TEXT,
                assessor TEXT NOT NULL,
                result TEXT NOT NULL CHECK (result IN ('pass','fail')),
                score_bp INTEGER CHECK (score_bp IS NULL
                    OR (score_bp >= 0 AND score_bp <= 10000)),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (expires_on IS NULL OR expires_on > completed_on),
                UNIQUE (crew_id, course_id, completed_on)
            )
            """,
            "CREATE INDEX training_records_crew_idx"
            " ON training_records(crew_id, result, expires_on)",
            "CREATE INDEX training_records_course_idx"
            " ON training_records(course_id, result, completed_on)",
            "CREATE INDEX training_records_expiry_idx" " ON training_records(expires_on, result)",
            """
            CREATE TABLE report_packs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                status TEXT NOT NULL
                    CHECK (status IN ('draft','generated','approved')),
                created_by TEXT NOT NULL,
                generated_by TEXT NOT NULL DEFAULT '',
                generated_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                approved_by TEXT NOT NULL DEFAULT '',
                approved_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start)
            )
            """,
            "CREATE INDEX report_packs_status_idx" " ON report_packs(status, period_start)",
            """
            CREATE TABLE pack_lines (
                id INTEGER PRIMARY KEY,
                pack_id INTEGER NOT NULL REFERENCES report_packs(id),
                section TEXT NOT NULL,
                metric TEXT NOT NULL,
                value_int INTEGER NOT NULL,
                unit TEXT NOT NULL,
                UNIQUE (pack_id, section, metric)
            )
            """,
            "CREATE INDEX pack_lines_pack_idx ON pack_lines(pack_id, section, metric)",
        ),
    ),
    (
        24,
        (
            """
            CREATE TABLE weather_stations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('met_mast','pyranometer','anemometer','combined')),
                name TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('active','retired')),
                sample_interval_seconds INTEGER NOT NULL DEFAULT 3600
                    CHECK (sample_interval_seconds > 0
                        AND sample_interval_seconds <= 86400),
                installed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX weather_stations_site_idx" " ON weather_stations(site_id, status, kind)",
            """
            CREATE TABLE weather_observations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                station_id INTEGER NOT NULL REFERENCES weather_stations(id),
                at TEXT NOT NULL,
                irradiance_wm2_milli INTEGER
                    CHECK (irradiance_wm2_milli IS NULL
                        OR (irradiance_wm2_milli >= 0
                            AND irradiance_wm2_milli <= 1500000)),
                wind_speed_ms_milli INTEGER
                    CHECK (wind_speed_ms_milli IS NULL
                        OR (wind_speed_ms_milli >= 0
                            AND wind_speed_ms_milli <= 75000)),
                wind_dir_deg INTEGER
                    CHECK (wind_dir_deg IS NULL
                        OR (wind_dir_deg >= 0 AND wind_dir_deg <= 359)),
                ambient_temp_c_milli INTEGER
                    CHECK (ambient_temp_c_milli IS NULL
                        OR (ambient_temp_c_milli >= -60000
                            AND ambient_temp_c_milli <= 60000)),
                module_temp_c_milli INTEGER
                    CHECK (module_temp_c_milli IS NULL
                        OR (module_temp_c_milli >= -40000
                            AND module_temp_c_milli <= 110000)),
                rainfall_mm_milli INTEGER
                    CHECK (rainfall_mm_milli IS NULL
                        OR (rainfall_mm_milli >= 0
                            AND rainfall_mm_milli <= 500000)),
                quality TEXT NOT NULL
                    CHECK (quality IN ('actual','estimated','suspect')),
                source TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (station_id, at),
                CHECK (irradiance_wm2_milli IS NOT NULL
                    OR wind_speed_ms_milli IS NOT NULL
                    OR ambient_temp_c_milli IS NOT NULL
                    OR module_temp_c_milli IS NOT NULL
                    OR rainfall_mm_milli IS NOT NULL)
            )
            """,
            "CREATE INDEX weather_obs_station_at_idx" " ON weather_observations(station_id, at)",
            "CREATE INDEX weather_obs_at_quality_idx" " ON weather_observations(at, quality)",
        ),
    ),
    (
        25,
        (
            """
            CREATE TABLE market_prices (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                region TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('day_ahead','intraday','balancing')),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                price_micro_cents_per_kwh INTEGER NOT NULL,
                source TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                UNIQUE (region, kind, period_start)
            )
            """,
            "CREATE INDEX market_prices_series_idx" " ON market_prices(region, kind, period_start)",
            """
            CREATE TABLE trade_positions (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                region TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('day_ahead','intraday','balancing')),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                volume_wh INTEGER NOT NULL CHECK (volume_wh != 0),
                price_micro_cents_per_kwh INTEGER NOT NULL,
                counterparty TEXT NOT NULL,
                status TEXT NOT NULL
                    CHECK (status IN ('open','closed','settled')),
                close_price_micro_cents_per_kwh INTEGER,
                realized_pnl_cents INTEGER,
                closed_by TEXT,
                closed_at TEXT,
                settled_by TEXT,
                settled_at TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK ((status = 'open') = (close_price_micro_cents_per_kwh IS NULL)),
                CHECK ((status = 'settled') = (settled_by IS NOT NULL))
            )
            """,
            "CREATE INDEX trade_positions_site_idx"
            " ON trade_positions(site_id, status, period_start)",
            "CREATE INDEX trade_positions_series_idx"
            " ON trade_positions(region, kind, period_start)",
            """
            CREATE TABLE ppa_terms (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL UNIQUE REFERENCES contracts(id),
                region TEXT NOT NULL,
                price_kind TEXT NOT NULL CHECK (price_kind IN
                    ('day_ahead','intraday','balancing')),
                floor_micro_cents_per_kwh INTEGER NOT NULL,
                cap_micro_cents_per_kwh INTEGER NOT NULL,
                share_bp INTEGER NOT NULL
                    CHECK (share_bp > 0 AND share_bp <= 10000),
                settlement_kind TEXT NOT NULL
                    CHECK (settlement_kind IN ('physical','financial')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (cap_micro_cents_per_kwh >= floor_micro_cents_per_kwh)
            )
            """,
            "CREATE INDEX ppa_terms_region_idx ON ppa_terms(region, price_kind)",
            """
            CREATE TABLE ppa_settlements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                ppa_id INTEGER NOT NULL REFERENCES ppa_terms(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                export_wh INTEGER NOT NULL CHECK (export_wh >= 0),
                slots INTEGER NOT NULL CHECK (slots > 0),
                price_sum_micro_cents_per_kwh INTEGER NOT NULL,
                floor_bound INTEGER NOT NULL CHECK (floor_bound IN (0, 1)),
                cap_bound INTEGER NOT NULL CHECK (cap_bound IN (0, 1)),
                amount_cents INTEGER NOT NULL,
                partial INTEGER NOT NULL CHECK (partial IN (0, 1)),
                status TEXT NOT NULL
                    CHECK (status IN ('draft','finalized','void')),
                created_by TEXT NOT NULL,
                finalized_by TEXT,
                void_reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK (floor_bound + cap_bound <= 1)
            )
            """,
            "CREATE INDEX ppa_settlements_ppa_idx"
            " ON ppa_settlements(ppa_id, status, period_start)",
        ),
    ),
    (
        26,
        (
            """
            CREATE TABLE ancillary_products (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                kind TEXT NOT NULL CHECK (kind IN
                    ('frequency_response','reserve','reactive_power','black_start')),
                region TEXT NOT NULL,
                name TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('active','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ancillary_products_region_idx"
            " ON ancillary_products(region, kind, status)",
            """
            CREATE TABLE service_enrollments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                product_id INTEGER NOT NULL REFERENCES ancillary_products(id),
                capacity_w INTEGER NOT NULL CHECK (capacity_w > 0),
                availability_price_micro_cents_per_kw_h INTEGER NOT NULL
                    CHECK (availability_price_micro_cents_per_kw_h >= 0),
                utilisation_price_micro_cents_per_kw_h INTEGER NOT NULL
                    CHECK (utilisation_price_micro_cents_per_kw_h >= 0),
                penalty_bp INTEGER NOT NULL DEFAULT 0
                    CHECK (penalty_bp >= 0 AND penalty_bp <= 10000),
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
            "CREATE INDEX service_enrollments_site_idx"
            " ON service_enrollments(site_id, product_id, status, starts_on)",
            "CREATE INDEX service_enrollments_product_idx"
            " ON service_enrollments(product_id, status, ends_on)",
            """
            CREATE TABLE service_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                enrollment_id INTEGER NOT NULL REFERENCES service_enrollments(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                instructed_w INTEGER NOT NULL CHECK (instructed_w > 0),
                delivered_w INTEGER CHECK (delivered_w IS NULL OR delivered_w >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('instructed','delivered','failed','verified')),
                created_by TEXT NOT NULL,
                recorded_by TEXT,
                verified_by TEXT,
                verified_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((status = 'instructed') = (delivered_w IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (status != 'failed' OR delivered_w = 0)
            )
            """,
            "CREATE INDEX service_events_enrollment_idx"
            " ON service_events(enrollment_id, status, starts_at)",
            "CREATE INDEX service_events_window_idx" " ON service_events(starts_at, status)",
        ),
    ),
    (
        27,
        (
            """
            CREATE TABLE asset_valuations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                as_of TEXT NOT NULL,
                method TEXT NOT NULL CHECK (method IN
                    ('straight_line','declining_balance','replacement_cost')),
                cost_cents INTEGER NOT NULL CHECK (cost_cents > 0),
                residual_cents INTEGER NOT NULL CHECK (residual_cents >= 0),
                useful_life_months INTEGER NOT NULL
                    CHECK (useful_life_months > 0 AND useful_life_months <= 600),
                age_months INTEGER NOT NULL CHECK (age_months >= 0),
                accumulated_depreciation_cents INTEGER NOT NULL
                    CHECK (accumulated_depreciation_cents >= 0),
                impairment_cents INTEGER NOT NULL DEFAULT 0
                    CHECK (impairment_cents >= 0),
                longest_open_fault_days INTEGER NOT NULL DEFAULT 0
                    CHECK (longest_open_fault_days >= 0),
                book_value_cents INTEGER NOT NULL CHECK (book_value_cents >= 0),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (asset_id, as_of, method),
                CHECK (residual_cents <= cost_cents),
                CHECK (book_value_cents >= residual_cents
                    AND book_value_cents <= cost_cents),
                CHECK (accumulated_depreciation_cents + impairment_cents
                    + book_value_cents = cost_cents)
            )
            """,
            "CREATE INDEX asset_valuations_asset_idx" " ON asset_valuations(asset_id, as_of)",
            """
            CREATE TABLE repowering_projects (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                title TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','in_progress','completed','cancelled')),
                capex_cents INTEGER NOT NULL CHECK (capex_cents > 0),
                expected_uplift_bp INTEGER NOT NULL
                    CHECK (expected_uplift_bp >= 0
                        AND expected_uplift_bp <= 50000),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_at TEXT,
                completed_by TEXT,
                completed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'completed') = (completed_by IS NOT NULL)),
                CHECK ((approved_by IS NULL) = (approved_at IS NULL))
            )
            """,
            "CREATE INDEX repowering_projects_site_idx" " ON repowering_projects(site_id, status)",
            """
            CREATE TABLE repowering_assets (
                id INTEGER PRIMARY KEY,
                project_id INTEGER NOT NULL REFERENCES repowering_projects(id),
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                action TEXT NOT NULL CHECK (action IN
                    ('replace','refurbish','retire')),
                old_rated_w INTEGER NOT NULL CHECK (old_rated_w > 0),
                new_rated_w INTEGER NOT NULL CHECK (new_rated_w >= 0),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE (project_id, asset_id),
                CHECK ((action = 'retire') = (new_rated_w = 0))
            )
            """,
            "CREATE INDEX repowering_assets_asset_idx"
            " ON repowering_assets(asset_id, project_id)",
        ),
    ),
    (
        28,
        (
            """
            CREATE TABLE carbon_projects (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                standard TEXT NOT NULL CHECK (standard IN
                    ('vcs','gold_standard','article_6','other')),
                project_type TEXT NOT NULL CHECK (project_type IN
                    ('renewable_energy','avoidance','removal')),
                vintage_start INTEGER NOT NULL
                    CHECK (vintage_start BETWEEN 1990 AND 2100),
                vintage_end INTEGER NOT NULL
                    CHECK (vintage_end BETWEEN 1990 AND 2100),
                expected_annual_tco2e INTEGER NOT NULL
                    CHECK (expected_annual_tco2e > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('registered','validated','verified','suspended','closed')),
                validator TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (vintage_end >= vintage_start)
            )
            """,
            "CREATE INDEX carbon_projects_site_idx" " ON carbon_projects(site_id, status)",
            """
            CREATE TABLE credit_batches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                project_id INTEGER NOT NULL REFERENCES carbon_projects(id),
                vintage_year INTEGER NOT NULL
                    CHECK (vintage_year BETWEEN 1990 AND 2100),
                quantity_tco2e INTEGER NOT NULL CHECK (quantity_tco2e > 0),
                serial_start INTEGER NOT NULL CHECK (serial_start > 0),
                serial_end INTEGER NOT NULL CHECK (serial_end >= serial_start),
                status TEXT NOT NULL CHECK (status IN
                    ('issued','available','partially_retired','retired',
                     'transferred_out')),
                issued_on TEXT NOT NULL,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (serial_end - serial_start + 1 = quantity_tco2e)
            )
            """,
            "CREATE INDEX credit_batches_project_idx"
            " ON credit_batches(project_id, vintage_year, status)",
            "CREATE INDEX credit_batches_serial_idx" " ON credit_batches(serial_start, serial_end)",
            """
            CREATE TABLE credit_transfers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES credit_batches(id),
                quantity_tco2e INTEGER NOT NULL CHECK (quantity_tco2e > 0),
                counterparty TEXT NOT NULL,
                transfer_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('pending','approved','completed','rejected')),
                requested_by TEXT NOT NULL,
                approved_by TEXT,
                decided_on TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((approved_by IS NULL) = (decided_on IS NULL)),
                CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
                CHECK (status NOT IN ('approved','completed')
                    OR approved_by IS NOT NULL)
            )
            """,
            "CREATE INDEX credit_transfers_batch_idx"
            " ON credit_transfers(batch_id, status, transfer_on)",
            """
            CREATE TABLE credit_retirements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES credit_batches(id),
                quantity_tco2e INTEGER NOT NULL CHECK (quantity_tco2e > 0),
                beneficiary TEXT NOT NULL,
                purpose TEXT NOT NULL CHECK (purpose IN
                    ('offset','compliance','voluntary')),
                retired_on TEXT NOT NULL,
                certificate_ref TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK (status IN ('recorded','cancelled')),
                recorded_by TEXT NOT NULL,
                cancelled_by TEXT,
                cancelled_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'cancelled') = (cancelled_by IS NOT NULL)),
                CHECK ((cancelled_by IS NULL) = (cancelled_on IS NULL))
            )
            """,
            "CREATE INDEX credit_retirements_batch_idx"
            " ON credit_retirements(batch_id, status, retired_on)",
            """
            CREATE TABLE emissions_inventory (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                period TEXT NOT NULL,
                scope INTEGER NOT NULL CHECK (scope IN (1, 2, 3)),
                category TEXT NOT NULL,
                tco2e_milli INTEGER NOT NULL CHECK (tco2e_milli >= 0),
                methodology TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK (status IN
                    ('draft','verified','locked')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (site_id, period, scope, category),
                CHECK ((status = 'draft') = (verified_by IS NULL)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL))
            )
            """,
            "CREATE INDEX emissions_inventory_site_idx"
            " ON emissions_inventory(site_id, period, scope, status)",
        ),
    ),
    (
        29,
        (
            """
            CREATE TABLE ot_devices (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('inverter_controller','rtu','scada_server','network_switch')),
                firmware_version TEXT NOT NULL,
                ip_ref TEXT NOT NULL DEFAULT '',
                zone TEXT NOT NULL CHECK (zone IN
                    ('field','control','operations','dmz')),
                status TEXT NOT NULL CHECK (status IN
                    ('active','isolated','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE UNIQUE INDEX ot_devices_ip_ref_idx" " ON ot_devices(ip_ref) WHERE ip_ref != ''",
            "CREATE INDEX ot_devices_asset_idx ON ot_devices(asset_id, kind, status)",
            "CREATE INDEX ot_devices_zone_idx ON ot_devices(zone, status, kind)",
            """
            CREATE TABLE firmware_releases (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                device_kind TEXT NOT NULL CHECK (device_kind IN
                    ('inverter_controller','rtu','scada_server','network_switch')),
                version TEXT NOT NULL,
                released_on TEXT NOT NULL,
                critical INTEGER NOT NULL DEFAULT 0 CHECK (critical IN (0, 1)),
                status TEXT NOT NULL CHECK (status IN ('available','withdrawn')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (device_kind, version)
            )
            """,
            "CREATE INDEX firmware_releases_kind_idx"
            " ON firmware_releases(device_kind, status, released_on)",
            """
            CREATE TABLE vulnerabilities (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                device_kind TEXT NOT NULL CHECK (device_kind IN
                    ('inverter_controller','rtu','scada_server','network_switch')),
                title TEXT NOT NULL,
                affected_versions TEXT NOT NULL,
                cvss_bp INTEGER NOT NULL CHECK (cvss_bp >= 0 AND cvss_bp <= 10000),
                severity TEXT NOT NULL CHECK (severity IN
                    ('none','low','medium','high','critical')),
                disclosed_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('open','patched','mitigated','accepted')),
                created_by TEXT NOT NULL,
                accepted_by TEXT,
                accepted_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'accepted') = (accepted_by IS NOT NULL)),
                CHECK ((accepted_by IS NULL) = (accepted_at IS NULL)),
                CHECK ((cvss_bp = 0) = (severity = 'none')),
                CHECK (severity != 'critical' OR cvss_bp >= 9000),
                CHECK (severity != 'high' OR (cvss_bp >= 7000 AND cvss_bp < 9000)),
                CHECK (severity != 'medium' OR (cvss_bp >= 4000 AND cvss_bp < 7000)),
                CHECK (severity != 'low' OR (cvss_bp > 0 AND cvss_bp < 4000))
            )
            """,
            "CREATE INDEX vulnerabilities_kind_idx"
            " ON vulnerabilities(device_kind, status, severity, disclosed_on)",
            """
            CREATE TABLE patch_campaigns (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                device_kind TEXT NOT NULL CHECK (device_kind IN
                    ('inverter_controller','rtu','scada_server','network_switch')),
                target_version TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','in_progress','completed','cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_at TEXT,
                completed_by TEXT,
                completed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'completed') = (completed_by IS NOT NULL)),
                CHECK ((approved_by IS NULL) = (approved_at IS NULL)),
                CHECK ((completed_by IS NULL) = (completed_at IS NULL))
            )
            """,
            "CREATE INDEX patch_campaigns_kind_idx"
            " ON patch_campaigns(device_kind, status, target_version)",
            """
            CREATE TABLE campaign_devices (
                id INTEGER PRIMARY KEY,
                campaign_id INTEGER NOT NULL REFERENCES patch_campaigns(id),
                device_id INTEGER NOT NULL REFERENCES ot_devices(id),
                status TEXT NOT NULL CHECK (status IN
                    ('pending','patched','failed','skipped')),
                from_version TEXT NOT NULL,
                to_version TEXT,
                patched_by TEXT,
                patched_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (campaign_id, device_id),
                CHECK ((status = 'patched') = (patched_by IS NOT NULL)),
                CHECK ((patched_by IS NULL) = (patched_at IS NULL)),
                CHECK ((status = 'patched') = (to_version IS NOT NULL))
            )
            """,
            "CREATE INDEX campaign_devices_device_idx"
            " ON campaign_devices(device_id, status, campaign_id)",
        ),
    ),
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
            "CREATE INDEX geo_wells_plant_idx"
            " ON geo_wells(plant_id, status, well_kind)",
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
            "CREATE INDEX geo_brine_well_idx"
            " ON geo_brine_samples(well_id, status, sampled_on)",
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
)
