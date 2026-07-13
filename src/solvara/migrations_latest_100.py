"""Schema migration (version 100): CO2-cured concrete plant.

Version 99 is reserved by the parallel round; gaps are tolerated
until the rounds merge in order. This register is the operations
ledger for a plant that cures precast, masonry-block and paver
concrete in a CO2 atmosphere so part of the injected gas is
mineralised into the product instead of vented. A curing chamber
fixes its product, chamber mode, batch capacity, the CO2
concentration ceiling it may run at, and the promises a batch
must meet there: supply purity floor, minimum mineralised uptake
per cubic metre and minimum compressive strength. A CO2 supply
lot is one delivered quantity allocated to one chamber, with
measured purity and moisture deriving a premium / standard /
off-spec grade. A concrete batch is one cure cycle drawing on
one approved lot: concrete volume against chamber capacity,
injected CO2 against the lot's remaining quantity, chamber
concentration against the ceiling, with mineralised uptake
(injected minus vented), uptake per cubic metre, uptake
efficiency and strength grade all derived, never typed. A
chamber check records seal leak, sensor coverage, pressure and
humidity, deriving a sound / watch / stop health.

Distinct from green cement kiln electrification (``gck_*``:
making clinker in a kiln) and CCUS (``ccus_*``: capturing and
storing CO2): nothing here burns a kiln or stores gas in a
reservoir. The questions are whether the supply lot was pure
enough, whether the batch actually mineralised the promised
uptake at the promised strength, and whether the chamber's
seal and sensor evidence is current. Approval, retirement and
verification are second-person throughout.
"""

from __future__ import annotations

LATEST_100_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        100,
        (
            """
            CREATE TABLE ccon_chambers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                plant_ref TEXT NOT NULL,
                chamber_ref TEXT NOT NULL,
                product_kind TEXT NOT NULL CHECK (product_kind IN
                    ('precast','masonry_block','paver')),
                chamber_mode TEXT NOT NULL
                    CHECK (chamber_mode IN
                    ('sealed','tunnel','drum')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT NOT NULL,
                capacity_m3_milli INTEGER NOT NULL
                    CHECK (capacity_m3_milli
                        BETWEEN 1000 AND 1000000),
                max_co2_conc_bp INTEGER NOT NULL
                    CHECK (max_co2_conc_bp
                        BETWEEN 100 AND 10000),
                min_purity_bp INTEGER NOT NULL
                    CHECK (min_purity_bp BETWEEN 9000 AND 10000),
                min_uptake_kg_m3_milli INTEGER NOT NULL
                    CHECK (min_uptake_kg_m3_milli
                        BETWEEN 0 AND 200000),
                min_strength_mpa_milli INTEGER NOT NULL
                    CHECK (min_strength_mpa_milli
                        BETWEEN 1000 AND 100000),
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
            "CREATE INDEX ccon_chambers_idx"
            " ON ccon_chambers(site_id, product_kind, status)",
            "CREATE UNIQUE INDEX ccon_chambers_live_idx"
            " ON ccon_chambers(site_id, plant_ref, chamber_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE ccon_co2_lots (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                chamber_id INTEGER NOT NULL
                    REFERENCES ccon_chambers(id),
                lot_ref TEXT NOT NULL,
                source_kind TEXT NOT NULL CHECK (source_kind IN
                    ('industrial_capture','biogenic','dac')),
                status TEXT NOT NULL CHECK (status IN
                    ('received','approved','consumed','rejected')),
                received_on TEXT NOT NULL,
                quantity_kg_milli INTEGER NOT NULL
                    CHECK (quantity_kg_milli
                        BETWEEN 1 AND 1000000000000),
                purity_bp INTEGER NOT NULL
                    CHECK (purity_bp BETWEEN 1 AND 10000),
                moisture_bp INTEGER NOT NULL
                    CHECK (moisture_bp BETWEEN 0 AND 10000),
                grade TEXT NOT NULL CHECK (grade IN
                    ('premium','standard','off_spec')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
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
            "CREATE INDEX ccon_co2_lots_idx"
            " ON ccon_co2_lots(chamber_id, source_kind, status)",
            "CREATE UNIQUE INDEX ccon_co2_lots_live_idx"
            " ON ccon_co2_lots(chamber_id, lot_ref)"
            " WHERE status <> 'rejected'",
            """
            CREATE TABLE ccon_batches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                chamber_id INTEGER NOT NULL
                    REFERENCES ccon_chambers(id),
                lot_id INTEGER NOT NULL
                    REFERENCES ccon_co2_lots(id),
                batch_ref TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                cured_on TEXT NOT NULL,
                concrete_m3_milli INTEGER NOT NULL
                    CHECK (concrete_m3_milli
                        BETWEEN 1 AND 1000000),
                cement_kg_milli INTEGER NOT NULL
                    CHECK (cement_kg_milli
                        BETWEEN 1 AND 1000000000),
                co2_injected_kg_milli INTEGER NOT NULL
                    CHECK (co2_injected_kg_milli
                        BETWEEN 1 AND 1000000000),
                co2_vented_kg_milli INTEGER NOT NULL
                    CHECK (co2_vented_kg_milli
                        BETWEEN 0 AND 1000000000),
                cure_hours INTEGER NOT NULL
                    CHECK (cure_hours BETWEEN 1 AND 720),
                chamber_co2_conc_bp INTEGER NOT NULL
                    CHECK (chamber_co2_conc_bp
                        BETWEEN 0 AND 10000),
                strength_mpa_milli INTEGER NOT NULL
                    CHECK (strength_mpa_milli
                        BETWEEN 0 AND 150000),
                uptake_kg_milli INTEGER NOT NULL
                    CHECK (uptake_kg_milli
                        BETWEEN 0 AND 1000000000),
                uptake_kg_m3_milli INTEGER NOT NULL
                    CHECK (uptake_kg_m3_milli
                        BETWEEN 0 AND 1000000000),
                uptake_efficiency_bp INTEGER NOT NULL
                    CHECK (uptake_efficiency_bp
                        BETWEEN 0 AND 10000),
                strength_grade TEXT NOT NULL CHECK (strength_grade IN
                    ('A','B','C','D')),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (co2_vented_kg_milli
                    <= co2_injected_kg_milli),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX ccon_batches_idx"
            " ON ccon_batches(chamber_id, status, cured_on)",
            "CREATE UNIQUE INDEX ccon_batches_live_idx"
            " ON ccon_batches(chamber_id, batch_ref)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE ccon_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                chamber_id INTEGER NOT NULL
                    REFERENCES ccon_chambers(id),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                checked_on TEXT NOT NULL,
                seal_leak_bp INTEGER NOT NULL
                    CHECK (seal_leak_bp BETWEEN 0 AND 10000),
                sensor_coverage_bp INTEGER NOT NULL
                    CHECK (sensor_coverage_bp
                        BETWEEN 0 AND 10000),
                pressure_milli_bar INTEGER NOT NULL
                    CHECK (pressure_milli_bar
                        BETWEEN 0 AND 100000),
                humidity_bp INTEGER NOT NULL
                    CHECK (humidity_bp BETWEEN 0 AND 10000),
                health TEXT NOT NULL CHECK (health IN
                    ('sound','watch','stop')),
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
            "CREATE INDEX ccon_checks_idx"
            " ON ccon_checks(chamber_id, status, checked_on)",
            "CREATE UNIQUE INDEX ccon_checks_live_idx"
            " ON ccon_checks(chamber_id, checked_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
