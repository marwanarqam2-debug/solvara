"""Schema migrations (versions 61-61).

Split verbatim from ``migrations_latest_60_61`` so each module stays
small; the aggregator concatenates in version order and
the registry sequence is unchanged.
"""

from __future__ import annotations

LATEST_61_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        61,
        (
            """
            CREATE TABLE bf_enclosures (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                name TEXT NOT NULL,
                chemistry TEXT NOT NULL CHECK (chemistry IN
                    ('lfp','nmc','nca','lto','sodium_ion')),
                rack_count INTEGER NOT NULL CHECK (rack_count > 0),
                capacity_wh INTEGER NOT NULL CHECK (capacity_wh > 0),
                separation_milli_m INTEGER NOT NULL
                    CHECK (separation_milli_m >= 0),
                fire_rating_minutes INTEGER NOT NULL
                    CHECK (fire_rating_minutes BETWEEN 0 AND 240),
                commissioned_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX bf_enclosures_idx ON bf_enclosures(asset_id, status)",
            """
            CREATE TABLE bf_suppression (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                enclosure_id INTEGER NOT NULL REFERENCES bf_enclosures(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('clean_agent','aerosol','water_mist','co2',
                     'dry_chemical')),
                agent_grams INTEGER NOT NULL CHECK (agent_grams > 0),
                coverage_bp INTEGER NOT NULL
                    CHECK (coverage_bp BETWEEN 1 AND 10000),
                discharge_seconds INTEGER NOT NULL
                    CHECK (discharge_seconds > 0),
                installed_on TEXT NOT NULL,
                last_test_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (last_test_on >= installed_on)
            )
            """,
            "CREATE INDEX bf_suppression_idx" " ON bf_suppression(enclosure_id, kind, status)",
            """
            CREATE TABLE bf_thermal_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                enclosure_id INTEGER NOT NULL REFERENCES bf_enclosures(id),
                source TEXT NOT NULL CHECK (source IN
                    ('cell_sensor','bms','thermal_camera','gas_sensor',
                     'manual')),
                detected_on TEXT NOT NULL,
                rack_ref TEXT NOT NULL,
                peak_temp_tenths_c INTEGER NOT NULL
                    CHECK (peak_temp_tenths_c BETWEEN -400 AND 4000),
                rise_tenths_c_min INTEGER NOT NULL
                    CHECK (rise_tenths_c_min >= 0),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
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
                CHECK (verified_on IS NULL OR verified_on >= detected_on)
            )
            """,
            "CREATE INDEX bf_thermal_idx"
            " ON bf_thermal_events(enclosure_id, status, detected_on)",
            """
            CREATE TABLE bf_gas_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                enclosure_id INTEGER NOT NULL REFERENCES bf_enclosures(id),
                gas TEXT NOT NULL CHECK (gas IN
                    ('hydrogen','carbon_monoxide','hydrogen_fluoride',
                     'voc','methane')),
                sensor TEXT NOT NULL,
                sampled_on TEXT NOT NULL,
                concentration_ppm INTEGER NOT NULL
                    CHECK (concentration_ppm >= 0),
                threshold_ppm INTEGER NOT NULL CHECK (threshold_ppm > 0),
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
                CHECK (verified_on IS NULL OR verified_on >= sampled_on)
            )
            """,
            "CREATE INDEX bf_gas_idx" " ON bf_gas_readings(enclosure_id, gas, status, sampled_on)",
            """
            CREATE TABLE bf_drills (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                enclosure_id INTEGER NOT NULL REFERENCES bf_enclosures(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('evacuation','suppression','isolation','thermal')),
                scheduled_on TEXT NOT NULL,
                participants INTEGER NOT NULL CHECK (participants > 0),
                duration_minutes INTEGER NOT NULL
                    CHECK (duration_minutes > 0),
                evacuation_seconds INTEGER NOT NULL
                    CHECK (evacuation_seconds >= 0),
                outcome TEXT NOT NULL CHECK (outcome IN
                    ('pass','partial','fail')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed') = (completed_by IS NOT NULL)),
                CHECK (completed_on IS NULL
                    OR completed_on >= scheduled_on),
                CHECK (kind != 'evacuation' OR evacuation_seconds > 0)
            )
            """,
            "CREATE INDEX bf_drills_idx ON bf_drills(enclosure_id, status, scheduled_on)",
            """
            CREATE TABLE bf_incidents (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                enclosure_id INTEGER NOT NULL REFERENCES bf_enclosures(id),
                thermal_event_id INTEGER REFERENCES bf_thermal_events(id),
                occurred_on TEXT NOT NULL,
                cause TEXT NOT NULL CHECK (cause IN
                    ('cell_failure','cooling_failure','electrical',
                     'external','maintenance','unknown')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                damage_cents INTEGER NOT NULL CHECK (damage_cents >= 0),
                downtime_tenths_h INTEGER NOT NULL
                    CHECK (downtime_tenths_h >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('reported','investigating','closed')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK (closed_on IS NULL OR closed_on >= occurred_on)
            )
            """,
            "CREATE INDEX bf_incidents_idx" " ON bf_incidents(enclosure_id, status, occurred_on)",
            """
            CREATE TABLE bf_insurance_inspections (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                enclosure_id INTEGER NOT NULL REFERENCES bf_enclosures(id),
                insurer TEXT NOT NULL,
                inspected_on TEXT NOT NULL,
                score_bp INTEGER NOT NULL
                    CHECK (score_bp BETWEEN 0 AND 10000),
                findings_count INTEGER NOT NULL
                    CHECK (findings_count >= 0),
                critical_count INTEGER NOT NULL
                    CHECK (critical_count >= 0),
                premium_cents INTEGER NOT NULL CHECK (premium_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (critical_count <= findings_count),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= inspected_on)
            )
            """,
            "CREATE INDEX bf_insurance_idx"
            " ON bf_insurance_inspections(enclosure_id, status, inspected_on)",
        ),
    ),
)
