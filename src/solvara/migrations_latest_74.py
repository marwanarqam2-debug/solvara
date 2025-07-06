"""Schema migration (version 74): battery recycling traceability.

Version 73 is reserved by the parallel round 88; gaps are tolerated
until the rounds merge in order. The traceability register follows
one physical battery by serial from retirement to recovered metal:
a passport fixes chemistry, nominal energy, mass and state of
health; custody transfers chain named parties with a document
reference; processing lots record each stage's input and output
mass; element assays state theoretical content against recovered
mass at a measured purity. Distinct from the generic end-of-life
batch ledger (schema v30), which weighs mixed hardware lots and
never follows one battery's serial or its metal yields.
"""

from __future__ import annotations

LATEST_74_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        74,
        (
            """
            CREATE TABLE brec_passports (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                serial TEXT NOT NULL UNIQUE,
                chemistry TEXT NOT NULL CHECK (chemistry IN
                    ('lfp','nmc','nca','lmo','lto','lead_acid',
                     'sodium_ion')),
                manufacturer TEXT NOT NULL,
                model TEXT NOT NULL,
                manufactured_on TEXT NOT NULL,
                nominal_wh INTEGER NOT NULL CHECK (nominal_wh > 0),
                mass_grams INTEGER NOT NULL CHECK (mass_grams > 0),
                soh_bp INTEGER NOT NULL
                    CHECK (soh_bp BETWEEN 0 AND 10000),
                retired_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('registered','retired','collected','processing',
                     'recycled','quarantined','closed')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (retired_on IS NULL
                       OR retired_on >= manufactured_on),
                CHECK (status IN ('registered','quarantined')
                       OR retired_on IS NOT NULL)
            )
            """,
            "CREATE INDEX brec_passports_idx"
            " ON brec_passports(site_id, status, chemistry)",
            """
            CREATE TABLE brec_transfers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                passport_id INTEGER NOT NULL
                    REFERENCES brec_passports(id),
                from_party TEXT NOT NULL,
                to_party TEXT NOT NULL,
                shipped_on TEXT NOT NULL,
                received_on TEXT,
                mass_grams INTEGER NOT NULL CHECK (mass_grams > 0),
                document_ref TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('dispatched','received','rejected','void')),
                created_by TEXT NOT NULL,
                received_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (from_party <> to_party),
                CHECK (received_on IS NULL OR received_on >= shipped_on),
                CHECK ((received_by IS NULL) = (received_on IS NULL)),
                CHECK ((status = 'received') = (received_by IS NOT NULL))
            )
            """,
            "CREATE INDEX brec_transfers_idx"
            " ON brec_transfers(passport_id, status, shipped_on)",
            """
            CREATE TABLE brec_lots (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                passport_id INTEGER NOT NULL
                    REFERENCES brec_passports(id),
                facility TEXT NOT NULL,
                process TEXT NOT NULL CHECK (process IN
                    ('discharge','dismantle','shred','hydromet',
                     'pyromet','direct_recycling')),
                processed_on TEXT NOT NULL,
                input_grams INTEGER NOT NULL CHECK (input_grams > 0),
                output_grams INTEGER NOT NULL
                    CHECK (output_grams >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (output_grams <= input_grams),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= processed_on)
            )
            """,
            "CREATE INDEX brec_lots_idx"
            " ON brec_lots(passport_id, status, processed_on)",
            """
            CREATE TABLE brec_assays (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                lot_id INTEGER NOT NULL REFERENCES brec_lots(id),
                element TEXT NOT NULL CHECK (element IN
                    ('lithium','nickel','cobalt','manganese','graphite',
                     'copper','aluminium','iron','phosphate','lead',
                     'titanium','sodium')),
                theoretical_grams INTEGER NOT NULL
                    CHECK (theoretical_grams > 0),
                recovered_grams INTEGER NOT NULL
                    CHECK (recovered_grams >= 0),
                purity_bp INTEGER NOT NULL
                    CHECK (purity_bp BETWEEN 0 AND 10000),
                method TEXT NOT NULL CHECK (method IN
                    ('icp_ms','icp_oes','xrf','titration','gravimetric')),
                sampled_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (recovered_grams <= theoretical_grams),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= sampled_on)
            )
            """,
            "CREATE INDEX brec_assays_idx"
            " ON brec_assays(lot_id, status, element)",
            "CREATE UNIQUE INDEX brec_assays_element_idx"
            " ON brec_assays(lot_id, element) WHERE status <> 'void'",
        ),
    ),
)
