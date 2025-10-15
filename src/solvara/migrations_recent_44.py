"""Schema migrations (version 44), split from ``migrations_recent_43_45``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_recent_43_45`` module without editing a statement;
``migrations_recent_43_45`` concatenates them back in version order.
"""

from __future__ import annotations

RECENT_44_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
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
)
