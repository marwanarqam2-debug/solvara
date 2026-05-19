"""Schema migration (version 95): SAF e-kerosene plant operations.

The register for a sustainable aviation fuel (SAF) e-kerosene
plant: feedstock lots of electrolytic hydrogen and captured or
biogenic carbon dioxide, synthesis trains (Fischer-Tropsch,
methanol-to-jet, alcohol-to-jet) that turn that feedstock into
jet-range hydrocarbons, the fuel batches they produce with a
derived SAF grade and blend eligibility, and the quality assays
that prove a batch still meets the jet specification.

Distinct from e-fuels (ammonia/methanol synthesis), green
hydrogen production and direct air capture: the product here is
a liquid jet fuel whose aromatics, sulphur, freeze point, flash
point, density, water and carbon intensity decide whether it
may be blended into conventional Jet A, and at what share.
Approval and verification are second-person throughout.
"""

from __future__ import annotations

LATEST_95_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        95,
        (
            """
            CREATE TABLE saf_trains (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                train_ref TEXT NOT NULL,
                route TEXT NOT NULL CHECK (route IN
                    ('fischer_tropsch','methanol_to_jet',
                     'alcohol_to_jet')),
                catalyst_kind TEXT NOT NULL CHECK (catalyst_kind IN
                    ('cobalt','iron','zeolite')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT NOT NULL,
                capacity_kg_day INTEGER NOT NULL
                    CHECK (capacity_kg_day BETWEEN 1 AND 10000000),
                max_temp_milli_c INTEGER NOT NULL
                    CHECK (max_temp_milli_c BETWEEN 100000 AND 500000),
                pressure_milli_bar INTEGER NOT NULL
                    CHECK (pressure_milli_bar BETWEEN 1000 AND 100000),
                min_yield_bp INTEGER NOT NULL
                    CHECK (min_yield_bp BETWEEN 1000 AND 9000),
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
            "CREATE INDEX saf_trains_idx" " ON saf_trains(site_id, route, status)",
            "CREATE UNIQUE INDEX saf_trains_live_idx"
            " ON saf_trains(site_id, train_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE saf_feedstock_lots (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                lot_ref TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('electrolytic_hydrogen','captured_co2',
                     'biogenic_co2','recycled_carbon')),
                status TEXT NOT NULL CHECK (status IN
                    ('received','approved','consumed','rejected')),
                received_on TEXT NOT NULL,
                quantity_kg_milli INTEGER NOT NULL
                    CHECK (quantity_kg_milli
                        BETWEEN 1 AND 100000000000),
                purity_bp INTEGER NOT NULL
                    CHECK (purity_bp BETWEEN 1 AND 10000),
                carbon_intensity_milli_g_mj INTEGER NOT NULL
                    CHECK (carbon_intensity_milli_g_mj
                        BETWEEN 0 AND 200000),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('approved','consumed')
                    OR approved_by IS NOT NULL)
            )
            """,
            "CREATE INDEX saf_feedstock_lots_idx" " ON saf_feedstock_lots(site_id, kind, status)",
            "CREATE UNIQUE INDEX saf_feedstock_lots_live_idx"
            " ON saf_feedstock_lots(site_id, lot_ref)"
            " WHERE status <> 'rejected'",
            """
            CREATE TABLE saf_batches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                train_id INTEGER NOT NULL REFERENCES saf_trains(id),
                lot_id INTEGER NOT NULL
                    REFERENCES saf_feedstock_lots(id),
                batch_ref TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                produced_on TEXT NOT NULL,
                input_kg_milli INTEGER NOT NULL
                    CHECK (input_kg_milli BETWEEN 1 AND 100000000000),
                output_kg_milli INTEGER NOT NULL
                    CHECK (output_kg_milli BETWEEN 0 AND 100000000000),
                energy_kwh_milli INTEGER NOT NULL
                    CHECK (energy_kwh_milli BETWEEN 0 AND 100000000000),
                aromatics_bp INTEGER NOT NULL
                    CHECK (aromatics_bp BETWEEN 0 AND 10000),
                sulphur_milli_ppm INTEGER NOT NULL
                    CHECK (sulphur_milli_ppm BETWEEN 0 AND 10000000),
                freeze_milli_c INTEGER NOT NULL
                    CHECK (freeze_milli_c BETWEEN -100000 AND 0),
                flash_milli_c INTEGER NOT NULL
                    CHECK (flash_milli_c BETWEEN 0 AND 200000),
                density_milli_kg_m3 INTEGER NOT NULL
                    CHECK (density_milli_kg_m3
                        BETWEEN 500000 AND 1000000),
                water_bp INTEGER NOT NULL
                    CHECK (water_bp BETWEEN 0 AND 10000),
                carbon_intensity_milli_g_mj INTEGER NOT NULL
                    CHECK (carbon_intensity_milli_g_mj
                        BETWEEN 0 AND 200000),
                yield_bp INTEGER NOT NULL
                    CHECK (yield_bp BETWEEN 0 AND 10000),
                grade TEXT NOT NULL CHECK (grade IN
                    ('certified','blend_only','off_spec')),
                blend_bp INTEGER NOT NULL
                    CHECK (blend_bp BETWEEN 0 AND 10000),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (output_kg_milli <= input_kg_milli),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX saf_batches_idx" " ON saf_batches(train_id, status, produced_on)",
            "CREATE UNIQUE INDEX saf_batches_live_idx"
            " ON saf_batches(train_id, batch_ref)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE saf_assays (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES saf_batches(id),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                sampled_on TEXT NOT NULL,
                aromatics_bp INTEGER NOT NULL
                    CHECK (aromatics_bp BETWEEN 0 AND 10000),
                sulphur_milli_ppm INTEGER NOT NULL
                    CHECK (sulphur_milli_ppm BETWEEN 0 AND 10000000),
                freeze_milli_c INTEGER NOT NULL
                    CHECK (freeze_milli_c BETWEEN -100000 AND 0),
                flash_milli_c INTEGER NOT NULL
                    CHECK (flash_milli_c BETWEEN 0 AND 200000),
                density_milli_kg_m3 INTEGER NOT NULL
                    CHECK (density_milli_kg_m3
                        BETWEEN 500000 AND 1000000),
                water_bp INTEGER NOT NULL
                    CHECK (water_bp BETWEEN 0 AND 10000),
                carbon_intensity_milli_g_mj INTEGER NOT NULL
                    CHECK (carbon_intensity_milli_g_mj
                        BETWEEN 0 AND 200000),
                grade TEXT NOT NULL CHECK (grade IN
                    ('certified','blend_only','off_spec')),
                blend_bp INTEGER NOT NULL
                    CHECK (blend_bp BETWEEN 0 AND 10000),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX saf_assays_idx" " ON saf_assays(batch_id, status, sampled_on)",
            "CREATE UNIQUE INDEX saf_assays_live_idx"
            " ON saf_assays(batch_id) WHERE status <> 'void'",
        ),
    ),
)
