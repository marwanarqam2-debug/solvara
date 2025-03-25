"""Recent schema migrations (versions 30-50), split from migrations_final.

Append-only; schema.py concatenates early, mid, late, later, final,
recent and latest tuples in version order and contiguity is checked
on apply. Versions 51 and later live in ``migrations_latest``;
shipped migrations are never edited in place.
"""

from __future__ import annotations

from solvara.migrations_recent_46_48 import RECENT_46_48_MIGRATIONS

from solvara.migrations_recent_43_45 import RECENT_43_45_MIGRATIONS

from solvara.migrations_recent_40_42 import RECENT_40_42_MIGRATIONS

from solvara.migrations_recent_37_39 import RECENT_37_39_MIGRATIONS

from solvara.migrations_recent_34_36 import RECENT_34_36_MIGRATIONS

from solvara.migrations_recent_30_33 import RECENT_30_33_MIGRATIONS

RECENT_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    RECENT_46_48_MIGRATIONS
    + (
    RECENT_43_45_MIGRATIONS
    + (
    RECENT_40_42_MIGRATIONS
    + (
    RECENT_37_39_MIGRATIONS
    + (
    RECENT_34_36_MIGRATIONS
    + (
    RECENT_30_33_MIGRATIONS
    + (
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
    (
        50,
        (
            """
            CREATE TABLE retrofit_installations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                package_id INTEGER NOT NULL
                    REFERENCES retrofit_packages(id),
                contractor_id INTEGER NOT NULL REFERENCES contractors(id),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','verified',
                     'cancelled')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                measures_completed INTEGER NOT NULL DEFAULT 0
                    CHECK (measures_completed >= 0),
                actual_cost_cents INTEGER
                    CHECK (actual_cost_cents IS NULL
                        OR actual_cost_cents >= 0),
                completed_on TEXT,
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on >= starts_on),
                CHECK ((status IN ('completed','verified'))
                    = (completed_on IS NOT NULL)),
                CHECK (status NOT IN ('completed','verified')
                    OR actual_cost_cents IS NOT NULL),
                CHECK (completed_on IS NULL OR completed_on >= starts_on),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= completed_on)
            )
            """,
            "CREATE INDEX retrofit_installations_package_idx"
            " ON retrofit_installations(package_id, status)",
            "CREATE INDEX retrofit_installations_contractor_idx"
            " ON retrofit_installations(contractor_id, status)",
            """
            CREATE TABLE retrofit_mv_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                package_id INTEGER REFERENCES retrofit_packages(id),
                method TEXT NOT NULL CHECK (method IN
                    ('ipmvp_option_a','ipmvp_option_b','ipmvp_option_c',
                     'ipmvp_option_d','deemed','metered')),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                baseline_wh INTEGER NOT NULL CHECK (baseline_wh > 0),
                actual_wh INTEGER NOT NULL CHECK (actual_wh >= 0),
                adjustment_wh INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= period_end)
            )
            """,
            "CREATE INDEX retrofit_mv_building_idx"
            " ON retrofit_mv_records(building_id, status, period_start)",
            "CREATE INDEX retrofit_mv_package_idx" " ON retrofit_mv_records(package_id, status)",
            """
            CREATE TABLE retrofit_incentives (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                package_id INTEGER REFERENCES retrofit_packages(id),
                programme TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('grant','rebate','tax_credit','loan','subsidy')),
                applied_cents INTEGER NOT NULL CHECK (applied_cents > 0),
                approved_cents INTEGER
                    CHECK (approved_cents IS NULL OR approved_cents >= 0),
                paid_cents INTEGER
                    CHECK (paid_cents IS NULL OR paid_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('applied','approved','paid','rejected','expired')),
                applied_on TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                paid_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (approved_cents IS NULL
                    OR approved_cents <= applied_cents),
                CHECK (paid_cents IS NULL OR approved_cents IS NOT NULL),
                CHECK (paid_cents IS NULL OR paid_cents <= approved_cents),
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (status NOT IN ('approved','paid','rejected')
                    OR decided_by IS NOT NULL),
                CHECK (status NOT IN ('approved','paid')
                    OR approved_cents IS NOT NULL),
                CHECK (status != 'paid' OR paid_on IS NOT NULL),
                CHECK (status != 'paid' OR paid_cents IS NOT NULL),
                CHECK (decided_on IS NULL OR decided_on >= applied_on),
                CHECK (paid_on IS NULL OR paid_on >= decided_on)
            )
            """,
            "CREATE INDEX retrofit_incentives_building_idx"
            " ON retrofit_incentives(building_id, status)",
            """
            CREATE TABLE retrofit_epc_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                contractor_id INTEGER NOT NULL REFERENCES contractors(id),
                guaranteed_annual_saving_wh INTEGER NOT NULL
                    CHECK (guaranteed_annual_saving_wh > 0),
                annual_fee_cents INTEGER NOT NULL
                    CHECK (annual_fee_cents >= 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX retrofit_epc_building_idx"
            " ON retrofit_epc_contracts(building_id, status)",
            "CREATE INDEX retrofit_epc_contractor_idx"
            " ON retrofit_epc_contracts(contractor_id, status)",
            """
            CREATE TABLE retrofit_complaints (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                category TEXT NOT NULL CHECK (category IN
                    ('too_hot','too_cold','draught','humidity','noise',
                     'air_quality','other')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('low','medium','high','critical')),
                reported_on TEXT NOT NULL,
                description TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('open','investigating','resolved','closed')),
                resolved_by TEXT,
                resolved_on TEXT,
                resolution TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((resolved_by IS NULL) = (resolved_on IS NULL)),
                CHECK ((status IN ('resolved','closed'))
                    = (resolved_by IS NOT NULL)),
                CHECK (resolved_on IS NULL OR resolved_on >= reported_on)
            )
            """,
            "CREATE INDEX retrofit_complaints_building_idx"
            " ON retrofit_complaints(building_id, status, severity)",
        ),
    ),
    )
    )
    )
    )
    )
    )
)
