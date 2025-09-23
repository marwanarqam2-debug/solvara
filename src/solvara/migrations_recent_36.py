"""Schema migrations (version 36), split from ``migrations_recent_34_36``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_recent_34_36`` module without editing a statement;
``migrations_recent_34_36`` concatenates them back in version order.
"""

from __future__ import annotations

RECENT_36_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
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
)
