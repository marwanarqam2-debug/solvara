"""Schema migrations (versions 34-36).

Round 96 split this >500-line module: version 34 stay
here, version 35, version 36 moved verbatim to smaller range modules,
and this module concatenates them in the original version
order under the existing name, so the registry schema.py
builds is byte-for-byte the same sequence of statements.
"""

from __future__ import annotations

from solvara.migrations_recent_35 import RECENT_35_MIGRATIONS
from solvara.migrations_recent_36 import RECENT_36_MIGRATIONS

_RECENT_34_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        34,
        (
            """
            CREATE TABLE noise_receptors (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('dwelling','school','hospital','office','other')),
                name TEXT NOT NULL,
                distance_m INTEGER NOT NULL CHECK (distance_m > 0),
                bearing_tenths INTEGER NOT NULL
                    CHECK (bearing_tenths BETWEEN 0 AND 3599),
                households INTEGER NOT NULL CHECK (households > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('active','unoccupied','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX noise_receptors_site_idx" " ON noise_receptors(site_id, status, kind)",
            "CREATE INDEX noise_receptors_asset_idx" " ON noise_receptors(asset_id, status)",
            """
            CREATE TABLE noise_limits (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                receptor_id INTEGER NOT NULL REFERENCES noise_receptors(id),
                period TEXT NOT NULL CHECK (period IN
                    ('day','evening','night')),
                limit_tenths INTEGER NOT NULL
                    CHECK (limit_tenths BETWEEN 200 AND 900),
                background_tenths INTEGER
                    CHECK (background_tenths BETWEEN 0 AND 900),
                tonal_penalty_tenths INTEGER NOT NULL DEFAULT 0
                    CHECK (tonal_penalty_tenths BETWEEN 0 AND 100),
                effective_from TEXT NOT NULL,
                effective_to TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','superseded','expired')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (effective_to IS NULL OR effective_to > effective_from),
                CHECK ((status = 'draft') = (approved_by IS NULL)),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL))
            )
            """,
            "CREATE INDEX noise_limits_receptor_idx"
            " ON noise_limits(receptor_id, period, status, effective_from)",
            """
            CREATE TABLE noise_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                receptor_id INTEGER NOT NULL REFERENCES noise_receptors(id),
                limit_id INTEGER NOT NULL REFERENCES noise_limits(id),
                measured_at TEXT NOT NULL,
                period TEXT NOT NULL CHECK (period IN
                    ('day','evening','night')),
                measured_tenths INTEGER
                    CHECK (measured_tenths BETWEEN 0 AND 1200),
                modelled_tenths INTEGER
                    CHECK (modelled_tenths BETWEEN 0 AND 1200),
                limit_tenths INTEGER NOT NULL
                    CHECK (limit_tenths BETWEEN 200 AND 900),
                penalty_tenths INTEGER NOT NULL DEFAULT 0
                    CHECK (penalty_tenths BETWEEN 0 AND 100),
                wind_speed_milli INTEGER
                    CHECK (wind_speed_milli >= 0),
                wind_bearing_tenths INTEGER
                    CHECK (wind_bearing_tenths BETWEEN 0 AND 3599),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','validated','invalidated')),
                exceedance_status TEXT NOT NULL CHECK (exceedance_status IN
                    ('compliant','open','acknowledged','mitigated',
                     'closed','waived')),
                created_by TEXT NOT NULL,
                validated_by TEXT,
                validated_on TEXT,
                exceedance_by TEXT,
                exceedance_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (measured_tenths IS NOT NULL
                    OR modelled_tenths IS NOT NULL),
                CHECK ((status = 'recorded') = (validated_by IS NULL)),
                CHECK ((validated_by IS NULL) = (validated_on IS NULL)),
                CHECK (validated_on IS NULL
                    OR validated_on >= substr(measured_at, 1, 10)),
                CHECK ((exceedance_status IN ('compliant','open'))
                    = (exceedance_by IS NULL)),
                CHECK ((exceedance_by IS NULL) = (exceedance_on IS NULL))
            )
            """,
            "CREATE INDEX noise_readings_receptor_idx"
            " ON noise_readings(receptor_id, measured_at, status)",
            "CREATE INDEX noise_readings_exceedance_idx"
            " ON noise_readings(exceedance_status, period, measured_at)",
            """
            CREATE TABLE flicker_calendars (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                receptor_id INTEGER NOT NULL REFERENCES noise_receptors(id),
                year INTEGER NOT NULL CHECK (year BETWEEN 1990 AND 2100),
                annual_budget_minutes INTEGER NOT NULL
                    CHECK (annual_budget_minutes > 0),
                daily_cap_minutes INTEGER NOT NULL
                    CHECK (daily_cap_minutes BETWEEN 1 AND 1440),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','superseded','closed')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (daily_cap_minutes <= annual_budget_minutes),
                CHECK ((status = 'draft') = (approved_by IS NULL)),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL))
            )
            """,
            "CREATE INDEX flicker_calendars_receptor_idx"
            " ON flicker_calendars(receptor_id, year, status)",
            """
            CREATE TABLE flicker_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                calendar_id INTEGER NOT NULL REFERENCES flicker_calendars(id),
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('predicted','confirmed','occurred','cancelled')),
                actual_minutes INTEGER CHECK (actual_minutes >= 0),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((status = 'occurred') = (actual_minutes IS NOT NULL))
            )
            """,
            "CREATE INDEX flicker_events_calendar_idx"
            " ON flicker_events(calendar_id, starts_at, status)",
            "CREATE INDEX flicker_events_asset_idx"
            " ON flicker_events(asset_id, starts_at, status)",
            """
            CREATE TABLE flicker_curtailments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                event_id INTEGER NOT NULL REFERENCES flicker_events(id),
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','approved','executed','cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK (status != 'scheduled' OR approved_by IS NULL),
                CHECK (status NOT IN ('approved','executed')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL))
            )
            """,
            "CREATE INDEX flicker_curtailments_event_idx"
            " ON flicker_curtailments(event_id, status, starts_at)",
            """
            CREATE TABLE noise_complaints (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                receptor_id INTEGER NOT NULL REFERENCES noise_receptors(id),
                received_on TEXT NOT NULL,
                complainant TEXT NOT NULL,
                channel TEXT NOT NULL CHECK (channel IN
                    ('phone','email','letter','portal','in_person')),
                category TEXT NOT NULL CHECK (category IN
                    ('noise','flicker','both','other')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                description TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('received','acknowledged','investigating','resolved',
                     'closed','rejected')),
                ack_due_on TEXT NOT NULL,
                resolve_due_on TEXT NOT NULL,
                acknowledged_by TEXT,
                acknowledged_on TEXT,
                investigated_by TEXT,
                findings TEXT NOT NULL DEFAULT '',
                resolved_by TEXT,
                resolved_on TEXT,
                closed_by TEXT,
                closed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ack_due_on >= received_on),
                CHECK (resolve_due_on >= ack_due_on),
                CHECK ((acknowledged_by IS NULL)
                    = (acknowledged_on IS NULL)),
                CHECK (acknowledged_on IS NULL
                    OR acknowledged_on >= received_on),
                CHECK ((status IN ('resolved','closed'))
                    = (resolved_by IS NOT NULL)),
                CHECK ((resolved_by IS NULL) = (resolved_on IS NULL)),
                CHECK (resolved_on IS NULL OR resolved_on >= received_on),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK (closed_on IS NULL OR closed_on >= resolved_on)
            )
            """,
            "CREATE INDEX noise_complaints_receptor_idx"
            " ON noise_complaints(receptor_id, status, received_on)",
            "CREATE INDEX noise_complaints_sla_idx" " ON noise_complaints(status, resolve_due_on)",
            """
            CREATE TABLE mitigation_actions (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                receptor_id INTEGER NOT NULL REFERENCES noise_receptors(id),
                complaint_id INTEGER REFERENCES noise_complaints(id),
                reading_id INTEGER REFERENCES noise_readings(id),
                action_type TEXT NOT NULL CHECK (action_type IN
                    ('noise_curtailment','night_shutdown','barrier',
                     'insulation','maintenance','vegetation',
                     'flicker_curtailment','other')),
                description TEXT NOT NULL,
                planned_on TEXT NOT NULL,
                due_on TEXT NOT NULL,
                cost_cents INTEGER NOT NULL DEFAULT 0
                    CHECK (cost_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','verified',
                     'cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (due_on >= planned_on),
                CHECK ((status IN ('completed','verified'))
                    = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK (completed_on IS NULL OR completed_on >= planned_on),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK (verified_on IS NULL OR verified_on >= completed_on)
            )
            """,
            "CREATE INDEX mitigation_actions_receptor_idx"
            " ON mitigation_actions(receptor_id, status, due_on)",
            "CREATE INDEX mitigation_actions_complaint_idx"
            " ON mitigation_actions(complaint_id, status)",
            "CREATE INDEX mitigation_actions_reading_idx"
            " ON mitigation_actions(reading_id, status)",
        ),
    ),
)

RECENT_34_36_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _RECENT_34_MIGRATIONS + RECENT_35_MIGRATIONS + RECENT_36_MIGRATIONS
)
