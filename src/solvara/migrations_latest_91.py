"""Schema migration (version 91): offshore foundation scour.

This register is the operations ledger for scour protection
around fixed-bottom offshore wind foundations: the seabed
erosion a monopile, jacket, tripod or gravity base invites,
the surveys that measure it, the rock placed to arrest it and
the cable protection where array cables meet the foundation.
A foundation fixes one turbine position at one site with its
water depth, pile diameter, embedment, the design scour depth
the structure may tolerate and the radius its protection must
cover. Scour surveys (multibeam, ROV, diver, sonar) record the
deepest pit, its extent, any exposed pile length and how much
of the protection layer still covers the bed; severity is
derived against the design allowance, never typed. Rock
placements are the planned tonnage, footprint, layer thickness
and stone size of one remediation campaign, placed one at a
time per foundation and closed second-person. Cable
protections record the mattress, rock berm, split pipe or
shells guarding one cable approach, its length and burial.

Distinct from floating wind mooring integrity (``fwm_*``:
mooring lines, anchors and tension surveys of a floating
platform that has no fixed foundation to scour), from offshore
logistics (``ofl_*``: O&M bases, mobilisations, staging and
heavy lifts that move people and parts to the field) and from
offshore substation export cables (``oss_*``): this is the
seabed itself around a fixed foundation -- pit growth,
protection coverage and the rock that restores it. Approval,
survey and cable verification, placement closure and
retirement are second-person.
"""

from __future__ import annotations

LATEST_91_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        91,
        (
            """
            CREATE TABLE ofs_foundations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                turbine_ref TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('monopile','jacket','tripod','gravity')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                installed_on TEXT NOT NULL,
                water_depth_milli_m INTEGER NOT NULL
                    CHECK (water_depth_milli_m
                        BETWEEN 3000 AND 120000),
                pile_diameter_milli_m INTEGER NOT NULL
                    CHECK (pile_diameter_milli_m
                        BETWEEN 0 AND 15000),
                embedment_milli_m INTEGER NOT NULL
                    CHECK (embedment_milli_m
                        BETWEEN 0 AND 60000),
                design_scour_milli_m INTEGER NOT NULL
                    CHECK (design_scour_milli_m
                        BETWEEN 100 AND 8000),
                protection_radius_milli_m INTEGER NOT NULL
                    CHECK (protection_radius_milli_m
                        BETWEEN 5000 AND 60000),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((kind = 'gravity')
                    = (pile_diameter_milli_m = 0)),
                CHECK ((kind = 'gravity')
                    = (embedment_milli_m = 0)),
                CHECK (design_scour_milli_m
                    <= water_depth_milli_m),
                CHECK ((approved_by IS NULL)
                    = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL)
                    = (retired_on IS NULL)),
                CHECK ((status = 'retired')
                    = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX ofs_foundations_idx"
            " ON ofs_foundations(site_id, kind, status)",
            "CREATE UNIQUE INDEX ofs_foundations_live_idx"
            " ON ofs_foundations(site_id, turbine_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE ofs_surveys (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                foundation_id INTEGER NOT NULL
                    REFERENCES ofs_foundations(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('multibeam','rov','diver','sonar')),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                surveyed_on TEXT NOT NULL,
                max_scour_milli_m INTEGER NOT NULL
                    CHECK (max_scour_milli_m
                        BETWEEN 0 AND 12000),
                scour_extent_milli_m INTEGER NOT NULL
                    CHECK (scour_extent_milli_m
                        BETWEEN 0 AND 80000),
                exposed_milli_m INTEGER NOT NULL
                    CHECK (exposed_milli_m
                        BETWEEN 0 AND 12000),
                coverage_bp INTEGER NOT NULL
                    CHECK (coverage_bp BETWEEN 0 AND 10000),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (exposed_milli_m <= max_scour_milli_m),
                CHECK ((max_scour_milli_m = 0)
                    = (scour_extent_milli_m = 0)),
                CHECK ((verified_by IS NULL)
                    = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX ofs_surveys_idx"
            " ON ofs_surveys(foundation_id, status, surveyed_on)",
            "CREATE UNIQUE INDEX ofs_surveys_live_idx"
            " ON ofs_surveys(foundation_id, kind, surveyed_on)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE ofs_rock_placements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                foundation_id INTEGER NOT NULL
                    REFERENCES ofs_foundations(id),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','placing','completed',
                     'aborted','void')),
                scheduled_on TEXT NOT NULL,
                vessel_ref TEXT NOT NULL,
                d50_milli_m INTEGER NOT NULL
                    CHECK (d50_milli_m BETWEEN 50 AND 1000),
                mass_kg INTEGER NOT NULL
                    CHECK (mass_kg BETWEEN 1000 AND 20000000),
                area_milli_m2 INTEGER NOT NULL
                    CHECK (area_milli_m2
                        BETWEEN 10000 AND 20000000),
                layer_milli_m INTEGER NOT NULL
                    CHECK (layer_milli_m BETWEEN 100 AND 3000),
                current_milli_m_s INTEGER NOT NULL
                    CHECK (current_milli_m_s
                        BETWEEN 0 AND 4000),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((closed_by IS NULL)
                    = (closed_on IS NULL)),
                CHECK ((status IN ('completed','aborted'))
                    = (closed_by IS NOT NULL))
            )
            """,
            "CREATE INDEX ofs_rock_idx"
            " ON ofs_rock_placements"
            "(foundation_id, status, scheduled_on)",
            "CREATE UNIQUE INDEX ofs_rock_placing_idx"
            " ON ofs_rock_placements(foundation_id)"
            " WHERE status = 'placing'",
            """
            CREATE TABLE ofs_cable_protections (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                foundation_id INTEGER NOT NULL
                    REFERENCES ofs_foundations(id),
                cable_ref TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('mattress','rock_berm','split_pipe',
                     'shells')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','installed','verified',
                     'removed','void')),
                installed_on TEXT,
                length_milli_m INTEGER NOT NULL
                    CHECK (length_milli_m
                        BETWEEN 1000 AND 200000),
                burial_milli_m INTEGER NOT NULL
                    CHECK (burial_milli_m
                        BETWEEN 0 AND 4000),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status IN
                        ('installed','verified','removed'))
                    = (installed_on IS NOT NULL)),
                CHECK ((verified_by IS NULL)
                    = (verified_on IS NULL)),
                CHECK (status <> 'verified'
                    OR verified_by IS NOT NULL)
            )
            """,
            "CREATE INDEX ofs_cable_idx"
            " ON ofs_cable_protections"
            "(foundation_id, status, cable_ref)",
            "CREATE UNIQUE INDEX ofs_cable_live_idx"
            " ON ofs_cable_protections"
            "(foundation_id, cable_ref, kind)"
            " WHERE status NOT IN ('removed','void')",
        ),
    ),
)
