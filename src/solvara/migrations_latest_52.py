"""Schema migrations (version 52), split from ``migrations_latest_51_52``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_latest_51_52`` module without editing a statement;
``migrations_latest_51_52`` concatenates them back in version order.
"""

from __future__ import annotations

from solvara.migrations_latest_52b import LATEST_52_B_STATEMENTS

_LATEST_52_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        52,
        (
            """
            CREATE TABLE sl_packs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                source TEXT NOT NULL CHECK (source IN
                    ('ev_fleet','stationary_storage','warranty_return',
                     'decommissioned_asset')),
                chemistry TEXT NOT NULL CHECK (chemistry IN
                    ('lfp','nmc','nca','lmo','lead_acid')),
                manufacturer TEXT NOT NULL,
                original_capacity_wh INTEGER NOT NULL
                    CHECK (original_capacity_wh > 0),
                module_count INTEGER NOT NULL CHECK (module_count > 0),
                received_on TEXT NOT NULL,
                acquisition_cost_cents INTEGER NOT NULL
                    CHECK (acquisition_cost_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('received','quarantine','testing','graded',
                     'repurposing','repurposed','rejected','recycled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX sl_packs_idx" " ON sl_packs(site_id, status, received_on)",
            """
            CREATE TABLE sl_grades (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pack_id INTEGER NOT NULL REFERENCES sl_packs(id),
                assessed_on TEXT NOT NULL,
                measured_capacity_wh INTEGER NOT NULL
                    CHECK (measured_capacity_wh >= 0),
                soh_bp INTEGER NOT NULL CHECK (soh_bp BETWEEN 0 AND 10000),
                grade TEXT NOT NULL CHECK (grade IN ('A','B','C','D','reject')),
                resistance_milliohm INTEGER NOT NULL
                    CHECK (resistance_milliohm > 0),
                cycle_count INTEGER NOT NULL CHECK (cycle_count >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= assessed_on)
            )
            """,
            "CREATE INDEX sl_grades_idx" " ON sl_grades(pack_id, status, assessed_on)",
            """
            CREATE TABLE sl_modules (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pack_id INTEGER NOT NULL REFERENCES sl_packs(id),
                position INTEGER NOT NULL CHECK (position > 0),
                nominal_wh INTEGER NOT NULL CHECK (nominal_wh > 0),
                usable_wh INTEGER NOT NULL DEFAULT 0
                    CHECK (usable_wh >= 0 AND usable_wh <= nominal_wh),
                status TEXT NOT NULL CHECK (status IN
                    ('harvested','testing','passed','failed','allocated',
                     'installed','recycled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (pack_id, position)
            )
            """,
            "CREATE INDEX sl_modules_idx" " ON sl_modules(pack_id, status)",
            """
            CREATE TABLE sl_module_tests (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES sl_modules(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('capacity','impedance','insulation','self_discharge')),
                tested_on TEXT NOT NULL,
                measured_milli INTEGER NOT NULL CHECK (measured_milli >= 0),
                limit_milli INTEGER NOT NULL CHECK (limit_milli > 0),
                result TEXT NOT NULL CHECK (result IN ('pass','fail')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= tested_on)
            )
            """,
            "CREATE INDEX sl_module_tests_idx"
            " ON sl_module_tests(module_id, kind, status, tested_on)",
            """
            CREATE TABLE sl_lines (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                process TEXT NOT NULL CHECK (process IN
                    ('disassembly','testing','reassembly','full')),
                daily_capacity_modules INTEGER NOT NULL
                    CHECK (daily_capacity_modules > 0),
                min_grade TEXT NOT NULL CHECK (min_grade IN ('A','B','C','D')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX sl_lines_idx" " ON sl_lines(site_id, status)",
            """
            CREATE TABLE sl_batches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL REFERENCES sl_lines(id),
                name TEXT NOT NULL,
                application TEXT NOT NULL CHECK (application IN
                    ('stationary_storage','backup_power','microgrid',
                     'ev_charging_buffer','telecom')),
                target_capacity_wh INTEGER NOT NULL
                    CHECK (target_capacity_wh > 0),
                min_soh_bp INTEGER NOT NULL
                    CHECK (min_soh_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','certified',
                     'cancelled')),
                created_by TEXT NOT NULL,
                certified_by TEXT,
                certified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((certified_by IS NULL) = (certified_on IS NULL)),
                CHECK ((status = 'certified') = (certified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX sl_batches_idx" " ON sl_batches(line_id, status)",
            """
            CREATE TABLE sl_batch_modules (
                id INTEGER PRIMARY KEY,
                batch_id INTEGER NOT NULL REFERENCES sl_batches(id),
                module_id INTEGER NOT NULL UNIQUE REFERENCES sl_modules(id),
                allocated_on TEXT NOT NULL,
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (batch_id, module_id)
            )
            """,
            *LATEST_52_B_STATEMENTS,
        ),
    ),
)

LATEST_52_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = _LATEST_52_MIGRATIONS
