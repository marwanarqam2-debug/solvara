"""Later schema migrations (versions 17-21), split from migrations_late.

Append-only; schema.py concatenates early, mid, late, later and
final tuples in version order and contiguity is checked on apply.
Versions 22 and later live in ``migrations_final``.
"""

from __future__ import annotations

from solvara.migrations_later_20_21 import LATER_20_21_MIGRATIONS

_LATER_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        17,
        (
            """
            CREATE TABLE warranties (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                provider TEXT NOT NULL,
                kind TEXT NOT NULL
                    CHECK (kind IN ('parts','labour','full','performance')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                claim_limit_cents INTEGER
                    CHECK (claim_limit_cents IS NULL OR claim_limit_cents > 0),
                status TEXT NOT NULL CHECK (status IN ('active','void')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX warranties_asset_idx ON warranties(asset_id, status)",
            """
            CREATE TABLE warranty_claims (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                warranty_id INTEGER NOT NULL REFERENCES warranties(id),
                fault_id INTEGER REFERENCES faults(id),
                title TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','submitted','approved','rejected','settled','withdrawn')),
                claimed_cents INTEGER NOT NULL CHECK (claimed_cents > 0),
                approved_cents INTEGER
                    CHECK (approved_cents IS NULL OR approved_cents >= 0),
                submitted_by TEXT NOT NULL DEFAULT '',
                decided_by TEXT NOT NULL DEFAULT '',
                decision_note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX claims_warranty_idx ON warranty_claims(warranty_id, status)",
            """
            CREATE TABLE emission_factors (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                region TEXT NOT NULL,
                kg_co2e_per_mwh_milli INTEGER NOT NULL
                    CHECK (kg_co2e_per_mwh_milli >= 0),
                valid_from TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX emission_region_idx" " ON emission_factors(region, valid_from)",
        ),
    ),
    (
        18,
        (
            """
            CREATE TABLE alarm_rules (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER REFERENCES assets(id),
                name TEXT NOT NULL,
                metric TEXT NOT NULL CHECK (metric IN
                    ('power','temperature','soc','voltage','frequency','status')),
                comparator TEXT NOT NULL CHECK (comparator IN ('above','below')),
                threshold_milli INTEGER NOT NULL,
                severity TEXT NOT NULL CHECK (severity IN
                    ('info','warning','major','critical')),
                deadband_milli INTEGER NOT NULL DEFAULT 0
                    CHECK (deadband_milli >= 0),
                delay_seconds INTEGER NOT NULL DEFAULT 0
                    CHECK (delay_seconds >= 0 AND delay_seconds <= 86400),
                enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
                status TEXT NOT NULL
                    CHECK (status IN ('active','disabled','retired')),
                pending_since TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX alarm_rules_site_idx ON alarm_rules(site_id, status)",
            "CREATE INDEX alarm_rules_asset_idx ON alarm_rules(asset_id, status)",
            """
            CREATE TABLE alarms (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                rule_id INTEGER NOT NULL REFERENCES alarm_rules(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER REFERENCES assets(id),
                severity TEXT NOT NULL CHECK (severity IN
                    ('info','warning','major','critical')),
                status TEXT NOT NULL CHECK (status IN
                    ('active','acknowledged','shelved','cleared')),
                raised_at TEXT NOT NULL,
                ack_at TEXT,
                ack_by TEXT NOT NULL DEFAULT '',
                shelved_until TEXT,
                shelved_by TEXT NOT NULL DEFAULT '',
                shelve_reason TEXT NOT NULL DEFAULT '',
                cleared_at TEXT,
                cleared_by TEXT NOT NULL DEFAULT '',
                clear_note TEXT NOT NULL DEFAULT '',
                escalated_at TEXT,
                peak_value_milli INTEGER NOT NULL,
                last_value_milli INTEGER NOT NULL,
                raise_count INTEGER NOT NULL DEFAULT 1 CHECK (raise_count >= 1),
                message TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX alarms_site_idx ON alarms(site_id, status, raised_at)",
            "CREATE INDEX alarms_rule_idx ON alarms(rule_id, status)",
            "CREATE INDEX alarms_asset_idx ON alarms(asset_id, status)",
            """
            CREATE TABLE alarm_events (
                id INTEGER PRIMARY KEY,
                alarm_id INTEGER NOT NULL REFERENCES alarms(id),
                at TEXT NOT NULL,
                actor TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('raised','acknowledged','shelved','unshelved',
                     'cleared','escalated','re_raised')),
                detail TEXT NOT NULL DEFAULT ''
            )
            """,
            "CREATE INDEX alarm_events_alarm_idx ON alarm_events(alarm_id, at)",
            "CREATE INDEX alarm_events_at_idx ON alarm_events(at, kind)",
        ),
    ),
    (
        19,
        (
            """
            CREATE TABLE land_leases (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                landlord TEXT NOT NULL,
                parcel_ref TEXT NOT NULL,
                area_m2 INTEGER NOT NULL CHECK (area_m2 > 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                annual_rent_cents INTEGER NOT NULL CHECK (annual_rent_cents >= 0),
                rent_escalation_bp INTEGER NOT NULL DEFAULT 0
                    CHECK (rent_escalation_bp >= 0 AND rent_escalation_bp <= 10000),
                payment_frequency TEXT NOT NULL
                    CHECK (payment_frequency IN ('monthly','quarterly','annual')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                notice_period_days INTEGER NOT NULL DEFAULT 90
                    CHECK (notice_period_days >= 0 AND notice_period_days <= 3650),
                renewal_option INTEGER NOT NULL DEFAULT 0
                    CHECK (renewal_option IN (0, 1)),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX land_leases_site_idx" " ON land_leases(site_id, parcel_ref, status)",
            """
            CREATE TABLE lease_payments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                lease_id INTEGER NOT NULL REFERENCES land_leases(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                due_on TEXT NOT NULL,
                amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
                paid_cents INTEGER NOT NULL DEFAULT 0 CHECK (paid_cents >= 0),
                waived_cents INTEGER NOT NULL DEFAULT 0 CHECK (waived_cents >= 0),
                status TEXT NOT NULL
                    CHECK (status IN ('scheduled','paid','waived')),
                paid_on TEXT,
                reference TEXT NOT NULL DEFAULT '',
                waive_reason TEXT NOT NULL DEFAULT '',
                generated_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK (paid_cents + waived_cents <= amount_cents),
                UNIQUE (lease_id, due_on)
            )
            """,
            "CREATE INDEX lease_payments_due_idx" " ON lease_payments(status, due_on)",
            """
            CREATE TABLE site_permits (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('planning','environmental','grid_connection','building',
                     'operating','other')),
                authority TEXT NOT NULL,
                reference TEXT NOT NULL,
                issued_on TEXT,
                expires_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('applied','granted','refused','expired','revoked')),
                conditions TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (expires_on IS NULL OR issued_on IS NULL
                       OR expires_on > issued_on)
            )
            """,
            "CREATE INDEX site_permits_site_idx" " ON site_permits(site_id, kind, status)",
            """
            CREATE TABLE insurance_policies (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER REFERENCES sites(id),
                asset_id INTEGER REFERENCES assets(id),
                insurer TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('property','business_interruption','liability','cyber')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                premium_cents INTEGER NOT NULL CHECK (premium_cents >= 0),
                deductible_cents INTEGER NOT NULL CHECK (deductible_cents >= 0),
                cover_limit_cents INTEGER NOT NULL CHECK (cover_limit_cents > 0),
                status TEXT NOT NULL
                    CHECK (status IN ('active','void','expired')),
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (site_id IS NOT NULL OR asset_id IS NOT NULL),
                CHECK (ends_on > starts_on),
                CHECK (deductible_cents <= cover_limit_cents)
            )
            """,
            "CREATE INDEX insurance_policies_site_idx"
            " ON insurance_policies(site_id, kind, status)",
            "CREATE INDEX insurance_policies_asset_idx"
            " ON insurance_policies(asset_id, kind, status)",
            """
            CREATE TABLE insurance_claims (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                policy_id INTEGER NOT NULL REFERENCES insurance_policies(id),
                incident_ref TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','submitted','approved','rejected','settled',
                     'withdrawn')),
                claimed_cents INTEGER NOT NULL CHECK (claimed_cents > 0),
                approved_cents INTEGER
                    CHECK (approved_cents IS NULL OR approved_cents >= 0),
                deductible_cents INTEGER
                    CHECK (deductible_cents IS NULL OR deductible_cents >= 0),
                net_payable_cents INTEGER
                    CHECK (net_payable_cents IS NULL OR net_payable_cents >= 0),
                created_by TEXT NOT NULL,
                submitted_by TEXT NOT NULL DEFAULT '',
                submitted_on TEXT,
                decided_by TEXT NOT NULL DEFAULT '',
                decided_on TEXT,
                decision_note TEXT NOT NULL DEFAULT '',
                settled_on TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX insurance_claims_policy_idx" " ON insurance_claims(policy_id, status)",
        ),
    ),
)

LATER_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _LATER_MIGRATIONS + LATER_20_21_MIGRATIONS
)
