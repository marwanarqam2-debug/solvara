"""Schema migrations (versions 49-50), split from ``migrations_recent``.

Append-only and verbatim: ``migrations_recent`` concatenates the split
modules in version order; shipped migrations are never
edited in place.
"""

from __future__ import annotations

from solvara.migrations_recent_50 import RECENT_50_MIGRATIONS

_RECENT_49_50_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        49,
        (
            """
            CREATE TABLE retrofit_buildings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('office','retail','warehouse','school','hospital',
                     'residential','industrial','mixed_use','other')),
                floor_area_m2 INTEGER NOT NULL CHECK (floor_area_m2 > 0),
                year_built INTEGER NOT NULL
                    CHECK (year_built BETWEEN 1600 AND 2100),
                baseline_energy_wh INTEGER NOT NULL
                    CHECK (baseline_energy_wh >= 0),
                baseline_year INTEGER NOT NULL
                    CHECK (baseline_year BETWEEN 1990 AND 2100),
                heating_fuel TEXT NOT NULL CHECK (heating_fuel IN
                    ('gas','electric','oil','district_heat','heat_pump',
                     'biomass','other')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                opened_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'draft') = (opened_on IS NULL))
            )
            """,
            "CREATE INDEX retrofit_buildings_site_idx" " ON retrofit_buildings(site_id, status)",
            """
            CREATE TABLE retrofit_audits (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                audit_level TEXT NOT NULL CHECK (audit_level IN
                    ('walkthrough','detailed','investment_grade')),
                auditor TEXT NOT NULL,
                audited_on TEXT NOT NULL,
                baseline_wh INTEGER NOT NULL CHECK (baseline_wh > 0),
                recommended_saving_bp INTEGER NOT NULL
                    CHECK (recommended_saving_bp BETWEEN 0 AND 10000),
                cost_cents INTEGER NOT NULL CHECK (cost_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= audited_on)
            )
            """,
            "CREATE INDEX retrofit_audits_building_idx"
            " ON retrofit_audits(building_id, status, audited_on)",
            """
            CREATE TABLE retrofit_measures (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                audit_id INTEGER REFERENCES retrofit_audits(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('insulation','glazing','lighting','hvac','heat_pump',
                     'controls','roof','solar_pv','battery','ventilation',
                     'hot_water','other')),
                name TEXT NOT NULL,
                est_cost_cents INTEGER NOT NULL CHECK (est_cost_cents >= 0),
                est_annual_saving_wh INTEGER NOT NULL
                    CHECK (est_annual_saving_wh > 0),
                lifetime_years INTEGER NOT NULL
                    CHECK (lifetime_years BETWEEN 1 AND 60),
                status TEXT NOT NULL CHECK (status IN
                    ('proposed','approved','rejected','installed',
                     'superseded')),
                decided_by TEXT,
                decided_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (status != 'proposed' OR decided_by IS NULL),
                CHECK (status NOT IN ('approved','rejected','installed')
                    OR decided_by IS NOT NULL)
            )
            """,
            "CREATE INDEX retrofit_measures_building_idx"
            " ON retrofit_measures(building_id, status)",
            """
            CREATE TABLE retrofit_packages (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                name TEXT NOT NULL,
                target_saving_bp INTEGER NOT NULL
                    CHECK (target_saving_bp BETWEEN 1 AND 10000),
                budget_cents INTEGER NOT NULL CHECK (budget_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','in_progress','completed',
                     'cancelled')),
                approved_by TEXT,
                approved_on TEXT,
                completed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('approved','in_progress','completed')
                    OR approved_by IS NOT NULL),
                CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
                CHECK (completed_on IS NULL OR completed_on >= approved_on)
            )
            """,
            "CREATE INDEX retrofit_packages_building_idx"
            " ON retrofit_packages(building_id, status)",
            """
            CREATE TABLE retrofit_package_measures (
                id INTEGER PRIMARY KEY,
                package_id INTEGER NOT NULL
                    REFERENCES retrofit_packages(id),
                measure_id INTEGER NOT NULL
                    REFERENCES retrofit_measures(id),
                sequence INTEGER NOT NULL CHECK (sequence > 0),
                created_at TEXT NOT NULL,
                UNIQUE (package_id, measure_id),
                UNIQUE (package_id, sequence)
            )
            """,
            "CREATE INDEX retrofit_package_measures_measure_idx"
            " ON retrofit_package_measures(measure_id)",
        ),
    ),
)

RECENT_49_50_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _RECENT_49_50_MIGRATIONS + RECENT_50_MIGRATIONS
)
