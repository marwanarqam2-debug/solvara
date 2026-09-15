"""Schema migrations (versions 60-61), split from ``migrations_latest_59_61``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_latest_59_61`` module without editing a statement;
``migrations_latest_59_61`` concatenates them back in version order.
"""

from __future__ import annotations

from solvara.migrations_latest_61 import LATEST_61_MIGRATIONS

_LATEST_60_61_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        60,
        (
            """
            CREATE TABLE wr_blades (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 3),
                serial TEXT NOT NULL,
                model TEXT NOT NULL,
                length_milli_m INTEGER NOT NULL CHECK (length_milli_m > 0),
                root_diameter_milli_m INTEGER NOT NULL
                    CHECK (root_diameter_milli_m > 0),
                mass_kg INTEGER NOT NULL CHECK (mass_kg > 0),
                design_life_years INTEGER NOT NULL
                    CHECK (design_life_years BETWEEN 1 AND 60),
                installed_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (root_diameter_milli_m < length_milli_m)
            )
            """,
            "CREATE INDEX wr_blades_asset_idx ON wr_blades(asset_id, status)",
            "CREATE UNIQUE INDEX wr_blades_position_idx"
            " ON wr_blades(asset_id, position) WHERE status != 'retired'",
            """
            CREATE TABLE wr_inspections (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                blade_id INTEGER NOT NULL REFERENCES wr_blades(id),
                method TEXT NOT NULL CHECK (method IN
                    ('drone','rope','platform','ground','internal')),
                inspected_on TEXT NOT NULL,
                inspector TEXT NOT NULL,
                coverage_bp INTEGER NOT NULL
                    CHECK (coverage_bp BETWEEN 1 AND 10000),
                findings_count INTEGER NOT NULL CHECK (findings_count >= 0),
                wind_tenths_ms INTEGER NOT NULL CHECK (wind_tenths_ms >= 0),
                crew_count INTEGER NOT NULL CHECK (crew_count > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= inspected_on)
            )
            """,
            "CREATE INDEX wr_inspections_idx" " ON wr_inspections(blade_id, status, inspected_on)",
            """
            CREATE TABLE wr_damage (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                blade_id INTEGER NOT NULL REFERENCES wr_blades(id),
                inspection_id INTEGER REFERENCES wr_inspections(id),
                damage_class TEXT NOT NULL CHECK (damage_class IN
                    ('leading_edge_erosion','crack','delamination',
                     'lightning','gelcoat','bond_line','root_insert',
                     'tip','surface','trailing_edge')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','moderate','major','critical')),
                radial_milli_m INTEGER NOT NULL CHECK (radial_milli_m >= 0),
                length_milli_m INTEGER NOT NULL CHECK (length_milli_m > 0),
                width_milli_m INTEGER NOT NULL CHECK (width_milli_m > 0),
                reported_on TEXT NOT NULL,
                due_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('reported','assessed','planned','repaired',
                     'deferred','closed')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (due_on >= reported_on),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK (closed_on IS NULL OR closed_on >= reported_on)
            )
            """,
            "CREATE INDEX wr_damage_idx" " ON wr_damage(blade_id, status, severity, due_on)",
            """
            CREATE TABLE wr_campaigns (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('repair','leading_edge','life_extension','mixed')),
                contractor TEXT NOT NULL,
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                budget_cents INTEGER NOT NULL CHECK (budget_cents > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','approved','in_progress','completed',
                     'cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on >= starts_on),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL))
            )
            """,
            "CREATE INDEX wr_campaigns_idx ON wr_campaigns(site_id, status)",
            """
            CREATE TABLE wr_repair_jobs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                campaign_id INTEGER NOT NULL REFERENCES wr_campaigns(id),
                damage_id INTEGER NOT NULL REFERENCES wr_damage(id),
                technique TEXT NOT NULL CHECK (technique IN
                    ('scarf_patch','laminate_patch','lep_shell',
                     'tip_rebuild','lightning_repair','gelcoat',
                     'structural','bond_repair')),
                planned_start_on TEXT NOT NULL,
                planned_end_on TEXT NOT NULL,
                estimated_cents INTEGER NOT NULL
                    CHECK (estimated_cents >= 0),
                actual_cents INTEGER CHECK (actual_cents >= 0),
                downtime_tenths_h INTEGER NOT NULL DEFAULT 0
                    CHECK (downtime_tenths_h >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (planned_end_on >= planned_start_on),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK ((status = 'completed') = (actual_cents IS NOT NULL)),
                CHECK (completed_on IS NULL
                    OR completed_on >= planned_start_on)
            )
            """,
            "CREATE INDEX wr_repair_jobs_campaign_idx" " ON wr_repair_jobs(campaign_id, status)",
            "CREATE INDEX wr_repair_jobs_damage_idx" " ON wr_repair_jobs(damage_id, status)",
            """
            CREATE TABLE wr_lep (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                blade_id INTEGER NOT NULL REFERENCES wr_blades(id),
                product TEXT NOT NULL CHECK (product IN
                    ('tape','coating','shell','paint','film')),
                applied_on TEXT NOT NULL,
                coverage_milli_m INTEGER NOT NULL
                    CHECK (coverage_milli_m > 0),
                thickness_milli_mm INTEGER NOT NULL
                    CHECK (thickness_milli_mm > 0),
                warranty_months INTEGER NOT NULL
                    CHECK (warranty_months BETWEEN 0 AND 240),
                status TEXT NOT NULL CHECK (status IN
                    ('applied','verified','removed','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK (status != 'verified' OR verified_by IS NOT NULL),
                CHECK (verified_on IS NULL OR verified_on >= applied_on)
            )
            """,
            "CREATE INDEX wr_lep_idx ON wr_lep(blade_id, status, applied_on)",
            """
            CREATE TABLE wr_life_assessments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                blade_id INTEGER NOT NULL REFERENCES wr_blades(id),
                assessed_on TEXT NOT NULL,
                method TEXT NOT NULL CHECK (method IN
                    ('load_analysis','inspection_review','aeroelastic',
                     'combined')),
                remaining_tenths_years INTEGER NOT NULL
                    CHECK (remaining_tenths_years >= 0),
                extension_tenths_years INTEGER NOT NULL
                    CHECK (extension_tenths_years >= 0),
                confidence_bp INTEGER NOT NULL
                    CHECK (confidence_bp BETWEEN 1 AND 10000),
                recommendation TEXT NOT NULL CHECK (recommendation IN
                    ('extend','monitor','repair','retire','repower')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status IN ('confirmed','locked'))
                    = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= assessed_on),
                CHECK (extension_tenths_years
                    <= remaining_tenths_years),
                CHECK ((recommendation = 'extend')
                    = (extension_tenths_years > 0))
            )
            """,
            "CREATE INDEX wr_life_idx" " ON wr_life_assessments(blade_id, status, assessed_on)",
            """
            CREATE TABLE wr_warranties (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                blade_id INTEGER NOT NULL REFERENCES wr_blades(id),
                provider TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('blade','leading_edge','repair','full_service')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                limit_cents INTEGER NOT NULL CHECK (limit_cents > 0),
                deductible_cents INTEGER NOT NULL
                    CHECK (deductible_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK (deductible_cents < limit_cents)
            )
            """,
            "CREATE INDEX wr_warranties_idx" " ON wr_warranties(blade_id, kind, status)",
            """
            CREATE TABLE wr_warranty_claims (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                warranty_id INTEGER NOT NULL REFERENCES wr_warranties(id),
                damage_id INTEGER REFERENCES wr_damage(id),
                claimed_cents INTEGER NOT NULL CHECK (claimed_cents > 0),
                approved_cents INTEGER CHECK (approved_cents >= 0),
                settled_cents INTEGER CHECK (settled_cents >= 0),
                reported_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('reported','submitted','approved','rejected',
                     'settled','withdrawn')),
                created_by TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (decided_on IS NULL OR decided_on >= reported_on),
                CHECK (approved_cents IS NULL
                    OR approved_cents <= claimed_cents),
                CHECK (settled_cents IS NULL
                    OR settled_cents <= approved_cents),
                CHECK ((status IN ('approved','rejected','settled'))
                    = (decided_by IS NOT NULL)),
                CHECK ((status = 'settled')
                    = (settled_cents IS NOT NULL))
            )
            """,
            "CREATE INDEX wr_claims_idx" " ON wr_warranty_claims(warranty_id, status)",
        ),
    ),
)

LATEST_60_61_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _LATEST_60_61_MIGRATIONS + LATEST_61_MIGRATIONS
)
