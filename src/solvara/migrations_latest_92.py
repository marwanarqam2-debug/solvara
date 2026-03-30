"""Schema migration (version 92): battery gigafactory formation.

Version 91 is reserved by the parallel round; gaps are tolerated
until the rounds merge in order. This register is the operations
ledger for the formation and ageing hall of a battery gigafactory:
the first charge/discharge cycles that form the SEI on freshly
assembled cells, the ageing racks they then rest in while voltage
decay exposes weak cells, the grading of each formed batch, and
the safety checks that keep the hall safe to run.

A formation channel fixes one cycler channel bank on one line at
one site: its chemistry, slot count, nominal cell capacity, the
current/voltage envelope formation may never exceed and the
temperature window the hall holds it in. An ageing rack fixes one
temperature-controlled rack (high-temperature, ambient or
low-temperature, with the setpoint agreeing with the kind), how
many cells it holds and the minimum ageing hours a batch must
rest before it may be graded. A grade record is one cell batch
formed on one channel and aged on one rack of the same site:
cells, aged hours, mean capacity, capacity spread, self-discharge
and internal resistance, with the A/B/C/reject grade derived from
those figures, never typed. A safety check is one measured
thermal-runaway, vent-gas, insulation, clamp-force,
fire-suppression or e-stop reading on a channel (optionally tied
to a rack), with pass/fail derived from the measured value
against its limit in the direction that kind is judged.

Distinct from PV manufacturing (``pvm_*``: module lines, batches,
quality, shipments and claims for photovoltaic modules) and from
second-life batteries (``secondlife_*``: grading and repurposing
packs that have already lived a first life in a vehicle or a
stationary store): these are new cells on the factory floor,
between assembly and pack build, and the grade is the factory's
own first verdict on them. Approval, retirement and verification
are second-person.
"""

from __future__ import annotations

LATEST_92_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        92,
        (
            """
            CREATE TABLE giga_channels (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                line_ref TEXT NOT NULL,
                channel_ref TEXT NOT NULL,
                chemistry TEXT NOT NULL CHECK (chemistry IN
                    ('lfp','nmc','nca','lto')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT NOT NULL,
                slot_count INTEGER NOT NULL
                    CHECK (slot_count BETWEEN 1 AND 100000),
                nominal_capacity_milli_ah INTEGER NOT NULL
                    CHECK (nominal_capacity_milli_ah
                        BETWEEN 100 AND 1000000),
                max_current_milli_a INTEGER NOT NULL
                    CHECK (max_current_milli_a
                        BETWEEN 10 AND 2000000),
                max_voltage_milli_v INTEGER NOT NULL
                    CHECK (max_voltage_milli_v
                        BETWEEN 1000 AND 10000),
                min_temp_milli_c INTEGER NOT NULL
                    CHECK (min_temp_milli_c
                        BETWEEN -20000 AND 40000),
                max_temp_milli_c INTEGER NOT NULL
                    CHECK (max_temp_milli_c BETWEEN 0 AND 80000),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (min_temp_milli_c < max_temp_milli_c),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired')
                    = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX giga_channels_idx"
            " ON giga_channels(site_id, chemistry, status)",
            "CREATE UNIQUE INDEX giga_channels_live_idx"
            " ON giga_channels(site_id, line_ref, channel_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE giga_racks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                rack_ref TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('high_temp','ambient','low_temp')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT NOT NULL,
                capacity_cells INTEGER NOT NULL
                    CHECK (capacity_cells BETWEEN 1 AND 1000000),
                setpoint_temp_milli_c INTEGER NOT NULL
                    CHECK (setpoint_temp_milli_c
                        BETWEEN -10000 AND 70000),
                tolerance_milli_c INTEGER NOT NULL
                    CHECK (tolerance_milli_c BETWEEN 100 AND 10000),
                min_ageing_hours INTEGER NOT NULL
                    CHECK (min_ageing_hours BETWEEN 1 AND 720),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((kind = 'low_temp'
                        AND setpoint_temp_milli_c < 15000)
                    OR (kind = 'ambient'
                        AND setpoint_temp_milli_c
                            BETWEEN 15000 AND 35000)
                    OR (kind = 'high_temp'
                        AND setpoint_temp_milli_c > 35000)),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired')
                    = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX giga_racks_idx"
            " ON giga_racks(site_id, kind, status)",
            "CREATE UNIQUE INDEX giga_racks_live_idx"
            " ON giga_racks(site_id, rack_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE giga_grades (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                channel_id INTEGER NOT NULL
                    REFERENCES giga_channels(id),
                rack_id INTEGER NOT NULL REFERENCES giga_racks(id),
                batch_ref TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                formed_on TEXT NOT NULL,
                graded_on TEXT NOT NULL,
                cells_count INTEGER NOT NULL
                    CHECK (cells_count BETWEEN 1 AND 1000000),
                aged_hours INTEGER NOT NULL
                    CHECK (aged_hours BETWEEN 0 AND 2160),
                mean_capacity_milli_ah INTEGER NOT NULL
                    CHECK (mean_capacity_milli_ah
                        BETWEEN 50 AND 1200000),
                capacity_spread_bp INTEGER NOT NULL
                    CHECK (capacity_spread_bp BETWEEN 0 AND 10000),
                self_discharge_bp INTEGER NOT NULL
                    CHECK (self_discharge_bp BETWEEN 0 AND 10000),
                ir_micro_ohm INTEGER NOT NULL
                    CHECK (ir_micro_ohm BETWEEN 1 AND 1000000),
                grade TEXT NOT NULL CHECK (grade IN
                    ('A','B','C','reject')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (graded_on >= formed_on),
                CHECK ((verified_by IS NULL)
                    = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX giga_grades_idx"
            " ON giga_grades(channel_id, status, graded_on)",
            "CREATE INDEX giga_grades_rack_idx"
            " ON giga_grades(rack_id, status, graded_on)",
            "CREATE UNIQUE INDEX giga_grades_live_idx"
            " ON giga_grades(channel_id, batch_ref)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE giga_safety_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                channel_id INTEGER NOT NULL
                    REFERENCES giga_channels(id),
                rack_id INTEGER REFERENCES giga_racks(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('thermal_runaway','vent_gas','insulation',
                     'clamp_force','fire_suppression','e_stop')),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                checked_on TEXT NOT NULL,
                measured_milli INTEGER NOT NULL
                    CHECK (measured_milli
                        BETWEEN -1000000 AND 100000000),
                limit_milli INTEGER NOT NULL
                    CHECK (limit_milli BETWEEN 1 AND 100000000),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL)
                    = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX giga_safety_idx"
            " ON giga_safety_checks(channel_id, status, checked_on)",
            "CREATE INDEX giga_safety_rack_idx"
            " ON giga_safety_checks(rack_id, status, checked_on)",
            "CREATE UNIQUE INDEX giga_safety_live_idx"
            " ON giga_safety_checks(channel_id, kind, checked_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
