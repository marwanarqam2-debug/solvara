"""Schema migration (version 102): EV battery-swap station network.

Version 101 is reserved by the parallel round; gaps are tolerated
until the rounds merge in order. This register is the operations
ledger for a network that swaps a depleted traction pack for a
charged one instead of charging the vehicle in place. A swap
station fixes its vehicle kind, swap mode, bay count, charged-pack
slot capacity, and the promises a swap must meet there: the
turnaround ceiling, the ready-pack state-of-charge floor and the
pack health floor. A pack inventory lot is one delivered quantity
of packs allocated to one station, with measured state of health
and internal resistance deriving a premium / standard / off-spec
grade. A swap transaction is one vehicle turnaround drawing one
pack from one approved lot: duration, incoming and outgoing
state of charge and installed-pack health derive the turnaround
grade, charge gain and energy handed over, never typed. A safety
check records connector wear, thermal-sensor coverage, coolant
leak and insulation resistance, deriving a sound / watch / stop
health.

Distinct from EV charging and V2G (``ev_*``: energy delivered
through a cable while the vehicle waits), second-life packs
(``secondlife_*``: retired packs graded for stationary reuse)
and the gigafactory (``giga_*``: making and forming new cells):
nothing here charges a parked vehicle, repurposes a retired
pack or manufactures one. The questions are whether a charged,
healthy pack was ready, whether the swap met its turnaround and
charge promises, and whether the station's safety evidence is
current. Approval, retirement and verification are second-person
throughout.
"""

from __future__ import annotations

LATEST_102_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        102,
        (
            """
            CREATE TABLE bswap_stations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                network_ref TEXT NOT NULL,
                station_ref TEXT NOT NULL,
                vehicle_kind TEXT NOT NULL CHECK (vehicle_kind IN
                    ('passenger_car','van','truck')),
                swap_mode TEXT NOT NULL
                    CHECK (swap_mode IN
                    ('robotic','drive_through','manual_assist')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT NOT NULL,
                bay_count INTEGER NOT NULL
                    CHECK (bay_count BETWEEN 1 AND 64),
                pack_slots INTEGER NOT NULL
                    CHECK (pack_slots BETWEEN 1 AND 512),
                max_turnaround_seconds INTEGER NOT NULL
                    CHECK (max_turnaround_seconds
                        BETWEEN 60 AND 3600),
                min_ready_soc_bp INTEGER NOT NULL
                    CHECK (min_ready_soc_bp
                        BETWEEN 5000 AND 10000),
                min_pack_health_bp INTEGER NOT NULL
                    CHECK (min_pack_health_bp
                        BETWEEN 5000 AND 10000),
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
            "CREATE INDEX bswap_stations_idx"
            " ON bswap_stations(site_id, vehicle_kind, status)",
            "CREATE UNIQUE INDEX bswap_stations_live_idx"
            " ON bswap_stations(site_id, network_ref, station_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE bswap_pack_lots (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                station_id INTEGER NOT NULL
                    REFERENCES bswap_stations(id),
                lot_ref TEXT NOT NULL,
                chemistry TEXT NOT NULL CHECK (chemistry IN
                    ('lfp','nmc','nca')),
                status TEXT NOT NULL CHECK (status IN
                    ('received','approved','depleted','rejected')),
                received_on TEXT NOT NULL,
                pack_count INTEGER NOT NULL
                    CHECK (pack_count BETWEEN 1 AND 512),
                nominal_kwh_milli INTEGER NOT NULL
                    CHECK (nominal_kwh_milli
                        BETWEEN 1000 AND 1000000),
                soh_bp INTEGER NOT NULL
                    CHECK (soh_bp BETWEEN 1 AND 10000),
                resistance_mohm_milli INTEGER NOT NULL
                    CHECK (resistance_mohm_milli
                        BETWEEN 0 AND 1000000),
                grade TEXT NOT NULL CHECK (grade IN
                    ('premium','standard','off_spec')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('approved','depleted')
                    OR approved_by IS NOT NULL)
            )
            """,
            "CREATE INDEX bswap_pack_lots_idx"
            " ON bswap_pack_lots(station_id, chemistry, status)",
            "CREATE UNIQUE INDEX bswap_pack_lots_live_idx"
            " ON bswap_pack_lots(station_id, lot_ref)"
            " WHERE status <> 'rejected'",
            """
            CREATE TABLE bswap_swaps (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                station_id INTEGER NOT NULL
                    REFERENCES bswap_stations(id),
                lot_id INTEGER NOT NULL
                    REFERENCES bswap_pack_lots(id),
                swap_ref TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                swapped_on TEXT NOT NULL,
                duration_seconds INTEGER NOT NULL
                    CHECK (duration_seconds BETWEEN 1 AND 7200),
                incoming_soc_bp INTEGER NOT NULL
                    CHECK (incoming_soc_bp BETWEEN 0 AND 10000),
                outgoing_soc_bp INTEGER NOT NULL
                    CHECK (outgoing_soc_bp BETWEEN 0 AND 10000),
                pack_soh_bp INTEGER NOT NULL
                    CHECK (pack_soh_bp BETWEEN 1 AND 10000),
                soc_gain_bp INTEGER NOT NULL
                    CHECK (soc_gain_bp BETWEEN 1 AND 10000),
                energy_kwh_milli INTEGER NOT NULL
                    CHECK (energy_kwh_milli
                        BETWEEN 0 AND 1000000),
                turnaround_grade TEXT NOT NULL
                    CHECK (turnaround_grade IN
                    ('A','B','C','D')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (outgoing_soc_bp > incoming_soc_bp),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX bswap_swaps_idx"
            " ON bswap_swaps(station_id, status, swapped_on)",
            "CREATE UNIQUE INDEX bswap_swaps_live_idx"
            " ON bswap_swaps(station_id, swap_ref)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE bswap_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                station_id INTEGER NOT NULL
                    REFERENCES bswap_stations(id),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                checked_on TEXT NOT NULL,
                connector_wear_bp INTEGER NOT NULL
                    CHECK (connector_wear_bp BETWEEN 0 AND 10000),
                thermal_coverage_bp INTEGER NOT NULL
                    CHECK (thermal_coverage_bp
                        BETWEEN 0 AND 10000),
                coolant_leak_bp INTEGER NOT NULL
                    CHECK (coolant_leak_bp BETWEEN 0 AND 10000),
                insulation_mohm INTEGER NOT NULL
                    CHECK (insulation_mohm BETWEEN 0 AND 100000),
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
            "CREATE INDEX bswap_checks_idx"
            " ON bswap_checks(station_id, status, checked_on)",
            "CREATE UNIQUE INDEX bswap_checks_live_idx"
            " ON bswap_checks(station_id, checked_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
