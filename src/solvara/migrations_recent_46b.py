"""Schema migration version 46, second half.

Split verbatim from ``migrations_recent_46_48`` so each module stays
small; the aggregator concatenates the statement halves
in original order and the registry sequence is unchanged.
"""

from __future__ import annotations

RECENT_46_B_STATEMENTS: tuple[str, ...] = (
    "CREATE INDEX ev_drivers_fleet_idx" " ON ev_drivers(fleet_name, status)",
    """
            CREATE TABLE ev_driver_assignments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                driver_id INTEGER NOT NULL REFERENCES ev_drivers(id),
                vehicle_id INTEGER NOT NULL REFERENCES ev_vehicles(id),
                starts_on TEXT NOT NULL,
                ends_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('assigned','completed','cancelled')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on IS NULL OR ends_on > starts_on),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'assigned') = (closed_by IS NULL)),
                CHECK (closed_on IS NULL OR closed_on >= starts_on)
            )
            """,
    "CREATE INDEX ev_driver_assignments_driver_idx"
    " ON ev_driver_assignments(driver_id, status, starts_on)",
    "CREATE INDEX ev_driver_assignments_vehicle_idx"
    " ON ev_driver_assignments(vehicle_id, status, starts_on)",
    """
            CREATE TABLE ev_tariff_bands (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                tariff_id INTEGER NOT NULL REFERENCES ev_tariffs(id),
                start_minute INTEGER NOT NULL
                    CHECK (start_minute BETWEEN 0 AND 1439),
                end_minute INTEGER NOT NULL
                    CHECK (end_minute BETWEEN 1 AND 1440),
                price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kwh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('active','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (end_minute > start_minute)
            )
            """,
    "CREATE INDEX ev_tariff_bands_tariff_idx"
    " ON ev_tariff_bands(tariff_id, status, start_minute)",
    """
            CREATE TABLE ev_reservations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                connector_id INTEGER NOT NULL
                    REFERENCES ev_connectors(id),
                vehicle_id INTEGER NOT NULL REFERENCES ev_vehicles(id),
                driver_id INTEGER REFERENCES ev_drivers(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('reserved','checked_in','completed','cancelled',
                     'no_show')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((closed_by IS NULL) = (closed_at IS NULL)),
                CHECK ((status IN ('reserved','checked_in'))
                    = (closed_by IS NULL))
            )
            """,
    "CREATE INDEX ev_reservations_connector_idx"
    " ON ev_reservations(connector_id, status, starts_at)",
    "CREATE INDEX ev_reservations_vehicle_idx" " ON ev_reservations(vehicle_id, status, starts_at)",
    """
            CREATE TABLE ev_charge_cards (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                driver_id INTEGER NOT NULL REFERENCES ev_drivers(id),
                token_ref TEXT NOT NULL,
                issued_on TEXT NOT NULL,
                expires_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('active','suspended','revoked','expired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (expires_on IS NULL OR expires_on > issued_on)
            )
            """,
    "CREATE UNIQUE INDEX ev_charge_cards_token_idx"
    " ON ev_charge_cards(token_ref)"
    " WHERE status IN ('active','suspended')",
    "CREATE INDEX ev_charge_cards_driver_idx" " ON ev_charge_cards(driver_id, status)",
    """
            CREATE TABLE ev_roaming_settlements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                partner_id INTEGER NOT NULL
                    REFERENCES ev_roaming_partners(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                usage_count INTEGER NOT NULL CHECK (usage_count > 0),
                energy_wh INTEGER NOT NULL CHECK (energy_wh > 0),
                gross_cents INTEGER NOT NULL CHECK (gross_cents >= 0),
                commission_cents INTEGER NOT NULL
                    CHECK (commission_cents >= 0),
                net_cents INTEGER NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','paid','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                paid_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK (net_cents = gross_cents - commission_cents),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (status NOT IN ('confirmed','paid')
                    OR confirmed_by IS NOT NULL),
                CHECK (status != 'paid' OR paid_on IS NOT NULL),
                CHECK (confirmed_on IS NULL
                    OR confirmed_on >= period_end),
                CHECK (paid_on IS NULL OR paid_on >= confirmed_on)
            )
            """,
    "CREATE UNIQUE INDEX ev_roaming_settlements_live_idx"
    " ON ev_roaming_settlements(partner_id, period_start,"
    " period_end) WHERE status != 'void'",
    "CREATE INDEX ev_roaming_settlements_partner_idx"
    " ON ev_roaming_settlements(partner_id, status)",
    "ALTER TABLE ev_roaming_usage ADD COLUMN settlement_id"
    " INTEGER REFERENCES ev_roaming_settlements(id)",
    """
            CREATE TABLE ev_battery_health (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                vehicle_id INTEGER NOT NULL REFERENCES ev_vehicles(id),
                measured_on TEXT NOT NULL,
                capacity_wh INTEGER NOT NULL CHECK (capacity_wh > 0),
                cycle_count INTEGER NOT NULL DEFAULT 0
                    CHECK (cycle_count >= 0),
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
                CHECK (verified_on IS NULL OR verified_on >= measured_on)
            )
            """,
    "CREATE INDEX ev_battery_health_vehicle_idx"
    " ON ev_battery_health(vehicle_id, status, measured_on)",
)
