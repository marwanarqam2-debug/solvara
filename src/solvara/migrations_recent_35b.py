"""Schema migration version 35, second half.

Split verbatim from ``migrations_recent_35`` so each module stays
small; the aggregator concatenates the statement halves
in original order and the registry sequence is unchanged.
"""

from __future__ import annotations

RECENT_35_B_STATEMENTS: tuple[str, ...] = (
    "CREATE INDEX restoration_steps_sequence_idx"
    " ON restoration_steps(sequence_id, step_order, status)",
    """
            CREATE TABLE resilience_drills (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                zone_id INTEGER REFERENCES island_zones(id),
                sequence_id INTEGER REFERENCES restoration_sequences(id),
                drill_kind TEXT NOT NULL CHECK (drill_kind IN
                    ('black_start','islanding','load_shed',
                     'restoration','tabletop')),
                scheduled_on TEXT NOT NULL,
                conducted_on TEXT,
                duration_minutes INTEGER
                    CHECK (duration_minutes BETWEEN 1 AND 10080),
                result TEXT NOT NULL CHECK (result IN
                    ('pending','pass','fail','partial')),
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','conducted','signed_off','cancelled')),
                created_by TEXT NOT NULL,
                conducted_by TEXT,
                signed_off_by TEXT,
                signed_off_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status IN ('conducted','signed_off'))
                    = (conducted_on IS NOT NULL)),
                CHECK ((conducted_on IS NULL)
                    = (conducted_by IS NULL)),
                CHECK ((conducted_on IS NULL)
                    = (duration_minutes IS NULL)),
                CHECK (conducted_on IS NULL
                    OR conducted_on >= scheduled_on),
                CHECK ((status = 'signed_off')
                    = (signed_off_by IS NOT NULL)),
                CHECK ((signed_off_by IS NULL)
                    = (signed_off_on IS NULL)),
                CHECK (signed_off_on IS NULL
                    OR signed_off_on >= conducted_on),
                CHECK (status != 'cancelled' OR result = 'pending'),
                CHECK (status NOT IN ('conducted','signed_off')
                    OR result != 'pending')
            )
            """,
    "CREATE INDEX resilience_drills_site_idx"
    " ON resilience_drills(site_id, status, scheduled_on)",
    """
            CREATE TABLE drill_remediations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                drill_id INTEGER NOT NULL
                    REFERENCES resilience_drills(id),
                title TEXT NOT NULL,
                owner TEXT NOT NULL,
                due_on TEXT NOT NULL,
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                status TEXT NOT NULL CHECK (status IN
                    ('open','in_progress','completed','waived')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status IN ('completed','waived'))
                    = (closed_by IS NOT NULL)),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL))
            )
            """,
    "CREATE INDEX drill_remediations_drill_idx" " ON drill_remediations(drill_id, status, due_on)",
    """
            CREATE TABLE readiness_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES blackstart_units(id),
                checked_on TEXT NOT NULL,
                checker TEXT NOT NULL,
                fuel_level_bp INTEGER
                    CHECK (fuel_level_bp BETWEEN 0 AND 10000),
                charge_level_bp INTEGER
                    CHECK (charge_level_bp BETWEEN 0 AND 10000),
                stored_energy_wh INTEGER NOT NULL
                    CHECK (stored_energy_wh >= 0),
                runtime_minutes INTEGER NOT NULL
                    CHECK (runtime_minutes >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (fuel_level_bp IS NULL
                    OR charge_level_bp IS NULL),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL)
                    = (verified_on IS NULL)),
                CHECK (verified_on IS NULL
                    OR verified_on >= checked_on)
            )
            """,
    "CREATE INDEX readiness_checks_unit_idx" " ON readiness_checks(unit_id, status, checked_on)",
    """
            CREATE TABLE islanding_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                zone_id INTEGER NOT NULL REFERENCES island_zones(id),
                cause TEXT NOT NULL CHECK (cause IN
                    ('grid_fault','planned','drill','storm','other')),
                started_at TEXT NOT NULL,
                ended_at TEXT,
                peak_load_w INTEGER NOT NULL CHECK (peak_load_w >= 0),
                served_energy_wh INTEGER NOT NULL
                    CHECK (served_energy_wh >= 0),
                unserved_energy_wh INTEGER NOT NULL
                    CHECK (unserved_energy_wh >= 0),
                load_shed_w INTEGER NOT NULL CHECK (load_shed_w >= 0),
                tiers_shed INTEGER NOT NULL
                    CHECK (tiers_shed IN (0, 2, 3)),
                status TEXT NOT NULL CHECK (status IN
                    ('islanded','resynchronised','failed')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'islanded') = (ended_at IS NULL)),
                CHECK ((ended_at IS NULL) = (closed_by IS NULL)),
                CHECK (ended_at IS NULL OR ended_at > started_at),
                CHECK ((load_shed_w = 0) = (tiers_shed = 0))
            )
            """,
    "CREATE INDEX islanding_events_zone_idx" " ON islanding_events(zone_id, status, started_at)",
)
