"""Schema migration (version 75): geothermal brine lithium extraction.

A brine field fixes the reservoir, extraction technology, design
flow, feed grade and recovery target every later record is judged
against. Extraction batches meter the brine actually processed,
its feed grade, the lithium recovered and the spent brine sent
back for reinjection; brine assays track the chemistry (lithium
against magnesium, calcium, silica and boron) that decides whether
direct extraction stays economic; product lots turn a verified
batch's recovered lithium into a saleable compound whose mass is
capped by the lithium it contains. Distinct from the geothermal
power register, which follows wells and generation and never
meters brine chemistry, lithium yield or product mass.
"""

from __future__ import annotations

LATEST_75_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        75,
        (
            """
            CREATE TABLE glith_fields (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                reservoir TEXT NOT NULL,
                technology TEXT NOT NULL CHECK (technology IN
                    ('dle_adsorption','dle_ion_exchange',
                     'dle_membrane','evaporation','precipitation')),
                design_flow_litres_day INTEGER NOT NULL
                    CHECK (design_flow_litres_day > 0),
                feed_grade_mg_l INTEGER NOT NULL
                    CHECK (feed_grade_mg_l > 0),
                recovery_target_bp INTEGER NOT NULL
                    CHECK (recovery_target_bp BETWEEN 1 AND 10000),
                commissioned_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','commissioning','operating',
                     'suspended','decommissioned')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status IN ('planned','commissioning')
                       OR commissioned_on IS NOT NULL)
            )
            """,
            "CREATE INDEX glith_fields_idx"
            " ON glith_fields(site_id, status, technology)",
            """
            CREATE TABLE glith_batches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                field_id INTEGER NOT NULL REFERENCES glith_fields(id),
                run_on TEXT NOT NULL,
                brine_litres INTEGER NOT NULL CHECK (brine_litres > 0),
                feed_grade_mg_l INTEGER NOT NULL
                    CHECK (feed_grade_mg_l > 0),
                recovered_grams INTEGER NOT NULL
                    CHECK (recovered_grams >= 0),
                spent_litres INTEGER NOT NULL CHECK (spent_litres >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (spent_litres <= brine_litres),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= run_on)
            )
            """,
            "CREATE INDEX glith_batches_idx"
            " ON glith_batches(field_id, status, run_on)",
            """
            CREATE TABLE glith_assays (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                field_id INTEGER NOT NULL REFERENCES glith_fields(id),
                sampled_on TEXT NOT NULL,
                lithium_mg_l INTEGER NOT NULL CHECK (lithium_mg_l > 0),
                magnesium_mg_l INTEGER NOT NULL
                    CHECK (magnesium_mg_l >= 0),
                calcium_mg_l INTEGER NOT NULL CHECK (calcium_mg_l >= 0),
                silica_mg_l INTEGER NOT NULL CHECK (silica_mg_l >= 0),
                boron_mg_l INTEGER NOT NULL CHECK (boron_mg_l >= 0),
                method TEXT NOT NULL CHECK (method IN
                    ('icp_ms','icp_oes','aas','titration')),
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
            "CREATE INDEX glith_assays_idx"
            " ON glith_assays(field_id, status, sampled_on)",
            """
            CREATE TABLE glith_products (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES glith_batches(id),
                compound TEXT NOT NULL CHECK (compound IN
                    ('carbonate','hydroxide','chloride','metal')),
                mass_grams INTEGER NOT NULL CHECK (mass_grams > 0),
                purity_bp INTEGER NOT NULL
                    CHECK (purity_bp BETWEEN 1 AND 10000),
                buyer TEXT,
                shipped_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('stored','shipped','delivered','void')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((buyer IS NULL) = (shipped_on IS NULL)),
                CHECK ((status IN ('shipped','delivered'))
                       = (shipped_on IS NOT NULL))
            )
            """,
            "CREATE INDEX glith_products_idx"
            " ON glith_products(batch_id, status, compound)",
        ),
    ),
)
