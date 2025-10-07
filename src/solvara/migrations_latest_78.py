"""Schema migration (version 78): wind repowering operations.

Version 77 is reserved by the parallel round 94; gaps are
tolerated until the rounds merge in order. This register follows
the physical swap itself, distinct from the generic repowering
project ledger, which re-rates existing assets and prices payback
but knows nothing of turbine positions, rotor geometry, crane
lifts or noise limits. A project fixes the site, the grid export
cap the new layout must fit under, baseline and target annual
energy, the permit reference and the start and target commercial
operation dates. Turbine rows state the old machines coming out
and the new machines going in, with rated power, rotor diameter,
hub height and foundation treatment, so capacity, count and
specific power are derived, never typed. Works sequence the
dismantling, foundations, crane lifts, cabling, grid outage,
commissioning and restoration; completing a dismantle, lift or
commissioning work moves its turbine in the same transaction.
Assessments record noise, shadow flicker, wake, bird/bat and
grid-compliance findings against their permit limits, verified
second-person.
"""

from __future__ import annotations

LATEST_78_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        78,
        (
            """
            CREATE TABLE wrp_projects (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','in_progress','completed',
                     'cancelled')),
                grid_export_cap_w INTEGER NOT NULL
                    CHECK (grid_export_cap_w > 0),
                baseline_annual_wh INTEGER NOT NULL
                    CHECK (baseline_annual_wh > 0),
                target_annual_wh INTEGER NOT NULL
                    CHECK (target_annual_wh > 0),
                permit_ref TEXT NOT NULL DEFAULT '',
                starts_on TEXT NOT NULL,
                target_cod_on TEXT NOT NULL,
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (target_annual_wh > baseline_annual_wh),
                CHECK (target_cod_on > starts_on),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('approved','in_progress','completed')
                    OR approved_by IS NOT NULL),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed') = (completed_by IS NOT NULL))
            )
            """,
            "CREATE INDEX wrp_projects_idx ON wrp_projects(site_id, status)",
            """
            CREATE TABLE wrp_turbines (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                project_id INTEGER NOT NULL REFERENCES wrp_projects(id),
                role TEXT NOT NULL CHECK (role IN ('old','new')),
                model TEXT NOT NULL,
                rated_w INTEGER NOT NULL CHECK (rated_w > 0),
                rotor_milli_m INTEGER NOT NULL CHECK (rotor_milli_m > 0),
                hub_milli_m INTEGER NOT NULL CHECK (hub_milli_m > 0),
                foundation TEXT NOT NULL CHECK (foundation IN
                    ('existing','reused','extended','new')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','removed','installed','commissioned',
                     'void')),
                event_on TEXT,
                event_by TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (hub_milli_m * 2 > rotor_milli_m),
                CHECK ((role = 'old') = (foundation = 'existing')),
                CHECK (role <> 'old'
                    OR status IN ('planned','removed','void')),
                CHECK (role <> 'new'
                    OR status IN ('planned','installed','commissioned',
                                  'void')),
                CHECK ((event_by IS NULL) = (event_on IS NULL)),
                CHECK ((status IN ('removed','installed','commissioned'))
                    = (event_by IS NOT NULL))
            )
            """,
            "CREATE INDEX wrp_turbines_idx" " ON wrp_turbines(project_id, role, status)",
            """
            CREATE TABLE wrp_works (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                project_id INTEGER NOT NULL REFERENCES wrp_projects(id),
                turbine_id INTEGER REFERENCES wrp_turbines(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('dismantle','foundation','crane_lift','cable',
                     'grid_outage','commissioning','restoration')),
                contractor TEXT NOT NULL,
                planned_start_on TEXT NOT NULL,
                planned_end_on TEXT NOT NULL,
                estimated_cents INTEGER NOT NULL
                    CHECK (estimated_cents >= 0),
                actual_cents INTEGER
                    CHECK (actual_cents IS NULL OR actual_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','cancelled')),
                completed_by TEXT,
                completed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (planned_end_on >= planned_start_on),
                CHECK (kind = 'cable'
                    OR (kind IN ('dismantle','foundation','crane_lift',
                                 'commissioning'))
                       = (turbine_id IS NOT NULL)),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK ((status = 'completed') = (actual_cents IS NOT NULL))
            )
            """,
            "CREATE INDEX wrp_works_idx" " ON wrp_works(project_id, status, planned_start_on)",
            "CREATE INDEX wrp_works_turbine_idx" " ON wrp_works(turbine_id, status)",
            """
            CREATE TABLE wrp_assessments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                project_id INTEGER NOT NULL REFERENCES wrp_projects(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('noise','shadow_flicker','wake','bird_bat',
                     'grid_compliance')),
                method TEXT NOT NULL CHECK (method IN
                    ('modelled','measured')),
                limit_milli INTEGER NOT NULL CHECK (limit_milli > 0),
                measured_milli INTEGER NOT NULL
                    CHECK (measured_milli >= 0),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','conditional','fail')),
                assessed_on TEXT NOT NULL,
                next_due_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (next_due_on > assessed_on),
                CHECK (result <> 'pass' OR measured_milli <= limit_milli),
                CHECK (result <> 'fail' OR measured_milli > limit_milli),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX wrp_assessments_idx"
            " ON wrp_assessments(project_id, status, kind, assessed_on)",
            "CREATE UNIQUE INDEX wrp_assessments_live_idx"
            " ON wrp_assessments(project_id, kind, assessed_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
