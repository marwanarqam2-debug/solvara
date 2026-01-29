"""Schema migration (version 84): PV module end-of-life recycling.

Version 83 is reserved by the parallel round 103; gaps are
tolerated until the rounds merge in order. This register follows
retired photovoltaic modules through a material-recovery plant:
intake batches weighed in by source and module chemistry,
dismantling lines that take them apart, recovery runs closing
the mass balance into glass, silicon, silver and copper yields
beside the hazardous fraction and residue, and offtake
certificates that may never certify more of a material than
verified runs recovered. Distinct from battery recycling and
second-life registers (cells and packs, not modules) and from
PV manufacturing (new modules, not end-of-life ones). A plant
fixes the site, permit, design intake, storage envelope,
recovery target and hazardous cap every batch, run and
certificate is judged against; acceptance, verification and
confirmation are second-person.
"""

from __future__ import annotations

LATEST_84_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        84,
        (
            """
            CREATE TABLE pvre_plants (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','operating','suspended',
                     'retired')),
                permit_ref TEXT NOT NULL DEFAULT '',
                design_intake_g_day INTEGER NOT NULL
                    CHECK (design_intake_g_day > 0),
                storage_capacity_g INTEGER NOT NULL
                    CHECK (storage_capacity_g > 0),
                recovery_target_bp INTEGER NOT NULL
                    CHECK (recovery_target_bp BETWEEN 5000 AND 9900),
                hazardous_cap_bp INTEGER NOT NULL
                    CHECK (hazardous_cap_bp BETWEEN 10 AND 1000),
                starts_on TEXT NOT NULL,
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (storage_capacity_g >= design_intake_g_day),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN
                    ('approved','operating','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired') = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX pvre_plants_idx ON pvre_plants(site_id, status)",
            """
            CREATE TABLE pvre_lines (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES pvre_plants(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('manual_dismantling','mechanical',
                     'thermal_delamination','chemical_etching')),
                capacity_g_day INTEGER NOT NULL
                    CHECK (capacity_g_day > 0),
                max_module_g INTEGER NOT NULL
                    CHECK (max_module_g BETWEEN 5000 AND 100000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','installed','operating','maintenance',
                     'retired','void')),
                commissioned_by TEXT,
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((commissioned_by IS NULL)
                    = (commissioned_on IS NULL)),
                CHECK (status NOT IN ('operating','maintenance')
                    OR commissioned_by IS NOT NULL)
            )
            """,
            "CREATE INDEX pvre_lines_idx ON pvre_lines(plant_id, status, kind)",
            """
            CREATE TABLE pvre_batches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES pvre_plants(id),
                source_ref TEXT NOT NULL,
                module_kind TEXT NOT NULL CHECK (module_kind IN
                    ('mono_crystalline','poly_crystalline',
                     'thin_film_cdte','thin_film_cigs','perovskite')),
                received_on TEXT NOT NULL,
                module_count INTEGER NOT NULL
                    CHECK (module_count > 0),
                intake_g INTEGER NOT NULL CHECK (intake_g > 0),
                hazardous_declared_g INTEGER NOT NULL
                    CHECK (hazardous_declared_g >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('received','quarantined','accepted','processed',
                     'rejected')),
                accepted_by TEXT,
                accepted_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (hazardous_declared_g * 100 <= intake_g * 15),
                CHECK (intake_g >= module_count * 5000),
                CHECK (intake_g <= module_count * 60000),
                CHECK ((accepted_by IS NULL) = (accepted_on IS NULL)),
                CHECK (status NOT IN ('accepted','processed')
                    OR accepted_by IS NOT NULL)
            )
            """,
            "CREATE INDEX pvre_batches_idx" " ON pvre_batches(plant_id, status, received_on)",
            "CREATE UNIQUE INDEX pvre_batches_live_idx"
            " ON pvre_batches(plant_id, source_ref, received_on)"
            " WHERE status <> 'rejected'",
            """
            CREATE TABLE pvre_runs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES pvre_batches(id),
                line_id INTEGER NOT NULL REFERENCES pvre_lines(id),
                run_on TEXT NOT NULL,
                input_g INTEGER NOT NULL CHECK (input_g > 0),
                glass_g INTEGER NOT NULL CHECK (glass_g >= 0),
                silicon_g INTEGER NOT NULL CHECK (silicon_g >= 0),
                silver_g INTEGER NOT NULL CHECK (silver_g >= 0),
                copper_g INTEGER NOT NULL CHECK (copper_g >= 0),
                hazardous_g INTEGER NOT NULL CHECK (hazardous_g >= 0),
                residue_g INTEGER NOT NULL CHECK (residue_g >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (glass_g + silicon_g + silver_g + copper_g
                    + hazardous_g + residue_g <= input_g),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX pvre_runs_idx ON pvre_runs(batch_id, status, run_on)",
            "CREATE INDEX pvre_runs_line_idx ON pvre_runs(line_id, status)",
            "CREATE UNIQUE INDEX pvre_runs_live_idx"
            " ON pvre_runs(batch_id, line_id, run_on)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE pvre_certs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES pvre_plants(id),
                material TEXT NOT NULL CHECK (material IN
                    ('glass','silicon','silver','copper')),
                buyer_ref TEXT NOT NULL,
                issued_on TEXT NOT NULL,
                mass_g INTEGER NOT NULL CHECK (mass_g > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('issued','confirmed','void')),
                confirmed_by TEXT,
                confirmed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'confirmed')
                    = (confirmed_by IS NOT NULL))
            )
            """,
            "CREATE INDEX pvre_certs_idx" " ON pvre_certs(plant_id, status, material, issued_on)",
        ),
    ),
)
