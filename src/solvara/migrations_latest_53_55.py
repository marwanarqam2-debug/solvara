"""Schema migrations (versions 53-55).

Round 96 split this >500-line module: version 53 stay
here, version 54, version 55 moved verbatim to smaller range modules,
and this module concatenates them in the original version
order under the existing name, so the registry schema.py
builds is byte-for-byte the same sequence of statements.
"""

from __future__ import annotations

from solvara.migrations_latest_54 import LATEST_54_MIGRATIONS
from solvara.migrations_latest_55 import LATEST_55_MIGRATIONS

_LATEST_53_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        53,
        (
            """
            CREATE TABLE smr_modules (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                technology TEXT NOT NULL CHECK (technology IN
                    ('pwr','bwr','msr','htgr','sfr','lfr')),
                thermal_power_w INTEGER NOT NULL CHECK (thermal_power_w > 0),
                electric_power_w INTEGER NOT NULL CHECK (electric_power_w > 0),
                design_life_years INTEGER NOT NULL
                    CHECK (design_life_years BETWEEN 1 AND 100),
                refuel_interval_days INTEGER NOT NULL
                    CHECK (refuel_interval_days > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','commissioning','operating','shutdown',
                     'retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (electric_power_w <= thermal_power_w)
            )
            """,
            "CREATE INDEX smr_modules_idx ON smr_modules(site_id, status)",
            """
            CREATE TABLE smr_licences (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('operating','fuel_handling','waste_storage',
                     'decommissioning')),
                regulator TEXT NOT NULL,
                issued_on TEXT NOT NULL,
                expires_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','revoked')),
                approved_by TEXT,
                approved_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (expires_on > issued_on),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (approved_on IS NULL OR
                    (approved_on >= issued_on AND approved_on <= expires_on))
            )
            """,
            "CREATE INDEX smr_licences_idx" " ON smr_licences(module_id, kind, status, expires_on)",
            """
            CREATE TABLE smr_cores (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                cycle_number INTEGER NOT NULL CHECK (cycle_number > 0),
                target_burnup_mwd_per_tonne INTEGER NOT NULL
                    CHECK (target_burnup_mwd_per_tonne > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','loaded','operating','discharged')),
                loaded_on TEXT,
                discharged_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'planned') = (loaded_on IS NULL)),
                CHECK ((status = 'discharged') = (discharged_on IS NOT NULL)),
                CHECK (discharged_on IS NULL OR discharged_on >= loaded_on)
            )
            """,
            "CREATE INDEX smr_cores_idx ON smr_cores(module_id, status)",
            "CREATE UNIQUE INDEX smr_cores_cycle_idx" " ON smr_cores(module_id, cycle_number)",
            """
            CREATE TABLE smr_waste_casks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('dry_storage','transport')),
                capacity_assemblies INTEGER NOT NULL
                    CHECK (capacity_assemblies > 0),
                heat_limit_w INTEGER NOT NULL CHECK (heat_limit_w > 0),
                destination TEXT NOT NULL DEFAULT '',
                sealed_by TEXT,
                sealed_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','loading','sealed','stored','shipped',
                     'disposed')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((sealed_by IS NULL) = (sealed_on IS NULL))
            )
            """,
            "CREATE INDEX smr_waste_casks_idx" " ON smr_waste_casks(module_id, status)",
            """
            CREATE TABLE smr_fuel_assemblies (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                core_id INTEGER REFERENCES smr_cores(id),
                cask_id INTEGER REFERENCES smr_waste_casks(id),
                enrichment_bp INTEGER NOT NULL
                    CHECK (enrichment_bp BETWEEN 1 AND 2000),
                heavy_metal_grams INTEGER NOT NULL
                    CHECK (heavy_metal_grams > 0),
                decay_heat_w INTEGER NOT NULL CHECK (decay_heat_w >= 0),
                burnup_mwd_per_tonne INTEGER NOT NULL
                    CHECK (burnup_mwd_per_tonne >= 0),
                position TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK (status IN
                    ('fresh','in_core','spent','in_cask','disposed')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status != 'in_core' OR core_id IS NOT NULL),
                CHECK (status != 'in_cask' OR cask_id IS NOT NULL)
            )
            """,
            "CREATE INDEX smr_fuel_assemblies_idx" " ON smr_fuel_assemblies(module_id, status)",
            "CREATE UNIQUE INDEX smr_fuel_position_idx"
            " ON smr_fuel_assemblies(core_id, position)"
            " WHERE status = 'in_core' AND position != ''",
            """
            CREATE TABLE smr_outages (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('refuelling','maintenance','forced','regulatory')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                actual_ends_on TEXT,
                approved_by TEXT,
                approved_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','approved','in_progress','completed',
                     'cancelled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (actual_ends_on IS NULL OR actual_ends_on >= starts_on)
            )
            """,
            "CREATE INDEX smr_outages_idx" " ON smr_outages(module_id, status, starts_on)",
            """
            CREATE TABLE smr_safety_tests (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                system TEXT NOT NULL CHECK (system IN
                    ('reactor_trip','containment','emergency_cooling',
                     'diesel_generator','ventilation','fire_protection')),
                criterion TEXT NOT NULL,
                interval_days INTEGER NOT NULL
                    CHECK (interval_days BETWEEN 1 AND 3660),
                due_on TEXT NOT NULL,
                performed_by TEXT,
                performed_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','passed','failed','cancelled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((performed_by IS NULL) = (performed_on IS NULL)),
                CHECK ((status IN ('passed','failed'))
                    = (performed_by IS NOT NULL))
            )
            """,
            "CREATE INDEX smr_safety_tests_idx" " ON smr_safety_tests(module_id, status, due_on)",
            """
            CREATE TABLE smr_radiation_monitors (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('area','stack','liquid_effluent','groundwater')),
                limit_micro_sv_per_hour INTEGER NOT NULL
                    CHECK (limit_micro_sv_per_hour > 0),
                sampling_interval_days INTEGER NOT NULL
                    CHECK (sampling_interval_days BETWEEN 1 AND 366),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX smr_radiation_monitors_idx"
            " ON smr_radiation_monitors(module_id, status)",
            """
            CREATE TABLE smr_radiation_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                monitor_id INTEGER NOT NULL
                    REFERENCES smr_radiation_monitors(id),
                read_on TEXT NOT NULL,
                dose_rate_micro_sv_per_hour INTEGER NOT NULL
                    CHECK (dose_rate_micro_sv_per_hour >= 0),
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
                CHECK (verified_on IS NULL OR verified_on >= read_on)
            )
            """,
            "CREATE INDEX smr_radiation_readings_idx"
            " ON smr_radiation_readings(monitor_id, status, read_on)",
            "CREATE UNIQUE INDEX smr_radiation_readings_day_idx"
            " ON smr_radiation_readings(monitor_id, read_on)"
            " WHERE status != 'void'",
            """
            CREATE TABLE smr_operator_shifts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                operator TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN
                    ('senior_operator','reactor_operator',
                     'shift_technical_advisor')),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                licence_expires_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','completed','cancelled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at)
            )
            """,
            "CREATE INDEX smr_operator_shifts_idx"
            " ON smr_operator_shifts(module_id, status, starts_at)",
            """
            CREATE TABLE smr_generation_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES smr_modules(id),
                period_on TEXT NOT NULL,
                generated_wh INTEGER NOT NULL CHECK (generated_wh >= 0),
                exported_wh INTEGER NOT NULL CHECK (exported_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                confirmed_by TEXT,
                confirmed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (exported_wh <= generated_wh),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_on)
            )
            """,
            "CREATE INDEX smr_generation_records_idx"
            " ON smr_generation_records(module_id, status, period_on)",
            "CREATE UNIQUE INDEX smr_generation_records_day_idx"
            " ON smr_generation_records(module_id, period_on)",
        ),
    ),
)

LATEST_53_55_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _LATEST_53_MIGRATIONS + LATEST_54_MIGRATIONS + LATEST_55_MIGRATIONS
)
