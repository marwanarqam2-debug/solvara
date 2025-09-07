"""Schema migration (version 77): solar canopy parking operations.

A canopy is a generating roof over a car park, distinct from the
ground-mounted solar array register (an asset with a rated power
but no bays beneath it), from the EV charging network (chargers
and roaming sessions with no structure overhead) and from
agrivoltaics (panels over crops, not vehicles). The canopy fixes
structure, bay capacity, covered area, generating capacity,
vehicle clearance, tilt and azimuth, snow and wind design loads
and where its rainwater goes. Bays are the numbered spaces under
it, each with dimensions and, for EV bays only, a charger rating.
Parking sessions record one stay in one bay with its duration,
charged energy, the solar share of that energy and the fee, so
occupancy and solar self-supply are derived, never typed.
Inspections record structure, drainage, lighting, corrosion,
electrical and snow findings with the deflection and ponding
measured on the day.
"""

from __future__ import annotations

LATEST_77_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        77,
        (
            """
            CREATE TABLE scp_canopies (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                structure TEXT NOT NULL CHECK (structure IN
                    ('single_post','double_post','long_span','pergola')),
                bay_capacity INTEGER NOT NULL CHECK (bay_capacity > 0),
                canopy_area_m2 INTEGER NOT NULL CHECK (canopy_area_m2 > 0),
                capacity_w INTEGER NOT NULL CHECK (capacity_w > 0),
                clearance_milli_m INTEGER NOT NULL
                    CHECK (clearance_milli_m > 0),
                tilt_milli_deg INTEGER NOT NULL
                    CHECK (tilt_milli_deg BETWEEN 0 AND 90000),
                azimuth_milli_deg INTEGER NOT NULL
                    CHECK (azimuth_milli_deg BETWEEN 0 AND 359999),
                snow_load_pa INTEGER NOT NULL CHECK (snow_load_pa > 0),
                wind_load_pa INTEGER NOT NULL CHECK (wind_load_pa > 0),
                drainage TEXT NOT NULL CHECK (drainage IN
                    ('gutter','soakaway','rain_garden','direct')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status <> 'active' OR commissioned_on IS NOT NULL)
            )
            """,
            "CREATE INDEX scp_canopies_idx" " ON scp_canopies(site_id, status, structure)",
            """
            CREATE TABLE scp_bays (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                canopy_id INTEGER NOT NULL REFERENCES scp_canopies(id),
                bay_number INTEGER NOT NULL CHECK (bay_number > 0),
                kind TEXT NOT NULL CHECK (kind IN
                    ('standard','accessible','ev','family','loading')),
                width_milli_m INTEGER NOT NULL CHECK (width_milli_m > 0),
                length_milli_m INTEGER NOT NULL CHECK (length_milli_m > 0),
                charger_power_w INTEGER NOT NULL
                    CHECK (charger_power_w >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('available','maintenance','closed','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((kind = 'ev') = (charger_power_w > 0))
            )
            """,
            "CREATE INDEX scp_bays_idx ON scp_bays(canopy_id, status, kind)",
            "CREATE UNIQUE INDEX scp_bays_number_idx"
            " ON scp_bays(canopy_id, bay_number) WHERE status <> 'retired'",
            """
            CREATE TABLE scp_sessions (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                bay_id INTEGER NOT NULL REFERENCES scp_bays(id),
                vehicle_kind TEXT NOT NULL CHECK (vehicle_kind IN
                    ('car','van','truck','motorcycle','bicycle')),
                occurred_on TEXT NOT NULL,
                duration_milli_hours INTEGER NOT NULL
                    CHECK (duration_milli_hours > 0),
                energy_wh INTEGER NOT NULL CHECK (energy_wh >= 0),
                solar_wh INTEGER NOT NULL CHECK (solar_wh >= 0),
                fee_cents INTEGER NOT NULL CHECK (fee_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','confirmed','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (solar_wh <= energy_wh),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'confirmed') = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= occurred_on)
            )
            """,
            "CREATE INDEX scp_sessions_idx" " ON scp_sessions(bay_id, status, occurred_on)",
            "CREATE INDEX scp_sessions_day_idx"
            " ON scp_sessions(occurred_on, status, vehicle_kind)",
            """
            CREATE TABLE scp_inspections (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                canopy_id INTEGER NOT NULL REFERENCES scp_canopies(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('structure','drainage','lighting','corrosion',
                     'electrical','snow_load')),
                method TEXT NOT NULL CHECK (method IN
                    ('visual','torque_test','thermal','load_test',
                     'ultrasonic','drone')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','conditional','fail')),
                inspected_on TEXT NOT NULL,
                next_due_on TEXT NOT NULL,
                deflection_milli_mm INTEGER NOT NULL
                    CHECK (deflection_milli_mm >= 0),
                ponding_milli_m INTEGER NOT NULL
                    CHECK (ponding_milli_m >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (next_due_on > inspected_on),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= inspected_on)
            )
            """,
            "CREATE INDEX scp_inspections_idx"
            " ON scp_inspections(canopy_id, status, kind, inspected_on)",
            "CREATE UNIQUE INDEX scp_inspections_live_idx"
            " ON scp_inspections(canopy_id, kind, inspected_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
