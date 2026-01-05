"""Schema migration (version 83): offshore substation export cables.

This register follows the power ashore: the offshore substation
that steps array voltage up to export voltage, the subsea cable
circuits that carry it to the landing point, the factory, field
and repair-splice joints along each route, the burial and
protection surveys that prove the cable stayed buried, the
thermal rating checks that prove it can carry its load without
cooking its insulation, and the faults that take capacity away.
Distinct from the tidal subsea-inspection register (device
cables, not export circuits) and the floating-wind mooring
register (station-keeping, not power export). A substation fixes
platform kind, array and export voltage, rating, water depth,
distance to shore and planned circuit count every circuit,
joint, survey, check and fault is judged against; route length,
chainage, burial and thermal figures are stated per row so cover
and headroom are derived, never typed, and verification,
commissioning, testing and repair are second-person.
"""

from __future__ import annotations

LATEST_83_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        83,
        (
            """
            CREATE TABLE oss_substations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','operating','suspended',
                     'retired')),
                platform_kind TEXT NOT NULL CHECK (platform_kind IN
                    ('jacket','monopile','gravity','floating')),
                array_voltage_milli_kv INTEGER NOT NULL
                    CHECK (array_voltage_milli_kv > 0),
                export_voltage_milli_kv INTEGER NOT NULL
                    CHECK (export_voltage_milli_kv > 0),
                rated_milli_mva INTEGER NOT NULL
                    CHECK (rated_milli_mva > 0),
                water_depth_milli_m INTEGER NOT NULL
                    CHECK (water_depth_milli_m BETWEEN 5000 AND 2000000),
                distance_milli_km INTEGER NOT NULL
                    CHECK (distance_milli_km BETWEEN 1 AND 500000),
                planned_circuits INTEGER NOT NULL
                    CHECK (planned_circuits BETWEEN 1 AND 6),
                grid_ref TEXT NOT NULL DEFAULT '',
                starts_on TEXT NOT NULL,
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (export_voltage_milli_kv
                    > array_voltage_milli_kv),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN
                    ('approved','operating','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired') = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX oss_substations_idx" " ON oss_substations(site_id, status)",
            """
            CREATE TABLE oss_circuits (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                substation_id INTEGER NOT NULL
                    REFERENCES oss_substations(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('export','interconnector')),
                route_milli_km INTEGER NOT NULL
                    CHECK (route_milli_km > 0),
                voltage_milli_kv INTEGER NOT NULL
                    CHECK (voltage_milli_kv > 0),
                conductor_milli_mm2 INTEGER NOT NULL
                    CHECK (conductor_milli_mm2 > 0),
                continuous_milli_a INTEGER NOT NULL
                    CHECK (continuous_milli_a > 0),
                rated_milli_mva INTEGER NOT NULL
                    CHECK (rated_milli_mva > 0),
                burial_target_milli_m INTEGER NOT NULL
                    CHECK (burial_target_milli_m BETWEEN 500 AND 5000),
                landing_ref TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK (status IN
                    ('planned','installed','energised','maintenance',
                     'retired','void')),
                commissioned_by TEXT,
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((commissioned_by IS NULL)
                    = (commissioned_on IS NULL)),
                CHECK (status NOT IN ('energised','maintenance')
                    OR commissioned_by IS NOT NULL)
            )
            """,
            "CREATE INDEX oss_circuits_idx" " ON oss_circuits(substation_id, status, kind)",
            "CREATE UNIQUE INDEX oss_circuits_landing_idx"
            " ON oss_circuits(substation_id, landing_ref)"
            " WHERE status NOT IN ('void','retired')"
            " AND landing_ref <> ''",
            """
            CREATE TABLE oss_joints (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                circuit_id INTEGER NOT NULL REFERENCES oss_circuits(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('factory','field','repair_splice','transition')),
                chainage_milli_km INTEGER NOT NULL
                    CHECK (chainage_milli_km >= 0),
                water_depth_milli_m INTEGER NOT NULL
                    CHECK (water_depth_milli_m >= 0),
                installed_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','installed','tested','failed',
                     'retired','void')),
                tested_by TEXT,
                tested_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((tested_by IS NULL) = (tested_on IS NULL)),
                CHECK (status <> 'tested' OR tested_by IS NOT NULL)
            )
            """,
            "CREATE INDEX oss_joints_idx" " ON oss_joints(circuit_id, status, kind)",
            "CREATE UNIQUE INDEX oss_joints_chainage_idx"
            " ON oss_joints(circuit_id, chainage_milli_km)"
            " WHERE status NOT IN ('void','retired')",
            """
            CREATE TABLE oss_surveys (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                circuit_id INTEGER NOT NULL REFERENCES oss_circuits(id),
                recorded_on TEXT NOT NULL,
                surveyed_milli_km INTEGER NOT NULL
                    CHECK (surveyed_milli_km > 0),
                min_burial_milli_m INTEGER NOT NULL
                    CHECK (min_burial_milli_m >= 0),
                mean_burial_milli_m INTEGER NOT NULL
                    CHECK (mean_burial_milli_m >= 0),
                exposed_milli_m INTEGER NOT NULL
                    CHECK (exposed_milli_m >= 0),
                free_spans INTEGER NOT NULL CHECK (free_spans >= 0),
                max_span_milli_m INTEGER NOT NULL
                    CHECK (max_span_milli_m >= 0),
                protection_kind TEXT NOT NULL CHECK (protection_kind IN
                    ('none','rock_dump','mattress','trenching')),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (mean_burial_milli_m >= min_burial_milli_m),
                CHECK ((free_spans = 0) = (max_span_milli_m = 0)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX oss_surveys_idx" " ON oss_surveys(circuit_id, status, recorded_on)",
            "CREATE UNIQUE INDEX oss_surveys_live_idx"
            " ON oss_surveys(circuit_id, recorded_on)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE oss_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                circuit_id INTEGER NOT NULL REFERENCES oss_circuits(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('continuous','emergency','cyclic')),
                limit_temp_tenths_c INTEGER NOT NULL
                    CHECK (limit_temp_tenths_c BETWEEN -500 AND 2500),
                measured_temp_tenths_c INTEGER NOT NULL
                    CHECK (measured_temp_tenths_c BETWEEN -500 AND 2500),
                load_milli_a INTEGER NOT NULL CHECK (load_milli_a >= 0),
                assessed_milli_a INTEGER NOT NULL
                    CHECK (assessed_milli_a > 0),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','conditional','fail')),
                checked_on TEXT NOT NULL,
                next_due_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (next_due_on > checked_on),
                CHECK (result <> 'pass' OR (measured_temp_tenths_c
                    <= limit_temp_tenths_c
                    AND load_milli_a <= assessed_milli_a)),
                CHECK (result <> 'fail' OR (measured_temp_tenths_c
                    > limit_temp_tenths_c
                    OR load_milli_a > assessed_milli_a)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX oss_checks_idx" " ON oss_checks(circuit_id, status, kind, checked_on)",
            "CREATE UNIQUE INDEX oss_checks_live_idx"
            " ON oss_checks(circuit_id, kind, checked_on)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE oss_faults (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                circuit_id INTEGER NOT NULL REFERENCES oss_circuits(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('insulation','phase','earth','sheath','armour',
                     'joint_failure','third_party')),
                occurred_on TEXT NOT NULL,
                chainage_milli_km INTEGER NOT NULL
                    CHECK (chainage_milli_km >= 0),
                lost_milli_mva INTEGER NOT NULL
                    CHECK (lost_milli_mva >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('open','investigating','repaired','closed',
                     'void')),
                repaired_by TEXT,
                repaired_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((repaired_by IS NULL) = (repaired_on IS NULL)),
                CHECK (status NOT IN ('repaired','closed')
                    OR repaired_by IS NOT NULL)
            )
            """,
            "CREATE INDEX oss_faults_idx" " ON oss_faults(circuit_id, status, occurred_on)",
        ),
    ),
)
