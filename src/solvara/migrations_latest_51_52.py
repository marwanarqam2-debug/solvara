"""Schema migrations (versions 51-52).

Round 96 split this >500-line module: version 51 stay
here, version 52 moved verbatim to smaller range modules,
and this module concatenates them in the original version
order under the existing name, so the registry schema.py
builds is byte-for-byte the same sequence of statements.
"""

from __future__ import annotations

from solvara.migrations_latest_52 import LATEST_52_MIGRATIONS

_LATEST_51_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        51,
        (
            """
            CREATE TABLE ccus_capture_units (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                technology TEXT NOT NULL CHECK (technology IN
                    ('amine','membrane','calcium_looping','oxy_fuel',
                     'direct_air','solid_sorbent')),
                capacity_grams_per_day INTEGER NOT NULL
                    CHECK (capacity_grams_per_day > 0),
                capture_target_bp INTEGER NOT NULL
                    CHECK (capture_target_bp BETWEEN 5000 AND 10000),
                min_load_bp INTEGER NOT NULL
                    CHECK (min_load_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ccus_capture_units_idx" " ON ccus_capture_units(site_id, status)",
            """
            CREATE TABLE ccus_solvent_stocks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ccus_capture_units(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('amine_solvent','solid_sorbent','activated_carbon',
                     'membrane_module','catalyst')),
                capacity_grams INTEGER NOT NULL CHECK (capacity_grams > 0),
                on_hand_grams INTEGER NOT NULL DEFAULT 0
                    CHECK (on_hand_grams >= 0),
                reorder_grams INTEGER NOT NULL CHECK (reorder_grams >= 0),
                cost_cents_per_tonne INTEGER NOT NULL
                    CHECK (cost_cents_per_tonne >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (on_hand_grams <= capacity_grams),
                CHECK (reorder_grams <= capacity_grams)
            )
            """,
            "CREATE INDEX ccus_solvent_stocks_idx" " ON ccus_solvent_stocks(unit_id, status)",
            """
            CREATE TABLE ccus_solvent_moves (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                stock_id INTEGER NOT NULL REFERENCES ccus_solvent_stocks(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('receipt','consume','reclaim','dispose')),
                quantity_grams INTEGER NOT NULL CHECK (quantity_grams > 0),
                occurred_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'confirmed') = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= occurred_on)
            )
            """,
            "CREATE INDEX ccus_solvent_moves_idx"
            " ON ccus_solvent_moves(stock_id, status, occurred_on)",
            """
            CREATE TABLE ccus_capture_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ccus_capture_units(id),
                period_on TEXT NOT NULL,
                flue_grams INTEGER NOT NULL CHECK (flue_grams > 0),
                captured_grams INTEGER NOT NULL CHECK (captured_grams >= 0),
                energy_wh INTEGER NOT NULL CHECK (energy_wh >= 0),
                solvent_grams INTEGER NOT NULL CHECK (solvent_grams >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (captured_grams <= flue_grams),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_on)
            )
            """,
            "CREATE INDEX ccus_capture_records_idx"
            " ON ccus_capture_records(unit_id, status, period_on)",
            """
            CREATE TABLE ccus_storage_sites (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                geology TEXT NOT NULL CHECK (geology IN
                    ('saline_aquifer','depleted_gas','depleted_oil',
                     'basalt','coal_seam')),
                capacity_grams INTEGER NOT NULL CHECK (capacity_grams > 0),
                max_injection_grams_per_day INTEGER NOT NULL
                    CHECK (max_injection_grams_per_day > 0),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar > 0),
                permit_expires_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ccus_storage_sites_idx" " ON ccus_storage_sites(site_id, status)",
            """
            CREATE TABLE ccus_injection_wells (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                storage_id INTEGER NOT NULL REFERENCES ccus_storage_sites(id),
                name TEXT NOT NULL,
                max_rate_grams_per_day INTEGER NOT NULL
                    CHECK (max_rate_grams_per_day > 0),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar > 0),
                depth_milli_m INTEGER NOT NULL CHECK (depth_milli_m > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ccus_injection_wells_idx" " ON ccus_injection_wells(storage_id, status)",
            """
            CREATE TABLE ccus_monitoring_wells (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                storage_id INTEGER NOT NULL REFERENCES ccus_storage_sites(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('pressure','groundwater','soil_gas','temperature')),
                depth_milli_m INTEGER NOT NULL CHECK (depth_milli_m > 0),
                sampling_interval_days INTEGER NOT NULL
                    CHECK (sampling_interval_days BETWEEN 1 AND 366),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ccus_monitoring_wells_idx"
            " ON ccus_monitoring_wells(storage_id, status)",
            """
            CREATE TABLE ccus_monitoring_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES ccus_monitoring_wells(id),
                read_on TEXT NOT NULL,
                pressure_milli_bar INTEGER NOT NULL
                    CHECK (pressure_milli_bar >= 0),
                co2_bp INTEGER NOT NULL CHECK (co2_bp BETWEEN 0 AND 10000),
                temperature_tenths_c INTEGER NOT NULL
                    CHECK (temperature_tenths_c BETWEEN -200 AND 2000),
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
                CHECK (verified_on IS NULL OR verified_on >= read_on)
            )
            """,
            "CREATE INDEX ccus_monitoring_readings_idx"
            " ON ccus_monitoring_readings(well_id, status, read_on)",
            """
            CREATE TABLE ccus_transport_routes (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER REFERENCES ccus_capture_units(id),
                storage_id INTEGER NOT NULL REFERENCES ccus_storage_sites(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('pipeline','ship','rail','truck')),
                max_consignment_grams INTEGER NOT NULL
                    CHECK (max_consignment_grams > 0),
                length_milli_km INTEGER NOT NULL CHECK (length_milli_km >= 0),
                tariff_cents_per_tonne INTEGER NOT NULL
                    CHECK (tariff_cents_per_tonne >= 0),
                loss_target_bp INTEGER NOT NULL
                    CHECK (loss_target_bp BETWEEN 0 AND 5000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ccus_transport_routes_idx"
            " ON ccus_transport_routes(storage_id, status)",
            "CREATE INDEX ccus_transport_routes_2_idx" " ON ccus_transport_routes(unit_id, status)",
            """
            CREATE TABLE ccus_shipments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                route_id INTEGER NOT NULL REFERENCES ccus_transport_routes(id),
                quantity_grams INTEGER NOT NULL CHECK (quantity_grams > 0),
                delivered_grams INTEGER
                    CHECK (delivered_grams IS NULL OR delivered_grams >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','dispatched','in_transit','delivered',
                     'rejected','cancelled')),
                shipped_on TEXT,
                delivered_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (delivered_grams IS NULL
                    OR delivered_grams <= quantity_grams),
                CHECK ((status IN ('planned','cancelled'))
                    = (shipped_on IS NULL)),
                CHECK ((status IN ('delivered','rejected'))
                    = (delivered_on IS NOT NULL)),
                CHECK ((status = 'delivered') = (delivered_grams IS NOT NULL)),
                CHECK (delivered_on IS NULL OR delivered_on >= shipped_on)
            )
            """,
            "CREATE INDEX ccus_shipments_idx" " ON ccus_shipments(route_id, status)",
            """
            CREATE TABLE ccus_injections (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES ccus_injection_wells(id),
                injected_on TEXT NOT NULL,
                quantity_grams INTEGER NOT NULL CHECK (quantity_grams > 0),
                pressure_milli_bar INTEGER NOT NULL
                    CHECK (pressure_milli_bar > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= injected_on)
            )
            """,
            "CREATE INDEX ccus_injections_idx" " ON ccus_injections(well_id, status, injected_on)",
            """
            CREATE TABLE ccus_leakage_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                storage_id INTEGER NOT NULL REFERENCES ccus_storage_sites(id),
                source TEXT NOT NULL CHECK (source IN
                    ('injection_well','monitoring_well','caprock',
                     'pipeline','unknown')),
                detected_on TEXT NOT NULL,
                estimated_grams INTEGER NOT NULL CHECK (estimated_grams > 0),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                status TEXT NOT NULL CHECK (status IN
                    ('reported','investigating','contained',
                     'remediated','closed')),
                contained_on TEXT,
                closed_by TEXT,
                closed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (contained_on IS NULL OR contained_on >= detected_on),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK (closed_on IS NULL OR closed_on >= detected_on)
            )
            """,
            "CREATE INDEX ccus_leakage_events_idx"
            " ON ccus_leakage_events(storage_id, status, detected_on)",
            """
            CREATE TABLE ccus_credits (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                kind TEXT NOT NULL CHECK (kind IN ('credit','allowance')),
                vintage_year INTEGER NOT NULL
                    CHECK (vintage_year BETWEEN 2000 AND 2100),
                quantity_grams INTEGER NOT NULL CHECK (quantity_grams > 0),
                price_cents_per_tonne INTEGER NOT NULL
                    CHECK (price_cents_per_tonne >= 0),
                issued_on TEXT NOT NULL,
                expires_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('issued','active','suspended','cancelled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (expires_on > issued_on)
            )
            """,
            "CREATE INDEX ccus_credits_idx" " ON ccus_credits(status, expires_on)",
            """
            CREATE TABLE ccus_credit_moves (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                credit_id INTEGER NOT NULL REFERENCES ccus_credits(id),
                kind TEXT NOT NULL CHECK (kind IN ('surrender','sale')),
                quantity_grams INTEGER NOT NULL CHECK (quantity_grams > 0),
                occurred_on TEXT NOT NULL,
                counterparty TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'confirmed') = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= occurred_on)
            )
            """,
            "CREATE INDEX ccus_credit_moves_idx"
            " ON ccus_credit_moves(credit_id, status, occurred_on)",
            """
            CREATE TABLE ccus_mrv_reports (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                storage_id INTEGER NOT NULL REFERENCES ccus_storage_sites(id),
                period TEXT NOT NULL CHECK (length(period) = 7),
                reported_injected_grams INTEGER NOT NULL
                    CHECK (reported_injected_grams >= 0),
                reported_leaked_grams INTEGER NOT NULL
                    CHECK (reported_leaked_grams >= 0),
                tolerance_bp INTEGER NOT NULL
                    CHECK (tolerance_bp BETWEEN 0 AND 5000),
                verifier TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK (status IN
                    ('draft','submitted','verified','rejected')),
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
            "CREATE INDEX ccus_mrv_reports_idx" " ON ccus_mrv_reports(storage_id, status, period)",
            "CREATE UNIQUE INDEX ccus_capture_records_day_idx"
            " ON ccus_capture_records(unit_id, period_on) WHERE status != 'void'",
            "CREATE UNIQUE INDEX ccus_monitoring_readings_day_idx"
            " ON ccus_monitoring_readings(well_id, read_on) WHERE status != 'void'",
            "CREATE UNIQUE INDEX ccus_injections_day_idx"
            " ON ccus_injections(well_id, injected_on)",
            "CREATE UNIQUE INDEX ccus_mrv_reports_period_idx"
            " ON ccus_mrv_reports(storage_id, period) WHERE status != 'rejected'",
        ),
    ),
)

LATEST_51_52_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _LATEST_51_MIGRATIONS + LATEST_52_MIGRATIONS
)
