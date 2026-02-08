"""Schema migration (version 86): guarantees-of-origin registry.

Version 85 is reserved by the parallel round; gaps are tolerated
until the rounds merge in order. This register is the portfolio
carbon-accounting ledger for guarantees of origin (GOs) and their
REC/REGO/I-REC cousins: one certificate per megawatt-hour of
renewable generation, issued against a metered vintage period at
one site under one scheme, carrying a contiguous serial block
that may never overlap another live block in the same scheme.
Certificates then move by transfer or leave the market by
cancellation for a named beneficiary and reporting year; both
draw on the same issued balance, so a megawatt-hour can never be
transferred and cancelled, or cancelled twice. Vintage expiry is
fixed at issuance from the account's expiry window, and audit
statements close a period with derived issued, transferred,
cancelled, expired and residual quantities plus the avoided
emissions those cancellations support. Distinct from the carbon
credit registry (tCO2e serials under VCS/Gold Standard), from
corporate PPA contracting (the energy contract, not the
certificate), and from community solar (subscriber allocations,
not tradable certificates). Approval, verification, transfer and
cancellation confirmation, and statement issue are second-person.
"""

from __future__ import annotations

LATEST_86_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        86,
        (
            """
            CREATE TABLE go_accounts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                holder_ref TEXT NOT NULL,
                scheme TEXT NOT NULL CHECK (scheme IN
                    ('eu_go','uk_rego','us_rec','irec','other')),
                registry_ref TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','closed')),
                opened_on TEXT NOT NULL,
                expiry_months INTEGER NOT NULL
                    CHECK (expiry_months BETWEEN 6 AND 36),
                grid_factor_g_kwh INTEGER NOT NULL
                    CHECK (grid_factor_g_kwh BETWEEN 1 AND 2000),
                residual_factor_g_kwh INTEGER NOT NULL
                    CHECK (residual_factor_g_kwh BETWEEN 1 AND 2000),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL))
            )
            """,
            "CREATE INDEX go_accounts_idx ON go_accounts(scheme, status)",
            "CREATE UNIQUE INDEX go_accounts_live_idx"
            " ON go_accounts(holder_ref, scheme) WHERE status <> 'closed'",
            """
            CREATE TABLE go_issuances (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                account_id INTEGER NOT NULL REFERENCES go_accounts(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                technology TEXT NOT NULL CHECK (technology IN
                    ('solar','wind','hydro','geothermal','biomass',
                     'marine')),
                meter_ref TEXT NOT NULL,
                vintage_start TEXT NOT NULL,
                vintage_end TEXT NOT NULL,
                issued_on TEXT NOT NULL,
                expires_on TEXT NOT NULL,
                quantity_mwh INTEGER NOT NULL
                    CHECK (quantity_mwh > 0),
                serial_start INTEGER NOT NULL CHECK (serial_start > 0),
                serial_end INTEGER NOT NULL CHECK (serial_end > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('issued','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (vintage_end >= vintage_start),
                CHECK (issued_on > vintage_end),
                CHECK (expires_on > vintage_end),
                CHECK (serial_end - serial_start + 1 = quantity_mwh),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX go_issuances_idx"
            " ON go_issuances(account_id, status, vintage_start)",
            "CREATE INDEX go_issuances_site_idx"
            " ON go_issuances(site_id, status, expires_on)",
            "CREATE UNIQUE INDEX go_issuances_meter_idx"
            " ON go_issuances(site_id, meter_ref, vintage_start,"
            " vintage_end) WHERE status <> 'void'",
            """
            CREATE TABLE go_transfers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                issuance_id INTEGER NOT NULL
                    REFERENCES go_issuances(id),
                from_holder TEXT NOT NULL,
                to_holder TEXT NOT NULL,
                quantity_mwh INTEGER NOT NULL
                    CHECK (quantity_mwh > 0),
                transferred_on TEXT NOT NULL,
                price_cents_mwh INTEGER NOT NULL DEFAULT 0
                    CHECK (price_cents_mwh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','confirmed','void')),
                confirmed_by TEXT,
                confirmed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (from_holder <> to_holder),
                CHECK ((confirmed_by IS NULL)
                    = (confirmed_on IS NULL)),
                CHECK ((status = 'confirmed')
                    = (confirmed_by IS NOT NULL))
            )
            """,
            "CREATE INDEX go_transfers_idx"
            " ON go_transfers(issuance_id, status, transferred_on)",
            "CREATE UNIQUE INDEX go_transfers_live_idx"
            " ON go_transfers(issuance_id, from_holder, to_holder,"
            " transferred_on, quantity_mwh) WHERE status <> 'void'",
            """
            CREATE TABLE go_cancellations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                issuance_id INTEGER NOT NULL
                    REFERENCES go_issuances(id),
                beneficiary_ref TEXT NOT NULL,
                purpose TEXT NOT NULL CHECK (purpose IN
                    ('scope2_market','disclosure','compliance',
                     'voluntary')),
                quantity_mwh INTEGER NOT NULL
                    CHECK (quantity_mwh > 0),
                cancelled_on TEXT NOT NULL,
                reporting_year INTEGER NOT NULL
                    CHECK (reporting_year BETWEEN 2000 AND 2100),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','confirmed','void')),
                confirmed_by TEXT,
                confirmed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL)
                    = (confirmed_on IS NULL)),
                CHECK ((status = 'confirmed')
                    = (confirmed_by IS NOT NULL))
            )
            """,
            "CREATE INDEX go_cancellations_idx"
            " ON go_cancellations(issuance_id, status, cancelled_on)",
            "CREATE UNIQUE INDEX go_cancellations_live_idx"
            " ON go_cancellations(issuance_id, beneficiary_ref,"
            " purpose, reporting_year, quantity_mwh)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE go_statements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                account_id INTEGER NOT NULL REFERENCES go_accounts(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                scope TEXT NOT NULL CHECK (scope IN
                    ('annual','quarterly','audit','disclosure')),
                auditor_ref TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK (status IN
                    ('draft','issued','void')),
                issued_by TEXT,
                issued_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end >= period_start),
                CHECK ((issued_by IS NULL) = (issued_on IS NULL)),
                CHECK ((status = 'issued')
                    = (issued_by IS NOT NULL))
            )
            """,
            "CREATE INDEX go_statements_idx"
            " ON go_statements(account_id, status, period_start)",
            "CREATE UNIQUE INDEX go_statements_live_idx"
            " ON go_statements(account_id, scope, period_start,"
            " period_end) WHERE status <> 'void'",
        ),
    ),
)
