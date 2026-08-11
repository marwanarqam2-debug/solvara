"""Schema migration (version 104): green ammonia shipping
corridor terminal operations.

Version 103 is reserved by the parallel round; gaps are
tolerated until the rounds merge in order. This register is
the operations ledger for the cargo terminals at either end
of a green ammonia shipping corridor: where ammonia made
from renewable hydrogen is stored in pressurised spheres
and loaded aboard a carrier for the corridor crossing, or
discharged from one on arrival. A terminal fixes its
corridor role (export loading or import discharge), its
transfer mode (marine loading arm or flexible hose), berth
count, sphere storage capacity, and the promises a loading
call must meet there: the loading-rate ceiling, the berth
turnaround ceiling, the purity floor and the water ceiling.
A storage sphere is one pressurised vessel allocated to one
terminal, with capacity, inventory on hand and measured
purity and water content deriving a premium / standard /
off-spec grade. A loading call is one vessel call drawing
ammonia from one approved sphere: tonnage, duration, purity
and water derive the loading rate, the A-D loading grade
and the pass/fail result against the terminal promises,
never typed. A safety check records gas-detector coverage,
peak ammonia concentration, relief-valve test coverage and
exclusion-zone breaches, deriving a sound / watch / stop
health, because ammonia's toxicity makes the jetty evidence
a safety matter, not paperwork.

Distinct from e-fuels production (``ef_*``: synthesising the
ammonia in the first place), green-corridor bunkering
(``gcb_*``: fuelling the ship itself for its own propulsion)
and the hydrogen terminal (``hxt_*``: liquid hydrogen
storage and loading): nothing here synthesises a molecule,
bunkers a vessel or handles hydrogen. The questions are
whether saleable ammonia was in the sphere, whether the
call loaded it inside the rate, turnaround and quality
promises, and whether the terminal's safety evidence is
current. Approval, retirement and verification are
second-person throughout.
"""

from __future__ import annotations

LATEST_104_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        104,
        (
            """
            CREATE TABLE nh3_terminals (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                corridor_ref TEXT NOT NULL,
                terminal_ref TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN
                    ('export','import')),
                transfer_mode TEXT NOT NULL
                    CHECK (transfer_mode IN
                    ('marine_arm','flexible_hose')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT NOT NULL,
                berth_count INTEGER NOT NULL
                    CHECK (berth_count BETWEEN 1 AND 8),
                storage_capacity_tonnes INTEGER NOT NULL
                    CHECK (storage_capacity_tonnes
                        BETWEEN 1000 AND 200000),
                max_loading_rate_tph INTEGER NOT NULL
                    CHECK (max_loading_rate_tph
                        BETWEEN 100 AND 5000),
                max_turnaround_hours INTEGER NOT NULL
                    CHECK (max_turnaround_hours
                        BETWEEN 4 AND 120),
                min_purity_bp INTEGER NOT NULL
                    CHECK (min_purity_bp
                        BETWEEN 9000 AND 10000),
                max_water_ppm INTEGER NOT NULL
                    CHECK (max_water_ppm BETWEEN 0 AND 1000),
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
            "CREATE INDEX nh3_terminals_idx"
            " ON nh3_terminals(site_id, role, status)",
            "CREATE UNIQUE INDEX nh3_terminals_live_idx"
            " ON nh3_terminals(site_id, corridor_ref, terminal_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE nh3_spheres (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                terminal_id INTEGER NOT NULL
                    REFERENCES nh3_terminals(id),
                sphere_ref TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('registered','approved','emptied',
                     'quarantined')),
                filled_on TEXT NOT NULL,
                capacity_tonnes INTEGER NOT NULL
                    CHECK (capacity_tonnes
                        BETWEEN 100 AND 50000),
                inventory_tonnes INTEGER NOT NULL
                    CHECK (inventory_tonnes
                        BETWEEN 0 AND 50000),
                purity_bp INTEGER NOT NULL
                    CHECK (purity_bp BETWEEN 9000 AND 10000),
                water_ppm INTEGER NOT NULL
                    CHECK (water_ppm BETWEEN 0 AND 5000),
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
                CHECK (inventory_tonnes <= capacity_tonnes),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('approved','emptied')
                    OR approved_by IS NOT NULL)
            )
            """,
            "CREATE INDEX nh3_spheres_idx"
            " ON nh3_spheres(terminal_id, status)",
            "CREATE UNIQUE INDEX nh3_spheres_live_idx"
            " ON nh3_spheres(terminal_id, sphere_ref)"
            " WHERE status <> 'quarantined'",
            """
            CREATE TABLE nh3_calls (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                terminal_id INTEGER NOT NULL
                    REFERENCES nh3_terminals(id),
                sphere_id INTEGER NOT NULL
                    REFERENCES nh3_spheres(id),
                call_ref TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                loaded_on TEXT NOT NULL,
                loaded_tonnes INTEGER NOT NULL
                    CHECK (loaded_tonnes BETWEEN 1 AND 100000),
                duration_hours_milli INTEGER NOT NULL
                    CHECK (duration_hours_milli
                        BETWEEN 500 AND 200000),
                purity_bp INTEGER NOT NULL
                    CHECK (purity_bp BETWEEN 9000 AND 10000),
                water_ppm INTEGER NOT NULL
                    CHECK (water_ppm BETWEEN 0 AND 5000),
                loading_rate_tph_milli INTEGER NOT NULL
                    CHECK (loading_rate_tph_milli
                        BETWEEN 0 AND 10000000),
                loading_grade TEXT NOT NULL
                    CHECK (loading_grade IN
                    ('A','B','C','D')),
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
            "CREATE INDEX nh3_calls_idx"
            " ON nh3_calls(terminal_id, status, loaded_on)",
            "CREATE UNIQUE INDEX nh3_calls_live_idx"
            " ON nh3_calls(terminal_id, call_ref)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE nh3_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                terminal_id INTEGER NOT NULL
                    REFERENCES nh3_terminals(id),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                checked_on TEXT NOT NULL,
                detector_coverage_bp INTEGER NOT NULL
                    CHECK (detector_coverage_bp
                        BETWEEN 0 AND 10000),
                max_nh3_ppm INTEGER NOT NULL
                    CHECK (max_nh3_ppm BETWEEN 0 AND 1000),
                relief_coverage_bp INTEGER NOT NULL
                    CHECK (relief_coverage_bp
                        BETWEEN 0 AND 10000),
                exclusion_breaches INTEGER NOT NULL
                    CHECK (exclusion_breaches BETWEEN 0 AND 100),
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
            "CREATE INDEX nh3_checks_idx"
            " ON nh3_checks(terminal_id, status, checked_on)",
            "CREATE UNIQUE INDEX nh3_checks_live_idx"
            " ON nh3_checks(terminal_id, checked_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
