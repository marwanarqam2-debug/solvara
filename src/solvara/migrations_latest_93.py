"""Schema migration (version 93): green-steel hydrogen DRI plant.

This register is the operations ledger for a direct-reduced-iron
plant that reduces iron-ore pellets with green hydrogen instead
of coke: the reduction shafts the burden descends through, the
hydrogen supply trains feeding them, the product-quality lots
assayed as reduced iron leaves the shaft, and the safety checks
that keep a hot, hydrogen-rich shaft safe to run.

A reduction shaft fixes one shaft on one line at one site: its
feed kind, daily output capacity, the temperature ceiling that
feed tolerates, the pressure envelope and the hydrogen-fraction
window of the reducing gas. A hydrogen supply fixes one supply
train (electrolyser, pipeline, storage or blend header), how
many normal cubic metres a day it can deliver, its purity, its
delivery-pressure floor and the reserve hours it must hold. A
quality lot is one day's reduced iron from one shaft fed by one
supply train of the same site: output, hydrogen consumed,
metallization, carbon, gangue and fines, with the
prime/standard/offspec/reject grade derived from those figures,
never typed. A safety check is one measured hydrogen-leak,
carbon-monoxide, oxygen-ingress, refractory-temperature,
pressure-relief, inert-purge or e-stop reading on a shaft
(optionally tied to a supply train), with pass/fail derived from
the measured value against its limit in the direction that kind
is judged.

Distinct from hydrogen production and storage (``hydrogen_*``:
making, storing and selling hydrogen as a product), from the
hydrogen network (``h2net_*``: pipelines, caverns and bookings
moving hydrogen between sites) and from e-fuels (``efuels_*``:
synthesising liquid fuels from hydrogen and captured carbon):
here hydrogen is consumed inside the shaft as the reductant and
the product is iron, so the ledger follows burden, gas and
metallization rather than molecules sold. Approval, retirement
and verification are second-person.
"""

from __future__ import annotations

LATEST_93_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        93,
        (
            """
            CREATE TABLE dri_shafts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                line_ref TEXT NOT NULL,
                shaft_ref TEXT NOT NULL,
                feed_kind TEXT NOT NULL CHECK (feed_kind IN
                    ('pellet','lump','fines','blend')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT NOT NULL,
                capacity_kg_day INTEGER NOT NULL
                    CHECK (capacity_kg_day BETWEEN 1000 AND 10000000),
                max_temp_milli_c INTEGER NOT NULL
                    CHECK (max_temp_milli_c
                        BETWEEN 700000 AND 1200000),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar
                        BETWEEN 1000 AND 20000),
                min_h2_fraction_bp INTEGER NOT NULL
                    CHECK (min_h2_fraction_bp BETWEEN 0 AND 10000),
                max_h2_fraction_bp INTEGER NOT NULL
                    CHECK (max_h2_fraction_bp BETWEEN 0 AND 10000),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (min_h2_fraction_bp < max_h2_fraction_bp),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired')
                    = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX dri_shafts_idx" " ON dri_shafts(site_id, feed_kind, status)",
            "CREATE UNIQUE INDEX dri_shafts_live_idx"
            " ON dri_shafts(site_id, line_ref, shaft_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE dri_supplies (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                supply_ref TEXT NOT NULL,
                source_kind TEXT NOT NULL CHECK (source_kind IN
                    ('electrolyser','pipeline','storage','blend')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT NOT NULL,
                capacity_nm3_day INTEGER NOT NULL
                    CHECK (capacity_nm3_day
                        BETWEEN 1000 AND 10000000),
                purity_bp INTEGER NOT NULL
                    CHECK (purity_bp BETWEEN 5000 AND 10000),
                min_delivery_pressure_milli_bar INTEGER NOT NULL
                    CHECK (min_delivery_pressure_milli_bar
                        BETWEEN 1000 AND 20000),
                min_reserve_hours INTEGER NOT NULL
                    CHECK (min_reserve_hours BETWEEN 1 AND 720),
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
            "CREATE INDEX dri_supplies_idx" " ON dri_supplies(site_id, source_kind, status)",
            "CREATE UNIQUE INDEX dri_supplies_live_idx"
            " ON dri_supplies(site_id, supply_ref)"
            " WHERE status <> 'retired'",
            """
            CREATE TABLE dri_lots (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                shaft_id INTEGER NOT NULL REFERENCES dri_shafts(id),
                supply_id INTEGER NOT NULL
                    REFERENCES dri_supplies(id),
                lot_ref TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                produced_on TEXT NOT NULL,
                assayed_on TEXT NOT NULL,
                output_kg INTEGER NOT NULL
                    CHECK (output_kg BETWEEN 1 AND 10000000),
                h2_consumed_nm3 INTEGER NOT NULL
                    CHECK (h2_consumed_nm3 BETWEEN 1 AND 10000000),
                metallization_bp INTEGER NOT NULL
                    CHECK (metallization_bp BETWEEN 0 AND 10000),
                carbon_bp INTEGER NOT NULL
                    CHECK (carbon_bp BETWEEN 0 AND 10000),
                gangue_bp INTEGER NOT NULL
                    CHECK (gangue_bp BETWEEN 0 AND 10000),
                fines_bp INTEGER NOT NULL
                    CHECK (fines_bp BETWEEN 0 AND 10000),
                grade TEXT NOT NULL CHECK (grade IN
                    ('prime','standard','offspec','reject')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (assayed_on >= produced_on),
                CHECK ((verified_by IS NULL)
                    = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX dri_lots_idx" " ON dri_lots(shaft_id, status, produced_on)",
            "CREATE INDEX dri_lots_supply_idx" " ON dri_lots(supply_id, status, produced_on)",
            "CREATE UNIQUE INDEX dri_lots_live_idx"
            " ON dri_lots(shaft_id, lot_ref)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE dri_safety_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                shaft_id INTEGER NOT NULL REFERENCES dri_shafts(id),
                supply_id INTEGER REFERENCES dri_supplies(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('h2_leak','co_leak','oxygen_ingress',
                     'refractory_temp','pressure_relief',
                     'inert_purge','e_stop')),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                checked_on TEXT NOT NULL,
                measured_milli INTEGER NOT NULL
                    CHECK (measured_milli
                        BETWEEN -1000000 AND 100000000),
                limit_milli INTEGER NOT NULL
                    CHECK (limit_milli BETWEEN 1 AND 100000000),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','fail')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL)
                    = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX dri_safety_idx" " ON dri_safety_checks(shaft_id, status, checked_on)",
            "CREATE INDEX dri_safety_supply_idx"
            " ON dri_safety_checks(supply_id, status, checked_on)",
            "CREATE UNIQUE INDEX dri_safety_live_idx"
            " ON dri_safety_checks(shaft_id, kind, checked_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
