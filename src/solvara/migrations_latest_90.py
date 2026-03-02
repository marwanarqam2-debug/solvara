"""Schema migration (version 90): enhanced geothermal stimulation.

Version 89 is reserved by the parallel round; gaps are tolerated
until the rounds merge in order. This register is the operations
ledger for enhanced geothermal systems (EGS): creating and proving
a fracture reservoir in hot dry rock where no natural hydrothermal
resource flows. A well fixes one injector, producer or monitor
borehole at one site with its drilled depth, reservoir interval,
target temperature and the pressure/rate envelope stimulation may
never exceed. Stimulation stages are the planned pumping programme
per well (fluid, proppant, design pressure and rate inside that
envelope), pumped one at a time and closed second-person.
Microseismic monitor arrays (borehole geophones, surface arrays,
shallow boreholes) fix the detection threshold every located event
is judged against; seismic events record magnitude, depth,
distance and location uncertainty with a derived traffic light.
Flow tests (injectivity, productivity, step-rate, falloff) prove
what the stimulated reservoir actually delivers, with the
injectivity/productivity index derived, never typed.

Distinct from geothermal plants (``geo_*``: hydrothermal plant,
well, reservoir-reading, brine-sample and reinjection operations
of a producing field), from geoheat (``geoheat_*``: shallow
ground-source heat-pump boreholes, exchangers and heat loads) and
from desalination brine (``des_brine``): this is the reservoir
creation programme itself -- stimulation stages, induced-seismicity
monitoring under a traffic-light protocol, and the flow tests that
prove connectivity. Approval, stage closure, event and flow-test
verification and retirement are second-person.
"""

from __future__ import annotations

LATEST_90_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        90,
        (
            """
            CREATE TABLE egs_wells (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                role TEXT NOT NULL CHECK (role IN
                    ('injector','producer','monitor')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                pad_ref TEXT NOT NULL,
                wellbore_ref TEXT NOT NULL,
                drilled_on TEXT NOT NULL,
                depth_milli_m INTEGER NOT NULL
                    CHECK (depth_milli_m BETWEEN 500000 AND 8000000),
                reservoir_top_milli_m INTEGER NOT NULL
                    CHECK (reservoir_top_milli_m BETWEEN 100000 AND 7900000),
                reservoir_bottom_milli_m INTEGER NOT NULL
                    CHECK (reservoir_bottom_milli_m
                        BETWEEN 100000 AND 8000000),
                target_temp_milli_c INTEGER NOT NULL
                    CHECK (target_temp_milli_c BETWEEN 80000 AND 400000),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar
                        BETWEEN 10000 AND 700000),
                max_rate_milli_l_s INTEGER NOT NULL
                    CHECK (max_rate_milli_l_s BETWEEN 0 AND 500000),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (reservoir_top_milli_m
                    < reservoir_bottom_milli_m),
                CHECK (reservoir_bottom_milli_m <= depth_milli_m),
                CHECK ((role = 'monitor')
                    = (max_rate_milli_l_s = 0)),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired')
                    = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX egs_wells_idx" " ON egs_wells(site_id, role, status)",
            "CREATE UNIQUE INDEX egs_wells_live_idx"
            " ON egs_wells(site_id, wellbore_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE egs_stages (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES egs_wells(id),
                stage_no INTEGER NOT NULL
                    CHECK (stage_no BETWEEN 1 AND 200),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','pumping','completed','aborted','void')),
                scheduled_on TEXT NOT NULL,
                planned_fluid_milli_m3 INTEGER NOT NULL
                    CHECK (planned_fluid_milli_m3
                        BETWEEN 1000 AND 100000000),
                planned_proppant_kg INTEGER NOT NULL
                    CHECK (planned_proppant_kg BETWEEN 0 AND 10000000),
                design_pressure_milli_bar INTEGER NOT NULL
                    CHECK (design_pressure_milli_bar
                        BETWEEN 1000 AND 700000),
                design_rate_milli_l_s INTEGER NOT NULL
                    CHECK (design_rate_milli_l_s
                        BETWEEN 100 AND 500000),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status IN ('completed','aborted'))
                    = (closed_by IS NOT NULL))
            )
            """,
            "CREATE INDEX egs_stages_idx" " ON egs_stages(well_id, status, stage_no)",
            "CREATE UNIQUE INDEX egs_stages_live_idx"
            " ON egs_stages(well_id, stage_no) WHERE status <> 'void'",
            "CREATE UNIQUE INDEX egs_stages_pumping_idx"
            " ON egs_stages(well_id) WHERE status = 'pumping'",
            """
            CREATE TABLE egs_monitors (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                array_ref TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('borehole_geophone','surface_array',
                     'shallow_borehole')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                installed_on TEXT NOT NULL,
                sensor_count INTEGER NOT NULL
                    CHECK (sensor_count BETWEEN 1 AND 500),
                depth_milli_m INTEGER NOT NULL
                    CHECK (depth_milli_m BETWEEN 0 AND 8000000),
                sample_rate_hz INTEGER NOT NULL
                    CHECK (sample_rate_hz BETWEEN 10 AND 10000),
                detection_threshold_milli_mag INTEGER NOT NULL
                    CHECK (detection_threshold_milli_mag
                        BETWEEN -3000 AND 2000),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((kind = 'surface_array')
                    = (depth_milli_m = 0)),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired')
                    = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX egs_monitors_idx" " ON egs_monitors(site_id, kind, status)",
            "CREATE UNIQUE INDEX egs_monitors_live_idx"
            " ON egs_monitors(site_id, array_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE egs_seismic_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                monitor_id INTEGER NOT NULL
                    REFERENCES egs_monitors(id),
                well_id INTEGER NOT NULL REFERENCES egs_wells(id),
                stage_id INTEGER REFERENCES egs_stages(id),
                detected_at TEXT NOT NULL,
                magnitude_milli INTEGER NOT NULL
                    CHECK (magnitude_milli BETWEEN -3000 AND 7000),
                depth_milli_m INTEGER NOT NULL
                    CHECK (depth_milli_m BETWEEN 0 AND 12000000),
                distance_milli_m INTEGER NOT NULL
                    CHECK (distance_milli_m BETWEEN 0 AND 50000000),
                uncertainty_milli_m INTEGER NOT NULL
                    CHECK (uncertainty_milli_m
                        BETWEEN 0 AND 10000000),
                quality TEXT NOT NULL CHECK (quality IN
                    ('good','fair','poor')),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (quality <> 'good'
                    OR uncertainty_milli_m <= 500000),
                CHECK (quality <> 'fair'
                    OR uncertainty_milli_m <= 2000000),
                CHECK ((verified_by IS NULL)
                    = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX egs_seismic_idx" " ON egs_seismic_events(well_id, status, detected_at)",
            "CREATE INDEX egs_seismic_monitor_idx"
            " ON egs_seismic_events(monitor_id, status, detected_at)",
            "CREATE UNIQUE INDEX egs_seismic_live_idx"
            " ON egs_seismic_events(monitor_id, detected_at,"
            " magnitude_milli) WHERE status <> 'void'",
            """
            CREATE TABLE egs_flow_tests (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES egs_wells(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('injectivity','productivity','step_rate',
                     'falloff')),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                tested_on TEXT NOT NULL,
                duration_minutes INTEGER NOT NULL
                    CHECK (duration_minutes BETWEEN 10 AND 43200),
                rate_milli_l_s INTEGER NOT NULL
                    CHECK (rate_milli_l_s BETWEEN 0 AND 500000),
                wellhead_pressure_milli_bar INTEGER NOT NULL
                    CHECK (wellhead_pressure_milli_bar
                        BETWEEN 0 AND 700000),
                bottomhole_temp_milli_c INTEGER NOT NULL
                    CHECK (bottomhole_temp_milli_c
                        BETWEEN 0 AND 450000),
                recovery_bp INTEGER NOT NULL
                    CHECK (recovery_bp BETWEEN 0 AND 10000),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (kind = 'falloff' OR rate_milli_l_s > 0),
                CHECK (kind <> 'falloff' OR recovery_bp > 0),
                CHECK ((verified_by IS NULL)
                    = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX egs_flow_tests_idx" " ON egs_flow_tests(well_id, status, tested_on)",
            "CREATE UNIQUE INDEX egs_flow_tests_live_idx"
            " ON egs_flow_tests(well_id, kind, tested_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
