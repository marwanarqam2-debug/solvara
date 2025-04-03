"""Schema migration 69: demand-response aggregator settlement.

Append-only: ``migrations_latest`` concatenates this range after
65-68; shipped migrations are never edited in place. Aggregators
sell committed load-reduction capacity through dated programs;
dispatch events measure curtailed energy against a baseline, and
settlements price availability, verified performance and shortfall
penalties for one program period.
"""

from __future__ import annotations

LATEST_69_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        69,
        (
            """
            CREATE TABLE dra_aggregators (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                market TEXT NOT NULL CHECK (market IN
                    ('capacity','energy','ancillary','emergency')),
                grid_operator TEXT NOT NULL,
                license_ref TEXT NOT NULL,
                max_capacity_w INTEGER NOT NULL
                    CHECK (max_capacity_w > 0),
                participant_share_bp INTEGER NOT NULL
                    CHECK (participant_share_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                registered_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status <> 'active' OR registered_on IS NOT NULL)
            )
            """,
            "CREATE INDEX dra_aggregators_idx" " ON dra_aggregators(site_id, status, market)",
            """
            CREATE TABLE dra_programs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                aggregator_id INTEGER NOT NULL
                    REFERENCES dra_aggregators(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('peak_shaving','load_shifting',
                     'emergency_curtailment','frequency_response',
                     'voltage_support')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                committed_capacity_w INTEGER NOT NULL
                    CHECK (committed_capacity_w > 0),
                availability_cents_per_kw_month INTEGER NOT NULL
                    CHECK (availability_cents_per_kw_month >= 0),
                performance_cents_per_mwh INTEGER NOT NULL
                    CHECK (performance_cents_per_mwh >= 0),
                penalty_cents_per_mwh INTEGER NOT NULL
                    CHECK (penalty_cents_per_mwh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','completed','cancelled')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (status NOT IN ('active','completed')
                    OR confirmed_by IS NOT NULL),
                CHECK (status <> 'draft' OR confirmed_by IS NULL)
            )
            """,
            "CREATE INDEX dra_programs_idx" " ON dra_programs(aggregator_id, status, starts_on)",
            """
            CREATE TABLE dra_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                program_id INTEGER NOT NULL REFERENCES dra_programs(id),
                event_on TEXT NOT NULL,
                duration_minutes INTEGER NOT NULL
                    CHECK (duration_minutes BETWEEN 1 AND 1440),
                dispatched_capacity_w INTEGER NOT NULL
                    CHECK (dispatched_capacity_w > 0),
                dispatched_wh INTEGER NOT NULL
                    CHECK (dispatched_wh >= 0),
                baseline_wh INTEGER NOT NULL CHECK (baseline_wh > 0),
                actual_wh INTEGER NOT NULL CHECK (actual_wh >= 0),
                curtailed_wh INTEGER NOT NULL
                    CHECK (curtailed_wh >= 0),
                delivered_capacity_w INTEGER NOT NULL
                    CHECK (delivered_capacity_w >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= event_on),
                CHECK (curtailed_wh =
                    CASE WHEN baseline_wh > actual_wh
                         THEN baseline_wh - actual_wh ELSE 0 END)
            )
            """,
            "CREATE INDEX dra_events_idx" " ON dra_events(program_id, status, event_on)",
            """
            CREATE TABLE dra_settlements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                program_id INTEGER NOT NULL REFERENCES dra_programs(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                event_count INTEGER NOT NULL CHECK (event_count >= 0),
                dispatched_wh INTEGER NOT NULL
                    CHECK (dispatched_wh >= 0),
                performance_wh INTEGER NOT NULL
                    CHECK (performance_wh >= 0),
                shortfall_wh INTEGER NOT NULL
                    CHECK (shortfall_wh >= 0),
                availability_cents INTEGER NOT NULL
                    CHECK (availability_cents >= 0),
                performance_cents INTEGER NOT NULL
                    CHECK (performance_cents >= 0),
                penalty_cents INTEGER NOT NULL
                    CHECK (penalty_cents >= 0),
                net_cents INTEGER NOT NULL,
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
                CHECK (performance_wh <= dispatched_wh),
                CHECK (net_cents = availability_cents
                    + performance_cents - penalty_cents),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (status NOT IN ('confirmed','settled')
                    OR confirmed_by IS NOT NULL),
                CHECK (status <> 'draft' OR confirmed_by IS NULL),
                CHECK (confirmed_on IS NULL
                    OR confirmed_on >= period_end)
            )
            """,
            "CREATE INDEX dra_settlements_idx"
            " ON dra_settlements(program_id, status, period_start)",
        ),
    ),
)
