"""Schema migration (version 87): wave-energy converter arrays.

A wave-energy converter (WEC) array is a set of devices moored
offshore, each turning wave motion into electricity through a
power take-off (PTO): point absorbers heaving on a buoy,
oscillating water columns driving an air turbine, overtopping
devices, attenuators flexing along the wave direction and
oscillating surge flaps hinged on the seabed. The register fixes
each device's envelope first -- site, array position, rated
power, capture width, water depth and the significant wave
height (Hs) it may operate in versus the Hs at which it must
enter survival mode -- then the station-keeping and conversion
hardware judged against that envelope: mooring lines with their
anchors, design loads and inspection dates; PTO systems with
their hydraulic fluid, accumulator volume and rated/relief
pressures; PTO performance tests measuring absorbed against
electrical power in a stated sea state; and survival-mode
events recording every entry into the storm configuration and
the second-person exit from it. Distinct from tidal stream
(tidal.py: rotor turbines in a tidal current, slack-water
windows, no moorings or survival sea state), from tidal lagoons
(tlag_*: impoundment walls and sluices) and from offshore
substations (oss_*: export cables and switchgear, not
generation devices). Approval, mooring installation, PTO
activation, test verification and survival exit are
second-person.
"""

from __future__ import annotations

LATEST_87_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        87,
        (
            """
            CREATE TABLE wec_devices (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                device_type TEXT NOT NULL CHECK (device_type IN
                    ('point_absorber','oscillating_water_column',
                     'overtopping','attenuator','oscillating_surge')),
                array_ref TEXT NOT NULL,
                position_ref TEXT NOT NULL,
                rated_kw INTEGER NOT NULL
                    CHECK (rated_kw BETWEEN 10 AND 5000),
                capture_width_tenths_m INTEGER NOT NULL
                    CHECK (capture_width_tenths_m BETWEEN 10 AND 2000),
                water_depth_m INTEGER NOT NULL
                    CHECK (water_depth_m BETWEEN 5 AND 300),
                operating_hs_tenths INTEGER NOT NULL
                    CHECK (operating_hs_tenths BETWEEN 5 AND 80),
                survival_hs_tenths INTEGER NOT NULL
                    CHECK (survival_hs_tenths BETWEEN 10 AND 250),
                commissioned_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (survival_hs_tenths > operating_hs_tenths),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','maintenance')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired')
                    = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX wec_devices_idx" " ON wec_devices(site_id, device_type, status)",
            "CREATE UNIQUE INDEX wec_devices_position_idx"
            " ON wec_devices(site_id, position_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE wec_moorings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                device_id INTEGER NOT NULL REFERENCES wec_devices(id),
                line_ref TEXT NOT NULL,
                line_type TEXT NOT NULL CHECK (line_type IN
                    ('chain','wire','synthetic','hybrid')),
                anchor_type TEXT NOT NULL CHECK (anchor_type IN
                    ('drag','embedment','suction','gravity','pile')),
                design_load_kn INTEGER NOT NULL
                    CHECK (design_load_kn BETWEEN 100 AND 20000),
                pretension_kn INTEGER NOT NULL
                    CHECK (pretension_kn BETWEEN 1 AND 19999),
                planned_on TEXT NOT NULL,
                installed_on TEXT,
                inspection_due_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','installed','failed','retired')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (pretension_kn < design_load_kn),
                CHECK (inspection_due_on > planned_on),
                CHECK ((confirmed_by IS NULL)
                    = (confirmed_on IS NULL)),
                CHECK (status NOT IN ('installed','failed')
                    OR confirmed_by IS NOT NULL),
                CHECK ((installed_on IS NULL)
                    = (status IN ('planned','retired')
                       AND confirmed_by IS NULL))
            )
            """,
            "CREATE INDEX wec_moorings_idx"
            " ON wec_moorings(device_id, status, inspection_due_on)",
            "CREATE UNIQUE INDEX wec_moorings_line_idx"
            " ON wec_moorings(device_id, line_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE wec_pto_systems (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                device_id INTEGER NOT NULL REFERENCES wec_devices(id),
                pto_type TEXT NOT NULL CHECK (pto_type IN
                    ('hydraulic','pneumatic','direct_drive',
                     'mechanical')),
                fluid_ref TEXT NOT NULL DEFAULT '',
                accumulator_litres INTEGER NOT NULL DEFAULT 0
                    CHECK (accumulator_litres BETWEEN 0 AND 10000),
                rated_pressure_bar INTEGER NOT NULL
                    CHECK (rated_pressure_bar BETWEEN 10 AND 400),
                relief_pressure_bar INTEGER NOT NULL
                    CHECK (relief_pressure_bar BETWEEN 11 AND 600),
                commissioned_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','isolated','retired')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (relief_pressure_bar > rated_pressure_bar),
                CHECK (pto_type <> 'hydraulic'
                    OR (accumulator_litres > 0 AND fluid_ref <> '')),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','isolated')
                    OR approved_by IS NOT NULL)
            )
            """,
            "CREATE INDEX wec_pto_systems_idx" " ON wec_pto_systems(device_id, status)",
            "CREATE UNIQUE INDEX wec_pto_systems_active_idx"
            " ON wec_pto_systems(device_id) WHERE status = 'active'",
            """
            CREATE TABLE wec_pto_tests (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pto_id INTEGER NOT NULL REFERENCES wec_pto_systems(id),
                tested_on TEXT NOT NULL,
                hs_tenths INTEGER NOT NULL
                    CHECK (hs_tenths BETWEEN 1 AND 250),
                period_tenths INTEGER NOT NULL
                    CHECK (period_tenths BETWEEN 30 AND 200),
                absorbed_kw INTEGER NOT NULL
                    CHECK (absorbed_kw > 0),
                electrical_kw INTEGER NOT NULL
                    CHECK (electrical_kw >= 0),
                peak_pressure_bar INTEGER NOT NULL
                    CHECK (peak_pressure_bar > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (electrical_kw <= absorbed_kw),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX wec_pto_tests_idx" " ON wec_pto_tests(pto_id, status, tested_on)",
            "CREATE UNIQUE INDEX wec_pto_tests_live_idx"
            " ON wec_pto_tests(pto_id, tested_on, hs_tenths)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE wec_survival_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                device_id INTEGER NOT NULL REFERENCES wec_devices(id),
                trigger_kind TEXT NOT NULL CHECK (trigger_kind IN
                    ('forecast','observed','drill')),
                started_on TEXT NOT NULL,
                peak_hs_tenths INTEGER NOT NULL
                    CHECK (peak_hs_tenths BETWEEN 1 AND 300),
                peak_wind_kmh INTEGER NOT NULL DEFAULT 0
                    CHECK (peak_wind_kmh BETWEEN 0 AND 300),
                status TEXT NOT NULL CHECK (status IN
                    ('entered','exited','void')),
                ended_on TEXT,
                exited_by TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((ended_on IS NULL) = (exited_by IS NULL)),
                CHECK ((status = 'exited') = (ended_on IS NOT NULL)),
                CHECK (ended_on IS NULL OR ended_on >= started_on)
            )
            """,
            "CREATE INDEX wec_survival_events_idx"
            " ON wec_survival_events(device_id, status, started_on)",
            "CREATE UNIQUE INDEX wec_survival_events_open_idx"
            " ON wec_survival_events(device_id)"
            " WHERE status = 'entered'",
        ),
    ),
)
