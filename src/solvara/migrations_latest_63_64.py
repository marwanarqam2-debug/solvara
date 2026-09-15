"""Schema migrations (versions 63-64).

Split verbatim from ``migrations_latest_62_64`` so each module stays
small; the aggregator concatenates in version order and
the registry sequence is unchanged.
"""

from __future__ import annotations

LATEST_63_64_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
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
)
