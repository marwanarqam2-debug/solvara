"""Schema migrations (versions 68-68).

Split verbatim from ``migrations_latest_65_67`` so each module stays
small; the aggregator concatenates in version order and
the registry sequence is unchanged.
"""

from __future__ import annotations

LATEST_68_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        68,
        (
            """
            CREATE TABLE gf_units (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                control_mode TEXT NOT NULL CHECK (control_mode IN
                    ('droop','virtual_synchronous_machine',
                     'virtual_oscillator','matching_control')),
                rated_w INTEGER NOT NULL CHECK (rated_w > 0),
                operating_w INTEGER NOT NULL CHECK (operating_w >= 0),
                inertia_milli_s INTEGER NOT NULL
                    CHECK (inertia_milli_s BETWEEN 500 AND 20000),
                droop_bp INTEGER NOT NULL
                    CHECK (droop_bp BETWEEN 100 AND 1000),
                nominal_freq_milli_hz INTEGER NOT NULL
                    CHECK (nominal_freq_milli_hz IN (50000, 60000)),
                fault_current_milli_pu INTEGER NOT NULL
                    CHECK (fault_current_milli_pu BETWEEN 1000 AND 4000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (operating_w <= rated_w)
            )
            """,
            "CREATE INDEX gf_units_idx ON gf_units(site_id, status)",
            """
            CREATE TABLE gf_tests (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES gf_units(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('inertia_step','droop','voltage','fault_current',
                     'island_transition')),
                tested_on TEXT NOT NULL,
                measured_inertia_milli_s INTEGER NOT NULL
                    CHECK (measured_inertia_milli_s BETWEEN 1 AND 30000),
                measured_droop_bp INTEGER NOT NULL
                    CHECK (measured_droop_bp BETWEEN 1 AND 2000),
                response_ms INTEGER NOT NULL CHECK (response_ms >= 0),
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
                CHECK (verified_on IS NULL OR verified_on >= tested_on)
            )
            """,
            "CREATE INDEX gf_tests_idx ON gf_tests(unit_id, status, tested_on)",
            """
            CREATE TABLE gf_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES gf_units(id),
                buyer TEXT NOT NULL,
                service TEXT NOT NULL CHECK (service IN
                    ('synthetic_inertia','fast_frequency_response',
                     'voltage_support','fault_current','islanding_support')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                committed_w INTEGER NOT NULL CHECK (committed_w > 0),
                min_inertia_milli_s INTEGER NOT NULL
                    CHECK (min_inertia_milli_s BETWEEN 500 AND 20000),
                rate_cents_per_kw_month INTEGER NOT NULL
                    CHECK (rate_cents_per_kw_month > 0),
                response_deadline_ms INTEGER NOT NULL
                    CHECK (response_deadline_ms BETWEEN 1 AND 5000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX gf_contracts_idx ON gf_contracts(unit_id, service, status, starts_on)",
            """
            CREATE TABLE decom_programs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                target_land_use TEXT NOT NULL CHECK (target_land_use IN
                    ('agriculture','grazing','habitat','wetland',
                     'solar_repower','industrial','other')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','completed','cancelled')),
                planned_start_on TEXT NOT NULL,
                planned_end_on TEXT NOT NULL,
                area_m2 INTEGER NOT NULL CHECK (area_m2 > 0),
                budget_cents INTEGER NOT NULL CHECK (budget_cents >= 0),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (planned_end_on > planned_start_on),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed') = (completed_by IS NOT NULL)),
                CHECK (completed_on IS NULL
                       OR completed_on >= planned_start_on)
            )
            """,
            "CREATE INDEX decom_programs_idx ON decom_programs(site_id, status, planned_end_on)",
            """
            CREATE TABLE decom_tasks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                program_id INTEGER NOT NULL REFERENCES decom_programs(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('disconnect','dismantle','foundation_removal',
                     'cable_removal','road_removal','soil_remediation',
                     'regrading','revegetation','fencing','other')),
                title TEXT NOT NULL,
                contractor TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','blocked','completed',
                     'cancelled')),
                planned_start_on TEXT NOT NULL,
                due_on TEXT NOT NULL,
                area_m2 INTEGER NOT NULL CHECK (area_m2 > 0),
                estimated_cents INTEGER NOT NULL
                    CHECK (estimated_cents >= 0),
                actual_cents INTEGER CHECK (actual_cents >= 0),
                completed_by TEXT,
                completed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (due_on >= planned_start_on),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed')
                       = (completed_by IS NOT NULL)),
                CHECK ((status = 'completed')
                       = (actual_cents IS NOT NULL)),
                CHECK (completed_on IS NULL
                       OR completed_on >= planned_start_on)
            )
            """,
            "CREATE INDEX decom_tasks_idx ON decom_tasks(program_id, status, due_on)",
            """
            CREATE TABLE decom_waste_manifests (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                program_id INTEGER NOT NULL REFERENCES decom_programs(id),
                material TEXT NOT NULL CHECK (material IN
                    ('pv_module','steel','copper','aluminium','concrete',
                     'battery','oil','hazardous','timber','mixed','other')),
                destination TEXT NOT NULL,
                carrier TEXT NOT NULL,
                mass_grams INTEGER NOT NULL CHECK (mass_grams > 0),
                recycled_grams INTEGER NOT NULL DEFAULT 0
                    CHECK (recycled_grams >= 0
                           AND recycled_grams <= mass_grams),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','shipped','received','closed','rejected',
                     'cancelled')),
                shipped_on TEXT,
                received_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (received_on IS NULL OR shipped_on IS NOT NULL),
                CHECK (received_on IS NULL OR received_on >= shipped_on),
                CHECK (status NOT IN ('shipped','received','closed',
                                      'rejected')
                       OR shipped_on IS NOT NULL),
                CHECK (status NOT IN ('received','closed')
                       OR received_on IS NOT NULL)
            )
            """,
            "CREATE INDEX decom_waste_idx ON decom_waste_manifests(program_id, status, material)",
            """
            CREATE TABLE decom_bonds (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                program_id INTEGER NOT NULL REFERENCES decom_programs(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('surety_bond','letter_of_credit','escrow',
                     'parent_guarantee','insurance')),
                issuer TEXT NOT NULL,
                amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                issued_on TEXT NOT NULL,
                expires_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','released','expired','called',
                     'cancelled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (expires_on > issued_on)
            )
            """,
            "CREATE INDEX decom_bonds_idx ON decom_bonds(program_id, status, expires_on)",
        ),
    ),
)
