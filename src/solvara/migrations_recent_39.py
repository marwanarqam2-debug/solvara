"""Schema migrations (version 39), split from ``migrations_recent_37_39``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_recent_37_39`` module without editing a statement;
``migrations_recent_37_39`` concatenates them back in version order.
"""

from __future__ import annotations

RECENT_39_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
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
            "CREATE INDEX marine_transfers_vessel_idx"
            " ON marine_transfers(vessel_id, status, scheduled_at)",
            "CREATE INDEX marine_transfers_person_idx" " ON marine_transfers(person_name, status)",
            """
            CREATE TABLE marine_port_calls (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                vessel_id INTEGER NOT NULL REFERENCES marine_vessels(id),
                port_name TEXT NOT NULL,
                berth TEXT NOT NULL,
                purpose TEXT NOT NULL CHECK (purpose IN
                    ('crew_change','fuel','cargo','maintenance',
                     'shelter','inspection')),
                eta_at TEXT NOT NULL,
                etd_at TEXT NOT NULL,
                cargo_on_kg INTEGER NOT NULL CHECK (cargo_on_kg >= 0),
                cargo_off_kg INTEGER NOT NULL CHECK (cargo_off_kg >= 0),
                fuel_bunkered_milli_l INTEGER NOT NULL
                    CHECK (fuel_bunkered_milli_l >= 0),
                waste_off_kg INTEGER NOT NULL CHECK (waste_off_kg >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','berthed','departed','cancelled')),
                created_by TEXT NOT NULL,
                berthed_at TEXT,
                departed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (etd_at > eta_at),
                CHECK (status NOT IN ('berthed','departed')
                    OR berthed_at IS NOT NULL),
                CHECK (status NOT IN ('scheduled','cancelled')
                    OR berthed_at IS NULL),
                CHECK ((status = 'departed')
                    = (departed_at IS NOT NULL)),
                CHECK (berthed_at IS NULL OR berthed_at >= eta_at),
                CHECK (departed_at IS NULL
                    OR departed_at >= berthed_at),
                CHECK (purpose != 'fuel'
                    OR fuel_bunkered_milli_l > 0),
                CHECK (purpose != 'cargo'
                    OR cargo_on_kg + cargo_off_kg > 0)
            )
            """,
            "CREATE INDEX marine_port_calls_vessel_idx"
            " ON marine_port_calls(vessel_id, status, eta_at)",
            """
            CREATE TABLE marine_permits (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                vessel_id INTEGER REFERENCES marine_vessels(id),
                permit_kind TEXT NOT NULL CHECK (permit_kind IN
                    ('marine_operations','diving','lifting',
                     'cable_work','exclusion_zone','helicopter_ops')),
                authority TEXT NOT NULL,
                reference TEXT NOT NULL,
                valid_from TEXT NOT NULL,
                valid_to TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','revoked')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (valid_to > valid_from),
                CHECK (permit_kind NOT IN
                        ('diving','lifting','helicopter_ops')
                    OR vessel_id IS NOT NULL),
                CHECK (status != 'draft' OR approved_by IS NULL),
                CHECK (status NOT IN ('active','suspended','expired')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (approved_on IS NULL
                    OR approved_on <= valid_to)
            )
            """,
            "CREATE INDEX marine_permits_site_idx"
            " ON marine_permits(site_id, status, valid_from)",
            """
            CREATE TABLE marine_incidents (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                vessel_id INTEGER NOT NULL REFERENCES marine_vessels(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                incident_kind TEXT NOT NULL CHECK (incident_kind IN
                    ('collision','grounding','person_overboard',
                     'medical','fire','pollution','near_miss',
                     'equipment_failure')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                occurred_at TEXT NOT NULL,
                description TEXT NOT NULL,
                persons_involved INTEGER NOT NULL
                    CHECK (persons_involved >= 0),
                lost_time_milli_hours INTEGER NOT NULL
                    CHECK (lost_time_milli_hours >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('reported','investigating','root_cause','closed')),
                root_cause TEXT NOT NULL DEFAULT '',
                corrective_action TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (incident_kind != 'person_overboard'
                    OR persons_involved >= 1),
                CHECK (incident_kind != 'near_miss'
                    OR lost_time_milli_hours = 0),
                CHECK (status NOT IN ('root_cause','closed')
                    OR root_cause != ''),
                CHECK (status != 'closed'
                    OR corrective_action != ''),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL))
            )
            """,
            "CREATE INDEX marine_incidents_vessel_idx"
            " ON marine_incidents(vessel_id, status, occurred_at)",
            """
            CREATE TABLE marine_fuel_logs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                vessel_id INTEGER NOT NULL REFERENCES marine_vessels(id),
                recorded_on TEXT NOT NULL,
                fuel_kind TEXT NOT NULL CHECK (fuel_kind IN
                    ('marine_diesel','hvo','methanol','lng')),
                quantity_milli_l INTEGER NOT NULL
                    CHECK (quantity_milli_l > 0),
                distance_milli_nm INTEGER NOT NULL
                    CHECK (distance_milli_nm >= 0),
                operating_milli_hours INTEGER NOT NULL
                    CHECK (operating_milli_hours > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK (verified_on IS NULL
                    OR verified_on >= recorded_on)
            )
            """,
            "CREATE INDEX marine_fuel_logs_vessel_idx"
            " ON marine_fuel_logs(vessel_id, status, recorded_on)",
        ),
    ),
)
