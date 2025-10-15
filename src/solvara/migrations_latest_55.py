"""Schema migrations (version 55), split from ``migrations_latest_53_55``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_latest_53_55`` module without editing a statement;
``migrations_latest_53_55`` concatenates them back in version order.
"""

from __future__ import annotations

LATEST_55_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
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
)
