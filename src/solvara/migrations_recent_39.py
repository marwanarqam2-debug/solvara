"""Schema migrations (version 39), split from ``migrations_recent_37_39``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_recent_37_39`` module without editing a statement;
``migrations_recent_37_39`` concatenates them back in version order.
"""

from __future__ import annotations

from solvara.migrations_recent_39b import RECENT_39_B_STATEMENTS

_RECENT_39_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        39,
        (
            """
            CREATE TABLE marine_vessels (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                vessel_kind TEXT NOT NULL CHECK (vessel_kind IN
                    ('ctv','sov','jackup','guard','supply')),
                operator TEXT NOT NULL,
                pob_capacity INTEGER NOT NULL CHECK (pob_capacity > 0),
                deck_area_milli_m2 INTEGER NOT NULL
                    CHECK (deck_area_milli_m2 >= 0),
                crane_capacity_kg INTEGER NOT NULL
                    CHECK (crane_capacity_kg >= 0),
                max_wave_milli_m INTEGER NOT NULL
                    CHECK (max_wave_milli_m > 0),
                max_wind_tenths_ms INTEGER NOT NULL
                    CHECK (max_wind_tenths_ms > 0),
                min_visibility_milli_km INTEGER NOT NULL
                    CHECK (min_visibility_milli_km >= 0),
                fuel_capacity_milli_l INTEGER NOT NULL
                    CHECK (fuel_capacity_milli_l > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','maintenance','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (vessel_kind != 'ctv' OR pob_capacity <= 60),
                CHECK (vessel_kind NOT IN ('jackup','supply')
                    OR crane_capacity_kg > 0)
            )
            """,
            "CREATE INDEX marine_vessels_site_idx"
            " ON marine_vessels(site_id, status, vessel_kind)",
            """
            CREATE TABLE marine_charters (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                vessel_id INTEGER NOT NULL REFERENCES marine_vessels(id),
                charterer TEXT NOT NULL,
                charter_kind TEXT NOT NULL CHECK (charter_kind IN
                    ('time','voyage','bareboat')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                day_rate_cents INTEGER NOT NULL CHECK (day_rate_cents > 0),
                offhire_rate_cents INTEGER NOT NULL
                    CHECK (offhire_rate_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','completed',
                     'settled','terminated')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                completed_on TEXT,
                offhire_days INTEGER
                    CHECK (offhire_days IS NULL OR offhire_days >= 0),
                settled_by TEXT,
                settled_on TEXT,
                settled_amount_cents INTEGER
                    CHECK (settled_amount_cents IS NULL
                        OR settled_amount_cents >= 0),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK (offhire_rate_cents <= day_rate_cents),
                CHECK (status != 'draft' OR approved_by IS NULL),
                CHECK (status NOT IN
                        ('active','suspended','completed','settled')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('completed','settled')
                    OR completed_on IS NOT NULL),
                CHECK ((completed_on IS NULL) = (offhire_days IS NULL)),
                CHECK (completed_on IS NULL OR completed_on >= starts_on),
                CHECK ((status = 'settled') = (settled_by IS NOT NULL)),
                CHECK ((settled_by IS NULL) = (settled_on IS NULL)),
                CHECK ((settled_by IS NULL)
                    = (settled_amount_cents IS NULL)),
                CHECK (settled_on IS NULL OR settled_on >= completed_on)
            )
            """,
            "CREATE INDEX marine_charters_vessel_idx"
            " ON marine_charters(vessel_id, status, starts_on)",
            """
            CREATE TABLE marine_weather_windows (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                vessel_id INTEGER REFERENCES marine_vessels(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                forecast_wave_milli_m INTEGER NOT NULL
                    CHECK (forecast_wave_milli_m >= 0),
                forecast_wind_tenths_ms INTEGER NOT NULL
                    CHECK (forecast_wind_tenths_ms >= 0),
                forecast_visibility_milli_km INTEGER NOT NULL
                    CHECK (forecast_visibility_milli_km >= 0),
                limit_wave_milli_m INTEGER NOT NULL
                    CHECK (limit_wave_milli_m > 0),
                limit_wind_tenths_ms INTEGER NOT NULL
                    CHECK (limit_wind_tenths_ms > 0),
                limit_visibility_milli_km INTEGER NOT NULL
                    CHECK (limit_visibility_milli_km >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('proposed','go','no_go','cancelled')),
                decision_reason TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK (status NOT IN ('go','no_go')
                    OR decided_by IS NOT NULL),
                CHECK (status != 'proposed' OR decided_by IS NULL),
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (status != 'no_go' OR decision_reason != ''),
                CHECK (status != 'go'
                    OR (forecast_wave_milli_m <= limit_wave_milli_m
                        AND forecast_wind_tenths_ms
                            <= limit_wind_tenths_ms
                        AND forecast_visibility_milli_km
                            >= limit_visibility_milli_km))
            )
            """,
            "CREATE INDEX marine_weather_windows_site_idx"
            " ON marine_weather_windows(site_id, status, starts_at)",
            """
            CREATE TABLE marine_transfers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                vessel_id INTEGER NOT NULL REFERENCES marine_vessels(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER REFERENCES assets(id),
                window_id INTEGER
                    REFERENCES marine_weather_windows(id),
                person_name TEXT NOT NULL,
                person_role TEXT NOT NULL CHECK (person_role IN
                    ('technician','supervisor','medic','visitor','crew')),
                direction TEXT NOT NULL CHECK (direction IN
                    ('embark','disembark')),
                method TEXT NOT NULL CHECK (method IN
                    ('boat_landing','gangway','helicopter','crane')),
                scheduled_at TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','boarded','completed',
                     'cancelled','aborted')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL)
                    = (completed_at IS NULL)),
                CHECK (completed_at IS NULL
                    OR completed_at >= scheduled_at)
            )
            """,
            *RECENT_39_B_STATEMENTS,
        ),
    ),
)

RECENT_39_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = _RECENT_39_MIGRATIONS
