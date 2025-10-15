"""Schema migration (version 79): tidal lagoon operations.

An impoundment lagoon is not a tidal-stream device: the basin,
the wall, the sluices and the operating levels are the plant,
and generation is the controlled emptying (ebb) or filling
(flood) of a known volume through bulb turbines under a known
head. The lagoon row therefore fixes the basin area, wall
length, mean tidal range, the operating level band, the grid
export cap, the design annual energy, the consent reference
and the target operating date, so prism volume, theoretical
cycle energy and exchange time are derived, never typed.
Turbines state rated power, runner diameter and their head
band; sluices state width, sill level and discharge capacity,
fish passes and navigation locks carrying no discharge claim.
Cycles record one generation window with its start and end
levels and predicted energy, closed second-person with the
actual, both capped by the physics of the basin and by the
commissioned nameplate over the window.
"""

from __future__ import annotations

LATEST_79_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        79,
        (
            """
            CREATE TABLE tlag_lagoons (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','operating','decommissioned',
                     'cancelled')),
                basin_area_milli_km2 INTEGER NOT NULL
                    CHECK (basin_area_milli_km2 > 0),
                wall_length_milli_m INTEGER NOT NULL
                    CHECK (wall_length_milli_m > 0),
                mean_range_milli_m INTEGER NOT NULL
                    CHECK (mean_range_milli_m > 0),
                min_level_milli_m INTEGER NOT NULL
                    CHECK (min_level_milli_m >= 0),
                max_level_milli_m INTEGER NOT NULL
                    CHECK (max_level_milli_m > 0),
                grid_export_cap_w INTEGER NOT NULL
                    CHECK (grid_export_cap_w > 0),
                design_annual_wh INTEGER NOT NULL
                    CHECK (design_annual_wh > 0),
                consent_ref TEXT NOT NULL DEFAULT '',
                target_operating_on TEXT NOT NULL,
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                operating_by TEXT,
                operating_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (max_level_milli_m > min_level_milli_m),
                CHECK (max_level_milli_m - min_level_milli_m
                    >= mean_range_milli_m),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('approved','operating',
                    'decommissioned') OR approved_by IS NOT NULL),
                CHECK ((operating_by IS NULL) = (operating_on IS NULL)),
                CHECK (status NOT IN ('operating','decommissioned')
                    OR operating_by IS NOT NULL)
            )
            """,
            "CREATE INDEX tlag_lagoons_idx ON tlag_lagoons(site_id, status)",
            """
            CREATE TABLE tlag_turbines (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                lagoon_id INTEGER NOT NULL REFERENCES tlag_lagoons(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('bulb','rim','straflo')),
                rated_w INTEGER NOT NULL CHECK (rated_w > 0),
                runner_milli_m INTEGER NOT NULL
                    CHECK (runner_milli_m > 0),
                min_head_milli_m INTEGER NOT NULL
                    CHECK (min_head_milli_m > 0),
                rated_head_milli_m INTEGER NOT NULL
                    CHECK (rated_head_milli_m > 0),
                max_head_milli_m INTEGER NOT NULL
                    CHECK (max_head_milli_m > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','installed','commissioned','void')),
                event_on TEXT,
                event_by TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (min_head_milli_m < rated_head_milli_m),
                CHECK (rated_head_milli_m <= max_head_milli_m),
                CHECK ((event_by IS NULL) = (event_on IS NULL)),
                CHECK ((status IN ('installed','commissioned'))
                    = (event_by IS NOT NULL))
            )
            """,
            "CREATE INDEX tlag_turbines_idx"
            " ON tlag_turbines(lagoon_id, status)",
            """
            CREATE TABLE tlag_sluices (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                lagoon_id INTEGER NOT NULL REFERENCES tlag_lagoons(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('sluice','fish_pass','navigation_lock')),
                width_milli_m INTEGER NOT NULL CHECK (width_milli_m > 0),
                sill_level_milli_m INTEGER NOT NULL
                    CHECK (sill_level_milli_m >= 0),
                discharge_milli_m3s INTEGER NOT NULL
                    CHECK (discharge_milli_m3s >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((kind = 'sluice') = (discharge_milli_m3s > 0))
            )
            """,
            "CREATE INDEX tlag_sluices_idx"
            " ON tlag_sluices(lagoon_id, kind, status)",
            """
            CREATE TABLE tlag_cycles (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                lagoon_id INTEGER NOT NULL REFERENCES tlag_lagoons(id),
                mode TEXT NOT NULL CHECK (mode IN ('ebb','flood')),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                start_level_milli_m INTEGER NOT NULL
                    CHECK (start_level_milli_m >= 0),
                end_level_milli_m INTEGER NOT NULL
                    CHECK (end_level_milli_m >= 0),
                predicted_wh INTEGER NOT NULL CHECK (predicted_wh >= 0),
                actual_wh INTEGER
                    CHECK (actual_wh IS NULL OR actual_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('open','closed','void')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((mode = 'ebb')
                    = (start_level_milli_m > end_level_milli_m)),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK ((status = 'closed') = (actual_wh IS NOT NULL))
            )
            """,
            "CREATE INDEX tlag_cycles_idx"
            " ON tlag_cycles(lagoon_id, status, starts_at)",
            "CREATE UNIQUE INDEX tlag_cycles_live_idx"
            " ON tlag_cycles(lagoon_id, mode, starts_at)"
            " WHERE status <> 'void'",
        ),
    ),
)
