"""Schema migration (version 82): floating wind mooring integrity.

Version 81 is reserved by the parallel round 100; gaps are
tolerated until the rounds merge in order. This register follows
the station-keeping side of a floating turbine -- the platform,
its mooring lines and anchors, the tension and offset surveys
that prove it stayed inside its watch circle, and the integrity
checks on chain, rope and anchor -- distinct from the generic
wind and floating-solar registers, which model turbines and
floats but know nothing of pretension, breaking load, scope or
anchor drag. A unit fixes the site, platform and anchor kinds,
water depth, rating, rotor and hub geometry, the per-line design
tension, the watch-circle radius and the planned line count
every line, survey and check is judged against. Line rows state
kind, length, diameter, minimum breaking load, pretension and
azimuth, so scope and safety factor are derived, never typed.
Survey rows close one date with mean and peak line tension,
platform offset and heading, wave height and wind speed, and
checks record corrosion, fatigue, abrasion, marine growth,
anchor drag and tension-sensor findings against their limits,
verified second-person.
"""

from __future__ import annotations

LATEST_82_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        82,
        (
            """
            CREATE TABLE fwm_units (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','operating','suspended',
                     'retired')),
                platform_kind TEXT NOT NULL CHECK (platform_kind IN
                    ('semi_submersible','spar','tension_leg','barge')),
                anchor_kind TEXT NOT NULL CHECK (anchor_kind IN
                    ('drag_embedment','suction_pile','driven_pile',
                     'gravity','plate')),
                array_ref TEXT NOT NULL DEFAULT '',
                water_depth_milli_m INTEGER NOT NULL
                    CHECK (water_depth_milli_m BETWEEN 10000 AND 2000000),
                rated_w INTEGER NOT NULL CHECK (rated_w > 0),
                rotor_diameter_milli_m INTEGER NOT NULL
                    CHECK (rotor_diameter_milli_m > 0),
                hub_height_milli_m INTEGER NOT NULL
                    CHECK (hub_height_milli_m > 0),
                design_tension_milli_kn INTEGER NOT NULL
                    CHECK (design_tension_milli_kn > 0),
                watch_circle_milli_m INTEGER NOT NULL
                    CHECK (watch_circle_milli_m > 0),
                planned_lines INTEGER NOT NULL
                    CHECK (planned_lines BETWEEN 3 AND 24),
                starts_on TEXT NOT NULL,
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (watch_circle_milli_m <= water_depth_milli_m),
                CHECK (hub_height_milli_m * 2
                    >= rotor_diameter_milli_m + 20000),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN
                    ('approved','operating','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired') = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX fwm_units_idx ON fwm_units(site_id, status)",
            """
            CREATE TABLE fwm_lines (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES fwm_units(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('chain','wire_rope','synthetic_fibre')),
                length_milli_m INTEGER NOT NULL
                    CHECK (length_milli_m > 0),
                diameter_milli_mm INTEGER NOT NULL
                    CHECK (diameter_milli_mm BETWEEN 10000 AND 400000),
                min_breaking_milli_kn INTEGER NOT NULL
                    CHECK (min_breaking_milli_kn > 0),
                pretension_milli_kn INTEGER NOT NULL
                    CHECK (pretension_milli_kn > 0),
                azimuth_milli_deg INTEGER NOT NULL
                    CHECK (azimuth_milli_deg BETWEEN 0 AND 360000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','installed','operating','maintenance',
                     'retired','void')),
                commissioned_by TEXT,
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (min_breaking_milli_kn >= pretension_milli_kn * 2),
                CHECK ((commissioned_by IS NULL)
                    = (commissioned_on IS NULL)),
                CHECK (status NOT IN ('operating','maintenance')
                    OR commissioned_by IS NOT NULL)
            )
            """,
            "CREATE INDEX fwm_lines_idx"
            " ON fwm_lines(unit_id, status, kind)",
            """
            CREATE TABLE fwm_surveys (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES fwm_units(id),
                recorded_on TEXT NOT NULL,
                mean_tension_milli_kn INTEGER NOT NULL
                    CHECK (mean_tension_milli_kn >= 0),
                max_tension_milli_kn INTEGER NOT NULL
                    CHECK (max_tension_milli_kn >= 0),
                offset_milli_m INTEGER NOT NULL
                    CHECK (offset_milli_m >= 0),
                heading_milli_deg INTEGER NOT NULL
                    CHECK (heading_milli_deg BETWEEN 0 AND 360000),
                wave_height_milli_m INTEGER NOT NULL
                    CHECK (wave_height_milli_m >= 0),
                wind_tenths_ms INTEGER NOT NULL
                    CHECK (wind_tenths_ms BETWEEN 0 AND 800),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (max_tension_milli_kn >= mean_tension_milli_kn),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX fwm_surveys_idx"
            " ON fwm_surveys(unit_id, status, recorded_on)",
            "CREATE UNIQUE INDEX fwm_surveys_live_idx"
            " ON fwm_surveys(unit_id, recorded_on)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE fwm_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES fwm_units(id),
                line_id INTEGER REFERENCES fwm_lines(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('corrosion','fatigue','abrasion','marine_growth',
                     'anchor_drag','tension_sensor')),
                limit_milli INTEGER NOT NULL CHECK (limit_milli > 0),
                measured_milli INTEGER NOT NULL
                    CHECK (measured_milli >= 0),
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
                CHECK (result <> 'pass' OR measured_milli <= limit_milli),
                CHECK (result <> 'fail' OR measured_milli > limit_milli),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX fwm_checks_idx"
            " ON fwm_checks(unit_id, status, kind, checked_on)",
            "CREATE INDEX fwm_checks_line_idx"
            " ON fwm_checks(line_id, status)",
            "CREATE UNIQUE INDEX fwm_checks_live_idx"
            " ON fwm_checks(unit_id, kind, checked_on)"
            " WHERE status <> 'void' AND line_id IS NULL",
        ),
    ),
)
