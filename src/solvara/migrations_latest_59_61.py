"""Schema migrations (versions 59-61).

Round 96 split this >500-line module: version 59 stay
here, versions 60-61 moved verbatim to smaller range modules,
and this module concatenates them in the original version
order under the existing name, so the registry schema.py
builds is byte-for-byte the same sequence of statements.
"""

from __future__ import annotations

from solvara.migrations_latest_60_61 import LATEST_60_61_MIGRATIONS

_LATEST_59_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        59,
        (
            """
            CREATE TABLE gh_wells (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('production','reinjection','observation')),
                depth_milli_m INTEGER NOT NULL CHECK (depth_milli_m > 0),
                wellhead_temp_tenths_c INTEGER NOT NULL
                    CHECK (wellhead_temp_tenths_c BETWEEN 0 AND 2500),
                design_return_tenths_c INTEGER NOT NULL
                    CHECK (design_return_tenths_c BETWEEN 0 AND 2500),
                max_flow_milli_kg_s INTEGER NOT NULL
                    CHECK (max_flow_milli_kg_s > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (design_return_tenths_c < wellhead_temp_tenths_c)
            )
            """,
            "CREATE INDEX gh_wells_idx ON gh_wells(site_id, status, kind)",
            """
            CREATE TABLE gh_exchangers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES gh_wells(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('plate','shell_tube','spiral','downhole')),
                rated_thermal_w INTEGER NOT NULL CHECK (rated_thermal_w > 0),
                primary_in_tenths_c INTEGER NOT NULL
                    CHECK (primary_in_tenths_c BETWEEN 0 AND 2500),
                primary_out_tenths_c INTEGER NOT NULL
                    CHECK (primary_out_tenths_c BETWEEN 0 AND 2500),
                secondary_in_tenths_c INTEGER NOT NULL
                    CHECK (secondary_in_tenths_c BETWEEN 0 AND 2500),
                secondary_out_tenths_c INTEGER NOT NULL
                    CHECK (secondary_out_tenths_c BETWEEN 0 AND 2500),
                approach_tenths_c INTEGER NOT NULL
                    CHECK (approach_tenths_c > 0),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 5000 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (primary_out_tenths_c < primary_in_tenths_c),
                CHECK (secondary_in_tenths_c < secondary_out_tenths_c),
                CHECK (primary_in_tenths_c - secondary_out_tenths_c
                    >= approach_tenths_c),
                CHECK (primary_out_tenths_c - secondary_in_tenths_c
                    >= approach_tenths_c)
            )
            """,
            "CREATE INDEX gh_exchangers_idx ON gh_exchangers(well_id, status)",
            """
            CREATE TABLE gh_loads (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                exchanger_id INTEGER NOT NULL REFERENCES gh_exchangers(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('greenhouse','aquaculture','bathing',
                     'district_heating','process','snow_melting')),
                cascade_order INTEGER NOT NULL
                    CHECK (cascade_order BETWEEN 1 AND 20),
                design_supply_tenths_c INTEGER NOT NULL
                    CHECK (design_supply_tenths_c BETWEEN 0 AND 2500),
                design_return_tenths_c INTEGER NOT NULL
                    CHECK (design_return_tenths_c BETWEEN 0 AND 2500),
                min_supply_tenths_c INTEGER NOT NULL
                    CHECK (min_supply_tenths_c BETWEEN 0 AND 2500),
                peak_thermal_w INTEGER NOT NULL CHECK (peak_thermal_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (design_return_tenths_c < design_supply_tenths_c),
                CHECK (min_supply_tenths_c <= design_supply_tenths_c)
            )
            """,
            "CREATE INDEX gh_loads_idx" " ON gh_loads(exchanger_id, status, cascade_order)",
            "CREATE UNIQUE INDEX gh_loads_order_idx"
            " ON gh_loads(exchanger_id, cascade_order)"
            " WHERE status != 'retired'",
            """
            CREATE TABLE gh_cascade_links (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                upstream_load_id INTEGER NOT NULL REFERENCES gh_loads(id),
                downstream_load_id INTEGER NOT NULL REFERENCES gh_loads(id),
                transfer_temp_tenths_c INTEGER NOT NULL
                    CHECK (transfer_temp_tenths_c BETWEEN 0 AND 2500),
                max_flow_milli_kg_s INTEGER NOT NULL
                    CHECK (max_flow_milli_kg_s > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (upstream_load_id != downstream_load_id)
            )
            """,
            "CREATE INDEX gh_cascade_up_idx" " ON gh_cascade_links(upstream_load_id, status)",
            "CREATE INDEX gh_cascade_down_idx" " ON gh_cascade_links(downstream_load_id, status)",
            """
            CREATE TABLE gh_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                load_id INTEGER NOT NULL REFERENCES gh_loads(id),
                customer TEXT NOT NULL,
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                contracted_thermal_w INTEGER NOT NULL
                    CHECK (contracted_thermal_w > 0),
                price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kwh > 0),
                min_take_bp INTEGER NOT NULL
                    CHECK (min_take_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX gh_contracts_idx" " ON gh_contracts(load_id, status, starts_on)",
            """
            CREATE TABLE gh_deliveries (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL REFERENCES gh_contracts(id),
                period_on TEXT NOT NULL,
                heat_wh INTEGER NOT NULL CHECK (heat_wh >= 0),
                supply_tenths_c INTEGER NOT NULL
                    CHECK (supply_tenths_c BETWEEN 0 AND 2500),
                return_tenths_c INTEGER NOT NULL
                    CHECK (return_tenths_c BETWEEN 0 AND 2500),
                flow_milli_kg_s INTEGER NOT NULL
                    CHECK (flow_milli_kg_s >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (return_tenths_c < supply_tenths_c),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_on)
            )
            """,
            "CREATE INDEX gh_deliveries_idx" " ON gh_deliveries(contract_id, status, period_on)",
            "CREATE UNIQUE INDEX gh_deliveries_day_idx" " ON gh_deliveries(contract_id, period_on)",
            """
            CREATE TABLE gh_reinjections (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES gh_wells(id),
                source_well_id INTEGER NOT NULL REFERENCES gh_wells(id),
                recorded_on TEXT NOT NULL,
                volume_milli_m3 INTEGER NOT NULL CHECK (volume_milli_m3 > 0),
                temp_tenths_c INTEGER NOT NULL
                    CHECK (temp_tenths_c BETWEEN 0 AND 2500),
                pressure_milli_bar INTEGER NOT NULL
                    CHECK (pressure_milli_bar >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (well_id != source_well_id),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= recorded_on)
            )
            """,
            "CREATE INDEX gh_reinjections_idx" " ON gh_reinjections(well_id, status, recorded_on)",
            "CREATE UNIQUE INDEX gh_reinjections_day_idx"
            " ON gh_reinjections(well_id, recorded_on)"
            " WHERE status != 'void'",
            """
            CREATE TABLE gh_scaling_samples (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES gh_wells(id),
                exchanger_id INTEGER REFERENCES gh_exchangers(id),
                sampled_on TEXT NOT NULL,
                silica_milli_mg_l INTEGER NOT NULL
                    CHECK (silica_milli_mg_l >= 0),
                calcium_milli_mg_l INTEGER NOT NULL
                    CHECK (calcium_milli_mg_l >= 0),
                alkalinity_milli_mg_l INTEGER NOT NULL
                    CHECK (alkalinity_milli_mg_l >= 0),
                ph_tenths INTEGER NOT NULL CHECK (ph_tenths BETWEEN 0 AND 140),
                scaling_index_milli INTEGER NOT NULL
                    CHECK (scaling_index_milli BETWEEN -3000 AND 3000),
                inhibitor_dose_milli_mg_l INTEGER NOT NULL
                    CHECK (inhibitor_dose_milli_mg_l >= 0),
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
            "CREATE INDEX gh_scaling_idx" " ON gh_scaling_samples(well_id, status, sampled_on)",
            "CREATE UNIQUE INDEX gh_scaling_day_idx"
            " ON gh_scaling_samples(well_id, sampled_on)"
            " WHERE status != 'void'",
        ),
    ),
)

LATEST_59_61_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _LATEST_59_MIGRATIONS + LATEST_60_61_MIGRATIONS
)
