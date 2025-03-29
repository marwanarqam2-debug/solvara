"""Latest schema migrations (versions 51+), split from migrations_recent.

Append-only; schema.py concatenates early, mid, late, later, final,
recent and latest tuples in version order and contiguity is checked
on apply. New migrations are appended here, never edited in place.
"""

from __future__ import annotations

from solvara.migrations_latest_62_64 import LATEST_62_64_MIGRATIONS

from solvara.migrations_latest_59_61 import LATEST_59_61_MIGRATIONS

from solvara.migrations_latest_56_58 import LATEST_56_58_MIGRATIONS

from solvara.migrations_latest_53_55 import LATEST_53_55_MIGRATIONS

from solvara.migrations_latest_51_52 import LATEST_51_52_MIGRATIONS

LATEST_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    LATEST_62_64_MIGRATIONS
    + (
    LATEST_59_61_MIGRATIONS
    + (
    LATEST_56_58_MIGRATIONS
    + (
    LATEST_53_55_MIGRATIONS
    + (
    LATEST_51_52_MIGRATIONS
    + (
    (
        65,
        (
            """
            CREATE TABLE gf_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES gf_units(id),
                contract_id INTEGER REFERENCES gf_contracts(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('frequency_drop','frequency_rise','voltage_dip',
                     'islanding','test')),
                occurred_on TEXT NOT NULL,
                rocof_milli_hz_per_s INTEGER NOT NULL
                    CHECK (rocof_milli_hz_per_s >= 0),
                freq_deviation_milli_hz INTEGER NOT NULL
                    CHECK (freq_deviation_milli_hz >= 0),
                response_w INTEGER NOT NULL CHECK (response_w >= 0),
                response_ms INTEGER NOT NULL CHECK (response_ms >= 0),
                duration_s INTEGER NOT NULL CHECK (duration_s > 0),
                energy_wh INTEGER NOT NULL CHECK (energy_wh >= 0),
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
                CHECK (verified_on IS NULL OR verified_on >= occurred_on),
                CHECK (energy_wh * 3600 <= response_w * duration_s + 3600)
            )
            """,
            "CREATE INDEX gf_events_idx" " ON gf_events(unit_id, status, occurred_on)",
            """
            CREATE TABLE gf_settlements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL REFERENCES gf_contracts(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                available_minutes INTEGER NOT NULL
                    CHECK (available_minutes >= 0),
                period_minutes INTEGER NOT NULL CHECK (period_minutes > 0),
                delivered_wh INTEGER NOT NULL CHECK (delivered_wh >= 0),
                amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
                due_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','settled','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK (available_minutes <= period_minutes),
                CHECK (due_on >= period_end),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status IN ('confirmed','settled'))
                    = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_start)
            )
            """,
            "CREATE INDEX gf_settlements_idx"
            " ON gf_settlements(contract_id, status, period_start)",
        ),
    ),
    (
        66,
        (
            """
            CREATE TABLE decom_surveys (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                program_id INTEGER NOT NULL REFERENCES decom_programs(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('soil','water','vegetation','erosion','biodiversity',
                     'contamination','final')),
                surveyed_on TEXT NOT NULL,
                score_bp INTEGER NOT NULL
                    CHECK (score_bp BETWEEN 0 AND 10000),
                threshold_bp INTEGER NOT NULL
                    CHECK (threshold_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                       = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL
                       OR verified_on >= surveyed_on)
            )
            """,
            "CREATE INDEX decom_surveys_idx"
            " ON decom_surveys(program_id, status, kind, surveyed_on)",
        ),
    ),
    (
        67,
        (
            """
            CREATE TABLE dlr_lines (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                from_node TEXT NOT NULL,
                to_node TEXT NOT NULL,
                voltage_kv INTEGER NOT NULL
                    CHECK (voltage_kv BETWEEN 1 AND 1500),
                conductor TEXT NOT NULL CHECK (conductor IN
                    ('acsr','accc','htls','aaac','copper')),
                length_m INTEGER NOT NULL CHECK (length_m > 0),
                static_rating_w INTEGER NOT NULL
                    CHECK (static_rating_w > 0),
                emergency_rating_w INTEGER NOT NULL
                    CHECK (emergency_rating_w > 0),
                max_conductor_temp_tenths INTEGER NOT NULL
                    CHECK (max_conductor_temp_tenths
                           BETWEEN 500 AND 2500),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (emergency_rating_w >= static_rating_w),
                CHECK (from_node <> to_node)
            )
            """,
            "CREATE INDEX dlr_lines_idx" " ON dlr_lines(site_id, status)",
            """
            CREATE TABLE dlr_sensors (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL REFERENCES dlr_lines(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('weather_station','conductor_temperature',
                     'sag_tension','current','vibration','ice')),
                span_ref TEXT NOT NULL,
                installed_on TEXT NOT NULL,
                calibration_due_on TEXT NOT NULL,
                accuracy_bp INTEGER NOT NULL
                    CHECK (accuracy_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (calibration_due_on > installed_on)
            )
            """,
            "CREATE INDEX dlr_sensors_idx" " ON dlr_sensors(line_id, status, kind)",
            """
            CREATE TABLE dlr_assessments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL REFERENCES dlr_lines(id),
                assessed_on TEXT NOT NULL,
                ambient_temp_tenths INTEGER NOT NULL
                    CHECK (ambient_temp_tenths BETWEEN -600 AND 600),
                wind_speed_tenths INTEGER NOT NULL
                    CHECK (wind_speed_tenths BETWEEN 0 AND 600),
                solar_w_m2 INTEGER NOT NULL
                    CHECK (solar_w_m2 BETWEEN 0 AND 1500),
                conductor_temp_tenths INTEGER NOT NULL
                    CHECK (conductor_temp_tenths BETWEEN 0 AND 3000),
                dynamic_rating_w INTEGER NOT NULL
                    CHECK (dynamic_rating_w > 0),
                limiting_factor TEXT NOT NULL CHECK (limiting_factor IN
                    ('ambient_temperature','wind_cooling',
                     'solar_heating','conductor_limit',
                     'emergency_cap','static_floor')),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                       = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL
                       OR verified_on >= assessed_on)
            )
            """,
            "CREATE INDEX dlr_assessments_idx" " ON dlr_assessments(line_id, status, assessed_on)",
            """
            CREATE TABLE dlr_bookings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL REFERENCES dlr_lines(id),
                counterparty TEXT NOT NULL,
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                capacity_w INTEGER NOT NULL CHECK (capacity_w > 0),
                price_cents_per_kw INTEGER NOT NULL
                    CHECK (price_cents_per_kw >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','completed','cancelled')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK ((confirmed_by IS NULL)
                       = (confirmed_on IS NULL)),
                CHECK (status NOT IN ('confirmed','completed')
                       OR confirmed_by IS NOT NULL),
                CHECK (status <> 'draft' OR confirmed_by IS NULL),
                CHECK (confirmed_on IS NULL
                       OR confirmed_on >= starts_on)
            )
            """,
            "CREATE INDEX dlr_bookings_idx" " ON dlr_bookings(line_id, status, starts_on)",
        ),
    ),
    )
    )
    )
    )
    )
)
