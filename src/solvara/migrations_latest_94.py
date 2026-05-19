"""Schema migration (version 94): direct air capture sorbent plant.

Version 93 is reserved by the parallel round; gaps are tolerated
until the rounds merge in order. This register is the operations
ledger for a solid-sorbent direct air capture (DAC) plant: air
contactors that pull carbon dioxide out of ambient air at roughly
420 parts per million, the cyclic regeneration that releases it
from the sorbent, the purity of the product gas, and the ageing
of the sorbent itself over thousands of adsorption cycles.

A contactor fixes one sorbent bed on one train at one site: its
sorbent kind, regeneration mode, sorbent mass, frontal area and
air flow (so face velocity is derived, never typed), nominal
daily capture, the regeneration temperature ceiling its sorbent
tolerates, the product purity it must meet and the cycle life it
was designed for. A regeneration record is one completed cycle
on one contactor -- mode, duration, peak temperature, pressure,
steam and energy in, carbon dioxide adsorbed and released -- with
recovery and the pass/fail result derived. A purity assay is one
product-gas sample (optionally tied to the regeneration that
produced it): carbon dioxide, oxygen, nitrogen and moisture in
basis points, the remainder derived, and a storage / industrial /
reject grade derived against fixed thresholds. An ageing assay
is one sorbent sample after a stated number of cycles: working
capacity against fresh capacity, attrition, oxidation and bed
pressure drop, with retention and a healthy / watch / replace
health grade derived.

Distinct from CCUS (``ccus_*``: point-source capture units on a
concentrated flue-gas stream, solvent and sorbent stocks, capture
records, transport, injection wells, storage sites, monitoring,
leakage, credits and MRV): nothing here has a flue, a solvent
loop, a pipeline or a well. The feed is ambient air, the capture
medium is a solid sorbent cycled in place, and the questions are
whether each cycle released what it adsorbed, whether the product
gas is pure enough to hand over, and how much working capacity
the sorbent has left. Approval, retirement and verification are
second-person.
"""

from __future__ import annotations

LATEST_94_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        94,
        (
            """
            CREATE TABLE dac_contactors (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                train_ref TEXT NOT NULL,
                contactor_ref TEXT NOT NULL,
                sorbent_kind TEXT NOT NULL CHECK (sorbent_kind IN
                    ('amine_silica','zeolite','mof','carbonate')),
                regen_mode TEXT NOT NULL CHECK (regen_mode IN
                    ('tvsa','tsa','vsa','steam')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT NOT NULL,
                sorbent_mass_kg INTEGER NOT NULL
                    CHECK (sorbent_mass_kg BETWEEN 10 AND 1000000),
                frontal_area_milli_m2 INTEGER NOT NULL
                    CHECK (frontal_area_milli_m2
                        BETWEEN 1000 AND 10000000),
                air_flow_milli_m3_s INTEGER NOT NULL
                    CHECK (air_flow_milli_m3_s
                        BETWEEN 100 AND 100000000),
                nominal_co2_kg_day INTEGER NOT NULL
                    CHECK (nominal_co2_kg_day
                        BETWEEN 1 AND 10000000),
                max_regen_temp_milli_c INTEGER NOT NULL
                    CHECK (max_regen_temp_milli_c
                        BETWEEN 20000 AND 300000),
                min_purity_bp INTEGER NOT NULL
                    CHECK (min_purity_bp BETWEEN 9000 AND 9999),
                design_cycles INTEGER NOT NULL
                    CHECK (design_cycles BETWEEN 100 AND 1000000),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired')
                    = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX dac_contactors_idx" " ON dac_contactors(site_id, sorbent_kind, status)",
            "CREATE UNIQUE INDEX dac_contactors_live_idx"
            " ON dac_contactors(site_id, train_ref, contactor_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE dac_regenerations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contactor_id INTEGER NOT NULL
                    REFERENCES dac_contactors(id),
                cycle_ref TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                regenerated_on TEXT NOT NULL,
                mode TEXT NOT NULL CHECK (mode IN
                    ('tvsa','tsa','vsa','steam')),
                duration_minutes INTEGER NOT NULL
                    CHECK (duration_minutes BETWEEN 1 AND 1440),
                peak_temp_milli_c INTEGER NOT NULL
                    CHECK (peak_temp_milli_c BETWEEN 0 AND 300000),
                pressure_milli_bar INTEGER NOT NULL
                    CHECK (pressure_milli_bar BETWEEN 10 AND 2000),
                steam_kg_milli INTEGER NOT NULL
                    CHECK (steam_kg_milli BETWEEN 0 AND 100000000),
                energy_kwh_milli INTEGER NOT NULL
                    CHECK (energy_kwh_milli BETWEEN 0 AND 1000000000),
                adsorbed_co2_kg_milli INTEGER NOT NULL
                    CHECK (adsorbed_co2_kg_milli
                        BETWEEN 1 AND 1000000000),
                released_co2_kg_milli INTEGER NOT NULL
                    CHECK (released_co2_kg_milli
                        BETWEEN 0 AND 1000000000),
                recovery_bp INTEGER NOT NULL
                    CHECK (recovery_bp BETWEEN 0 AND 10000),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (released_co2_kg_milli
                    <= adsorbed_co2_kg_milli),
                CHECK ((mode = 'steam') = (steam_kg_milli > 0)),
                CHECK ((mode IN ('vsa','tvsa')
                        AND pressure_milli_bar < 1000)
                    OR (mode IN ('tsa','steam')
                        AND pressure_milli_bar >= 1000)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX dac_regenerations_idx"
            " ON dac_regenerations(contactor_id, status, regenerated_on)",
            "CREATE UNIQUE INDEX dac_regenerations_live_idx"
            " ON dac_regenerations(contactor_id, cycle_ref)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE dac_purity_assays (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contactor_id INTEGER NOT NULL
                    REFERENCES dac_contactors(id),
                regeneration_id INTEGER
                    REFERENCES dac_regenerations(id),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                sampled_on TEXT NOT NULL,
                co2_bp INTEGER NOT NULL
                    CHECK (co2_bp BETWEEN 0 AND 10000),
                oxygen_bp INTEGER NOT NULL
                    CHECK (oxygen_bp BETWEEN 0 AND 10000),
                nitrogen_bp INTEGER NOT NULL
                    CHECK (nitrogen_bp BETWEEN 0 AND 10000),
                moisture_bp INTEGER NOT NULL
                    CHECK (moisture_bp BETWEEN 0 AND 10000),
                other_bp INTEGER NOT NULL
                    CHECK (other_bp BETWEEN 0 AND 10000),
                grade TEXT NOT NULL CHECK (grade IN
                    ('storage','industrial','reject')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (co2_bp + oxygen_bp + nitrogen_bp
                    + moisture_bp + other_bp = 10000),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX dac_purity_idx" " ON dac_purity_assays(contactor_id, status, sampled_on)",
            "CREATE INDEX dac_purity_regen_idx" " ON dac_purity_assays(regeneration_id, status)",
            "CREATE UNIQUE INDEX dac_purity_regen_live_idx"
            " ON dac_purity_assays(regeneration_id)"
            " WHERE regeneration_id IS NOT NULL AND status <> 'void'",
            "CREATE UNIQUE INDEX dac_purity_day_live_idx"
            " ON dac_purity_assays(contactor_id, sampled_on)"
            " WHERE regeneration_id IS NULL AND status <> 'void'",
            """
            CREATE TABLE dac_ageing_assays (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contactor_id INTEGER NOT NULL
                    REFERENCES dac_contactors(id),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                sampled_on TEXT NOT NULL,
                cycles_completed INTEGER NOT NULL
                    CHECK (cycles_completed BETWEEN 0 AND 2000000),
                fresh_capacity_milli_mmol_g INTEGER NOT NULL
                    CHECK (fresh_capacity_milli_mmol_g
                        BETWEEN 100 AND 10000),
                capacity_milli_mmol_g INTEGER NOT NULL
                    CHECK (capacity_milli_mmol_g
                        BETWEEN 0 AND 10000),
                attrition_bp INTEGER NOT NULL
                    CHECK (attrition_bp BETWEEN 0 AND 10000),
                oxidation_bp INTEGER NOT NULL
                    CHECK (oxidation_bp BETWEEN 0 AND 10000),
                pressure_drop_milli_bar INTEGER NOT NULL
                    CHECK (pressure_drop_milli_bar
                        BETWEEN 0 AND 1000),
                retention_bp INTEGER NOT NULL
                    CHECK (retention_bp BETWEEN 0 AND 10000),
                health TEXT NOT NULL CHECK (health IN
                    ('healthy','watch','replace')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (capacity_milli_mmol_g
                    <= fresh_capacity_milli_mmol_g),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX dac_ageing_idx" " ON dac_ageing_assays(contactor_id, status, sampled_on)",
            "CREATE UNIQUE INDEX dac_ageing_live_idx"
            " ON dac_ageing_assays(contactor_id, sampled_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
