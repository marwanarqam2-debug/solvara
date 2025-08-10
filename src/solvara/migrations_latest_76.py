"""Schema migration (version 76): pumped-hydro cavern operations.

Version 75 is reserved by the parallel round 91; gaps are tolerated
until the rounds merge in order. The register follows the water
itself, distinct from the generic long-duration storage ledger
(schema v37), which tracks watt-hours in and out of a unit but
knows nothing of head, flow, cavern volume or seepage, and from
the hydrogen salt-cavern register, which stores gas under pressure
rather than water under head. A cavern fixes geology, gross head,
usable and dead volume, the operating level band, maximum flow,
depth and a seepage limit, with an initial inventory confirmed
movements then move. Pump-turbine units declare rated and pump
power, maximum flow and both efficiencies against that head.
Movements record one pump, generate, makeup or drain run with its
volume, duration and energy, so implied efficiency and inventory
conservation are derived, never typed. Inspections record liner,
rock-mass, penstock, gate, surge-shaft and seepage findings with
the next due date a verified result must honour.
"""

from __future__ import annotations

LATEST_76_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        76,
        (
            """
            CREATE TABLE phc_caverns (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                geology TEXT NOT NULL CHECK (geology IN
                    ('granite','basalt','salt','limestone',
                     'sandstone','shale')),
                head_milli_m INTEGER NOT NULL CHECK (head_milli_m > 0),
                usable_volume_m3 INTEGER NOT NULL
                    CHECK (usable_volume_m3 > 0),
                dead_volume_m3 INTEGER NOT NULL
                    CHECK (dead_volume_m3 >= 0),
                initial_volume_m3 INTEGER NOT NULL
                    CHECK (initial_volume_m3 >= 0),
                min_level_bp INTEGER NOT NULL
                    CHECK (min_level_bp BETWEEN 0 AND 10000),
                max_level_bp INTEGER NOT NULL
                    CHECK (max_level_bp BETWEEN 0 AND 10000),
                max_flow_milli_m3s INTEGER NOT NULL
                    CHECK (max_flow_milli_m3s > 0),
                depth_milli_m INTEGER NOT NULL CHECK (depth_milli_m > 0),
                seepage_limit_milli_m3_day INTEGER NOT NULL
                    CHECK (seepage_limit_milli_m3_day > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (min_level_bp < max_level_bp),
                CHECK (initial_volume_m3 <= usable_volume_m3),
                CHECK (status <> 'active' OR commissioned_on IS NOT NULL)
            )
            """,
            "CREATE INDEX phc_caverns_idx ON phc_caverns(site_id, status, geology)",
            """
            CREATE TABLE phc_units (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                cavern_id INTEGER NOT NULL REFERENCES phc_caverns(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('reversible_francis','ternary_set',
                     'separate_pump_turbine')),
                rated_power_w INTEGER NOT NULL CHECK (rated_power_w > 0),
                pump_power_w INTEGER NOT NULL CHECK (pump_power_w > 0),
                max_flow_milli_m3s INTEGER NOT NULL
                    CHECK (max_flow_milli_m3s > 0),
                pump_efficiency_bp INTEGER NOT NULL
                    CHECK (pump_efficiency_bp BETWEEN 1 AND 10000),
                turbine_efficiency_bp INTEGER NOT NULL
                    CHECK (turbine_efficiency_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','maintenance','suspended',
                     'retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status <> 'active' OR commissioned_on IS NOT NULL)
            )
            """,
            "CREATE INDEX phc_units_idx ON phc_units(cavern_id, status, kind)",
            """
            CREATE TABLE phc_movements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES phc_units(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('pump','generate','makeup','drain')),
                occurred_on TEXT NOT NULL,
                duration_milli_hours INTEGER NOT NULL
                    CHECK (duration_milli_hours > 0),
                volume_m3 INTEGER NOT NULL CHECK (volume_m3 > 0),
                energy_wh INTEGER NOT NULL CHECK (energy_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','confirmed','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((kind IN ('pump','generate')) = (energy_wh > 0)),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'confirmed') = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= occurred_on)
            )
            """,
            "CREATE INDEX phc_movements_idx"
            " ON phc_movements(unit_id, status, occurred_on)",
            "CREATE INDEX phc_movements_kind_idx"
            " ON phc_movements(kind, status, occurred_on)",
            """
            CREATE TABLE phc_inspections (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                cavern_id INTEGER NOT NULL REFERENCES phc_caverns(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('liner','rock_mass','penstock','gate_valve',
                     'surge_shaft','seepage')),
                method TEXT NOT NULL CHECK (method IN
                    ('visual','sonar','pressure_test','rov','diver',
                     'geophysics')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','conditional','fail')),
                inspected_on TEXT NOT NULL,
                next_due_on TEXT NOT NULL,
                seepage_milli_m3_day INTEGER NOT NULL
                    CHECK (seepage_milli_m3_day >= 0),
                pressure_kpa INTEGER NOT NULL CHECK (pressure_kpa >= 0),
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
            "CREATE INDEX phc_inspections_idx"
            " ON phc_inspections(cavern_id, status, kind, inspected_on)",
            "CREATE UNIQUE INDEX phc_inspections_live_idx"
            " ON phc_inspections(cavern_id, kind, inspected_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
