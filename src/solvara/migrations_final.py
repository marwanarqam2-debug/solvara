"""Schema migrations (versions 22-29).

Round 96 split this >500-line module: versions 22-25 stay
here, versions 26-29 moved verbatim to smaller range modules,
and this module concatenates them in the original version
order under the existing name, so the registry schema.py
builds is byte-for-byte the same sequence of statements.
"""

from __future__ import annotations

from solvara.migrations_final_26_29 import FINAL_26_29_MIGRATIONS

_FINAL_22_25_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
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
)

FINAL_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _FINAL_22_25_MIGRATIONS + FINAL_26_29_MIGRATIONS
)
