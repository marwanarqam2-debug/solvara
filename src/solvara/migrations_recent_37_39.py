"""Schema migrations (versions 37-39).

Round 96 split this >500-line module: versions 37-38 stay
here, version 39 moved verbatim to smaller range modules,
and this module concatenates them in the original version
order under the existing name, so the registry schema.py
builds is byte-for-byte the same sequence of statements.
"""

from __future__ import annotations

from solvara.migrations_recent_38 import RECENT_38_MIGRATIONS
from solvara.migrations_recent_39 import RECENT_39_MIGRATIONS

_RECENT_37_38_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        37,
        (
            """
            CREATE TABLE ldes_units (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('thermal','compressed_air','gravity','liquid_air',
                     'pumped_hydro','other')),
                medium TEXT NOT NULL CHECK (medium IN
                    ('molten_salt','steam','rock','compressed_air',
                     'liquid_air','water','raised_mass','other')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','commissioning','operating','maintenance',
                     'suspended','retired')),
                charge_power_w INTEGER NOT NULL CHECK (charge_power_w > 0),
                discharge_power_w INTEGER NOT NULL
                    CHECK (discharge_power_w > 0),
                nameplate_capacity_wh INTEGER NOT NULL
                    CHECK (nameplate_capacity_wh > 0),
                current_capacity_wh INTEGER NOT NULL
                    CHECK (current_capacity_wh > 0),
                stored_wh INTEGER NOT NULL CHECK (stored_wh >= 0),
                min_soc_bp INTEGER NOT NULL
                    CHECK (min_soc_bp BETWEEN 0 AND 9999),
                max_soc_bp INTEGER NOT NULL
                    CHECK (max_soc_bp BETWEEN 1 AND 10000),
                charge_efficiency_bp INTEGER NOT NULL
                    CHECK (charge_efficiency_bp BETWEEN 1 AND 10000),
                discharge_efficiency_bp INTEGER NOT NULL
                    CHECK (discharge_efficiency_bp BETWEEN 1 AND 10000),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (current_capacity_wh <= nameplate_capacity_wh),
                CHECK (stored_wh <= current_capacity_wh),
                CHECK (min_soc_bp < max_soc_bp),
                CHECK (stored_wh * 10000
                    >= min_soc_bp * current_capacity_wh),
                CHECK (stored_wh * 10000
                    <= max_soc_bp * current_capacity_wh)
            )
            """,
            "CREATE INDEX ldes_units_site_idx" " ON ldes_units(site_id, status, kind)",
            """
            CREATE TABLE ldes_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ldes_units(id),
                counterparty TEXT NOT NULL,
                contracted_power_w INTEGER NOT NULL
                    CHECK (contracted_power_w > 0),
                contracted_capacity_wh INTEGER NOT NULL
                    CHECK (contracted_capacity_wh > 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                monthly_fee_cents INTEGER NOT NULL
                    CHECK (monthly_fee_cents >= 0),
                availability_target_bp INTEGER NOT NULL
                    CHECK (availability_target_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK (status != 'draft' OR approved_by IS NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL))
            )
            """,
            "CREATE INDEX ldes_contracts_unit_idx" " ON ldes_contracts(unit_id, status, starts_on)",
            """
            CREATE TABLE ldes_cycles (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ldes_units(id),
                direction TEXT NOT NULL
                    CHECK (direction IN ('charge','discharge')),
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','active','completed','cancelled','failed')),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                planned_power_w INTEGER NOT NULL
                    CHECK (planned_power_w > 0),
                planned_energy_wh INTEGER NOT NULL
                    CHECK (planned_energy_wh > 0),
                planned_stored_delta_wh INTEGER NOT NULL
                    CHECK (planned_stored_delta_wh != 0),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 1 AND 10000),
                soc_before_bp INTEGER NOT NULL
                    CHECK (soc_before_bp BETWEEN 0 AND 10000),
                projected_soc_bp INTEGER NOT NULL
                    CHECK (projected_soc_bp BETWEEN 0 AND 10000),
                realised_energy_wh INTEGER
                    CHECK (realised_energy_wh >= 0),
                realised_stored_delta_wh INTEGER,
                final_soc_bp INTEGER
                    CHECK (final_soc_bp BETWEEN 0 AND 10000),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((direction = 'charge')
                    = (planned_stored_delta_wh > 0)),
                CHECK (realised_stored_delta_wh IS NULL
                    OR realised_stored_delta_wh = 0
                    OR (direction = 'charge')
                        = (realised_stored_delta_wh > 0)),
                CHECK ((status = 'completed')
                    = (realised_energy_wh IS NOT NULL)),
                CHECK ((status IN ('completed','cancelled','failed'))
                    = (closed_by IS NOT NULL)),
                CHECK ((closed_by IS NULL) = (closed_at IS NULL)),
                CHECK ((status = 'completed') = (final_soc_bp IS NOT NULL))
            )
            """,
            "CREATE INDEX ldes_cycles_unit_idx" " ON ldes_cycles(unit_id, status, starts_at)",
            """
            CREATE TABLE ldes_dispatches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ldes_units(id),
                contract_id INTEGER REFERENCES ldes_contracts(id),
                cycle_id INTEGER UNIQUE REFERENCES ldes_cycles(id),
                direction TEXT NOT NULL
                    CHECK (direction IN ('charge','discharge')),
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','dispatched','completed','cancelled',
                     'failed')),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                scheduled_power_w INTEGER NOT NULL
                    CHECK (scheduled_power_w > 0),
                scheduled_energy_wh INTEGER NOT NULL
                    CHECK (scheduled_energy_wh > 0),
                price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kwh >= 0),
                realised_energy_wh INTEGER
                    CHECK (realised_energy_wh >= 0),
                settled_milli_cents INTEGER,
                deviation_note TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                dispatched_by TEXT,
                dispatched_at TEXT,
                closed_by TEXT,
                closed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((status IN ('dispatched','completed','failed'))
                    = (dispatched_by IS NOT NULL)),
                CHECK ((dispatched_by IS NULL)
                    = (dispatched_at IS NULL)),
                CHECK ((status = 'completed')
                    = (realised_energy_wh IS NOT NULL)),
                CHECK ((status = 'completed')
                    = (settled_milli_cents IS NOT NULL)),
                CHECK ((status IN ('completed','cancelled','failed'))
                    = (closed_by IS NOT NULL)),
                CHECK ((closed_by IS NULL) = (closed_at IS NULL)),
                CHECK (cycle_id IS NULL OR status = 'completed')
            )
            """,
            "CREATE INDEX ldes_dispatches_unit_idx"
            " ON ldes_dispatches(unit_id, status, starts_at)",
            """
            CREATE TABLE ldes_augmentations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ldes_units(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('augmentation','refurbishment','capacity_test',
                     'degradation_assessment')),
                scheduled_on TEXT NOT NULL,
                completed_on TEXT,
                capacity_before_wh INTEGER
                    CHECK (capacity_before_wh > 0),
                capacity_after_wh INTEGER
                    CHECK (capacity_after_wh > 0),
                cost_cents INTEGER NOT NULL CHECK (cost_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','approved','in_progress','completed',
                     'cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                completed_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status != 'planned' OR approved_by IS NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL)
                    = (completed_on IS NULL)),
                CHECK ((status = 'completed')
                    = (capacity_after_wh IS NOT NULL)),
                CHECK ((status = 'completed')
                    = (capacity_before_wh IS NOT NULL)),
                CHECK (completed_on IS NULL
                    OR completed_on >= scheduled_on)
            )
            """,
            "CREATE INDEX ldes_augmentations_unit_idx"
            " ON ldes_augmentations(unit_id, status, scheduled_on)",
            """
            CREATE TABLE ldes_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ldes_units(id),
                read_at TEXT NOT NULL,
                measured_stored_wh INTEGER NOT NULL
                    CHECK (measured_stored_wh >= 0),
                book_stored_wh INTEGER NOT NULL
                    CHECK (book_stored_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL)
                    = (verified_at IS NULL))
            )
            """,
            "CREATE INDEX ldes_readings_unit_idx" " ON ldes_readings(unit_id, status, read_at)",
        ),
    ),
)

RECENT_37_39_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _RECENT_37_38_MIGRATIONS + RECENT_38_MIGRATIONS + RECENT_39_MIGRATIONS
)
