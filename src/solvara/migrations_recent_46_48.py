"""Schema migrations (versions 46-48).

Round 96 split this >500-line module: version 46 stay
here, version 47, version 48 moved verbatim to smaller range modules,
and this module concatenates them in the original version
order under the existing name, so the registry schema.py
builds is byte-for-byte the same sequence of statements.
"""

from __future__ import annotations

from solvara.migrations_recent_46b import RECENT_46_B_STATEMENTS
from solvara.migrations_recent_47 import RECENT_47_MIGRATIONS
from solvara.migrations_recent_48 import RECENT_48_MIGRATIONS

_RECENT_46_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        46,
        (
            """
            CREATE TABLE ev_hubs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                grid_connection_w INTEGER NOT NULL
                    CHECK (grid_connection_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','suspended','closed')),
                opened_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status NOT IN ('active','suspended')
                    OR opened_on IS NOT NULL)
            )
            """,
            "CREATE INDEX ev_hubs_site_idx ON ev_hubs(site_id, status)",
            "ALTER TABLE ev_chargers ADD COLUMN hub_id INTEGER" " REFERENCES ev_hubs(id)",
            "CREATE INDEX ev_chargers_hub_idx ON ev_chargers(hub_id, status)",
            """
            CREATE TABLE ev_connectors (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                charger_id INTEGER NOT NULL REFERENCES ev_chargers(id),
                connector_type TEXT NOT NULL CHECK (connector_type IN
                    ('ccs','chademo','type2','type1','nacs')),
                max_power_w INTEGER NOT NULL CHECK (max_power_w > 0),
                bidirectional INTEGER NOT NULL DEFAULT 0
                    CHECK (bidirectional IN (0, 1)),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','available','faulted','maintenance',
                     'retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ev_connectors_charger_idx"
            " ON ev_connectors(charger_id, status, connector_type)",
            "ALTER TABLE ev_vehicles ADD COLUMN connector_type TEXT"
            " CHECK (connector_type IS NULL OR connector_type IN"
            " ('ccs','chademo','type2','type1','nacs'))",
            "ALTER TABLE charging_sessions ADD COLUMN connector_id"
            " INTEGER REFERENCES ev_connectors(id)",
            "ALTER TABLE charging_sessions ADD COLUMN session_fee_cents"
            " INTEGER NOT NULL DEFAULT 0 CHECK (session_fee_cents >= 0)",
            """
            CREATE TABLE ev_tariffs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('retail','fleet','roaming')),
                price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kwh >= 0),
                export_price_micro_cents_per_kwh INTEGER
                    CHECK (export_price_micro_cents_per_kwh IS NULL
                        OR export_price_micro_cents_per_kwh >= 0),
                session_fee_cents INTEGER NOT NULL DEFAULT 0
                    CHECK (session_fee_cents >= 0),
                valid_from TEXT NOT NULL,
                valid_to TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (valid_to IS NULL OR valid_to > valid_from)
            )
            """,
            "CREATE INDEX ev_tariffs_site_idx" " ON ev_tariffs(site_id, kind, status, valid_from)",
            """
            CREATE TABLE ev_load_caps (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                hub_id INTEGER NOT NULL REFERENCES ev_hubs(id),
                cap_w INTEGER NOT NULL CHECK (cap_w > 0),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                reason TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((approved_by IS NULL) = (approved_at IS NULL)),
                CHECK (status != 'active' OR approved_by IS NOT NULL)
            )
            """,
            "CREATE INDEX ev_load_caps_hub_idx" " ON ev_load_caps(hub_id, status, starts_at)",
            """
            CREATE TABLE ev_roaming_partners (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                country_code TEXT NOT NULL,
                commission_bp INTEGER NOT NULL
                    CHECK (commission_bp BETWEEN 0 AND 10000),
                starts_on TEXT NOT NULL,
                ends_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on IS NULL OR ends_on > starts_on)
            )
            """,
            "CREATE INDEX ev_roaming_partners_status_idx"
            " ON ev_roaming_partners(status, country_code)",
            """
            CREATE TABLE ev_roaming_usage (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                partner_id INTEGER NOT NULL
                    REFERENCES ev_roaming_partners(id),
                vehicle_id INTEGER REFERENCES ev_vehicles(id),
                external_ref TEXT NOT NULL,
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                energy_wh INTEGER NOT NULL CHECK (energy_wh > 0),
                amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
                commission_cents INTEGER NOT NULL
                    CHECK (commission_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','settled','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK (commission_cents <= amount_cents),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK (status NOT IN ('verified','settled')
                    OR verified_by IS NOT NULL),
                CHECK (status NOT IN ('recorded','void')
                    OR verified_by IS NULL)
            )
            """,
            "CREATE UNIQUE INDEX ev_roaming_usage_ref_idx"
            " ON ev_roaming_usage(partner_id, external_ref)"
            " WHERE status != 'void'",
            "CREATE INDEX ev_roaming_usage_partner_idx"
            " ON ev_roaming_usage(partner_id, status, starts_at)",
            """
            CREATE TABLE ev_drivers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                licence_ref TEXT NOT NULL,
                licence_expires_on TEXT NOT NULL,
                fleet_name TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            *RECENT_46_B_STATEMENTS,
        ),
    ),
)

RECENT_46_48_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _RECENT_46_MIGRATIONS + RECENT_47_MIGRATIONS + RECENT_48_MIGRATIONS
)
