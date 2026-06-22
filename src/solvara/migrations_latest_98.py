"""Schema migration (version 98): maritime green-corridor bunkering.

Version 97 is reserved by the parallel round; gaps are tolerated
until the rounds merge in order. This register is the operations
ledger for a green shipping corridor's bunkering terminals: the
shore tanks, bunkering barges and truck-to-ship rigs that put
green methanol or green ammonia into vessels calling on the
corridor. A terminal fixes its port, fuel, delivery mode,
storage capacity, maximum bunkering rate, the carbon-intensity
ceiling and purity floor a parcel must meet to be bunkered
there, and the deepest draft it can berth. A fuel parcel is one
delivered quantity of that fuel with measured purity, water
content and carbon intensity, deriving a green / transition /
off-spec grade. A vessel call is one bunkering event drawing on
one approved parcel: delivered mass against the vessel's tank
capacity and the parcel's remaining quantity, duration against
the terminal's rate cap and draft against its berth limit, with
delivered energy (from the fuel's energy density), carbon grade,
tank fill and mean rate all derived, never typed. A safety check
records leak, gas-detector coverage, emergency-shutdown response
and hose pressure, deriving a sound / watch / stop health.

Distinct from offshore marine operations (``marine_*``: vessel
port calls, cargo and conventional fuel bunkered as one quantity
among many), the hydrogen network (``h2net_*``: pipeline
linepack and offtake) and SAF e-kerosene (``saf_*``: jet-fuel
synthesis batches): nothing here sails, pipelines hydrogen or
makes jet fuel. The questions are whether the parcel in the tank
is genuinely green, whether the vessel took it inside the
terminal's rate, draft and carbon limits, and whether the
terminal's safety evidence is current. Approval, retirement and
verification are second-person throughout.
"""

from __future__ import annotations

LATEST_98_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        98,
        (
            """
            CREATE TABLE gcb_terminals (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                port_ref TEXT NOT NULL,
                terminal_ref TEXT NOT NULL,
                fuel_kind TEXT NOT NULL CHECK (fuel_kind IN
                    ('methanol','ammonia')),
                delivery_mode TEXT NOT NULL
                    CHECK (delivery_mode IN
                    ('shore_tank','bunkering_barge',
                     'truck_to_ship')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT NOT NULL,
                storage_capacity_kg_milli INTEGER NOT NULL
                    CHECK (storage_capacity_kg_milli
                        BETWEEN 1000000 AND 1000000000000),
                max_rate_kg_min_milli INTEGER NOT NULL
                    CHECK (max_rate_kg_min_milli
                        BETWEEN 1000 AND 5000000),
                max_carbon_milli_g_mj INTEGER NOT NULL
                    CHECK (max_carbon_milli_g_mj
                        BETWEEN 0 AND 100000),
                min_purity_bp INTEGER NOT NULL
                    CHECK (min_purity_bp BETWEEN 9000 AND 10000),
                max_draft_milli_m INTEGER NOT NULL
                    CHECK (max_draft_milli_m
                        BETWEEN 1000 AND 30000),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired')
                    = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX gcb_terminals_idx"
            " ON gcb_terminals(site_id, fuel_kind, status)",
            "CREATE UNIQUE INDEX gcb_terminals_live_idx"
            " ON gcb_terminals(site_id, port_ref, terminal_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE gcb_parcels (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                terminal_id INTEGER NOT NULL
                    REFERENCES gcb_terminals(id),
                parcel_ref TEXT NOT NULL,
                fuel_kind TEXT NOT NULL CHECK (fuel_kind IN
                    ('methanol','ammonia')),
                status TEXT NOT NULL CHECK (status IN
                    ('received','approved','consumed','rejected')),
                received_on TEXT NOT NULL,
                quantity_kg_milli INTEGER NOT NULL
                    CHECK (quantity_kg_milli
                        BETWEEN 1 AND 1000000000000),
                purity_bp INTEGER NOT NULL
                    CHECK (purity_bp BETWEEN 1 AND 10000),
                water_bp INTEGER NOT NULL
                    CHECK (water_bp BETWEEN 0 AND 10000),
                carbon_milli_g_mj INTEGER NOT NULL
                    CHECK (carbon_milli_g_mj
                        BETWEEN 0 AND 200000),
                grade TEXT NOT NULL CHECK (grade IN
                    ('green','transition','off_spec')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('approved','consumed')
                    OR approved_by IS NOT NULL)
            )
            """,
            "CREATE INDEX gcb_parcels_idx"
            " ON gcb_parcels(terminal_id, fuel_kind, status)",
            "CREATE UNIQUE INDEX gcb_parcels_live_idx"
            " ON gcb_parcels(terminal_id, parcel_ref)"
            " WHERE status <> 'rejected'",
            """
            CREATE TABLE gcb_calls (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                terminal_id INTEGER NOT NULL
                    REFERENCES gcb_terminals(id),
                parcel_id INTEGER NOT NULL
                    REFERENCES gcb_parcels(id),
                vessel_ref TEXT NOT NULL,
                call_ref TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                called_on TEXT NOT NULL,
                delivered_kg_milli INTEGER NOT NULL
                    CHECK (delivered_kg_milli
                        BETWEEN 1 AND 1000000000000),
                vessel_capacity_kg_milli INTEGER NOT NULL
                    CHECK (vessel_capacity_kg_milli
                        BETWEEN 1 AND 1000000000000),
                duration_minutes INTEGER NOT NULL
                    CHECK (duration_minutes BETWEEN 1 AND 10080),
                draft_milli_m INTEGER NOT NULL
                    CHECK (draft_milli_m BETWEEN 0 AND 40000),
                delivered_energy_mj_milli INTEGER NOT NULL
                    CHECK (delivered_energy_mj_milli
                        BETWEEN 0 AND 100000000000000),
                carbon_grade TEXT NOT NULL CHECK (carbon_grade IN
                    ('A','B','C','D')),
                fill_bp INTEGER NOT NULL
                    CHECK (fill_bp BETWEEN 0 AND 10000),
                rate_kg_min_milli INTEGER NOT NULL
                    CHECK (rate_kg_min_milli
                        BETWEEN 0 AND 1000000000),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (delivered_kg_milli
                    <= vessel_capacity_kg_milli),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX gcb_calls_idx"
            " ON gcb_calls(terminal_id, status, called_on)",
            "CREATE UNIQUE INDEX gcb_calls_live_idx"
            " ON gcb_calls(terminal_id, call_ref)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE gcb_safety_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                terminal_id INTEGER NOT NULL
                    REFERENCES gcb_terminals(id),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                checked_on TEXT NOT NULL,
                leak_ppm INTEGER NOT NULL
                    CHECK (leak_ppm BETWEEN 0 AND 100000),
                detector_coverage_bp INTEGER NOT NULL
                    CHECK (detector_coverage_bp
                        BETWEEN 0 AND 10000),
                esd_response_seconds INTEGER NOT NULL
                    CHECK (esd_response_seconds BETWEEN 0 AND 3600),
                hose_pressure_milli_bar INTEGER NOT NULL
                    CHECK (hose_pressure_milli_bar
                        BETWEEN 0 AND 100000),
                health TEXT NOT NULL CHECK (health IN
                    ('sound','watch','stop')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX gcb_safety_idx"
            " ON gcb_safety_checks(terminal_id, status, checked_on)",
            "CREATE UNIQUE INDEX gcb_safety_live_idx"
            " ON gcb_safety_checks(terminal_id, checked_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
