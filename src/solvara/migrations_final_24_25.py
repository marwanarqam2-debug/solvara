"""Schema migrations (versions 24-25).

Split verbatim from ``migrations_final`` so each module stays
small; the aggregator concatenates in version order and
the registry sequence is unchanged.
"""

from __future__ import annotations

FINAL_24_25_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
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
