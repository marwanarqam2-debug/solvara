"""Schema migration (version 81): green hydrogen export terminals.

The export end of the hydrogen chain: a coastal terminal that
takes green hydrogen from production, converts it to a shippable
carrier -- liquid hydrogen, ammonia or a liquid organic carrier
-- holds it in refrigerated tanks and loads it onto vessels at a
berth. Distinct from the hydrogen production register (which
makes and stores hydrogen on site) and the hydrogen network
register (pipelines, compressors and caverns): neither knows a
berth, a cargo nomination, boil-off against a daily limit or a
tank heel. A terminal fixes the product, design throughput,
annual export cap, conversion capacity, design storage and the
boil-off limit every tank, loading and check is judged against.
Tank rows state capacity and unusable heel, so usable storage is
derived, never typed. Loading rows close the mass balance for
one cargo -- loaded plus boil-off plus closing storage may not
exceed received plus opening storage. Checks record purity,
boil-off, loading-arm, mooring, gas-detection and insulation
findings against their limits, verified second-person.
"""

from __future__ import annotations

LATEST_81_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        81,
        (
            """
            CREATE TABLE hxt_terminals (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','operating','suspended',
                     'retired')),
                product TEXT NOT NULL CHECK (product IN
                    ('liquid_hydrogen','ammonia','lohc')),
                berth_ref TEXT NOT NULL DEFAULT '',
                design_throughput_g_day INTEGER NOT NULL
                    CHECK (design_throughput_g_day > 0),
                annual_export_cap_g INTEGER NOT NULL
                    CHECK (annual_export_cap_g > 0),
                conversion_capacity_g_day INTEGER NOT NULL
                    CHECK (conversion_capacity_g_day > 0),
                storage_capacity_g INTEGER NOT NULL
                    CHECK (storage_capacity_g > 0),
                boiloff_limit_bp INTEGER NOT NULL
                    CHECK (boiloff_limit_bp BETWEEN 1 AND 500),
                starts_on TEXT NOT NULL,
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (annual_export_cap_g
                    <= design_throughput_g_day * 365),
                CHECK (conversion_capacity_g_day
                    <= design_throughput_g_day * 2),
                CHECK (storage_capacity_g
                    >= design_throughput_g_day),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN
                    ('approved','operating','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired') = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX hxt_terminals_idx" " ON hxt_terminals(site_id, status, product)",
            """
            CREATE TABLE hxt_tanks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                terminal_id INTEGER NOT NULL
                    REFERENCES hxt_terminals(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('spherical','cylindrical','membrane',
                     'refrigerated_bullet')),
                capacity_g INTEGER NOT NULL CHECK (capacity_g > 0),
                heel_g INTEGER NOT NULL CHECK (heel_g >= 0),
                design_temp_tenths_c INTEGER NOT NULL
                    CHECK (design_temp_tenths_c BETWEEN -2600 AND 500),
                design_pressure_milli_bar INTEGER NOT NULL
                    CHECK (design_pressure_milli_bar
                        BETWEEN 1000 AND 30000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','installed','operating','maintenance',
                     'retired','void')),
                commissioned_by TEXT,
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (heel_g * 10 <= capacity_g),
                CHECK ((commissioned_by IS NULL)
                    = (commissioned_on IS NULL)),
                CHECK (status NOT IN ('operating','maintenance')
                    OR commissioned_by IS NOT NULL)
            )
            """,
            "CREATE INDEX hxt_tanks_idx" " ON hxt_tanks(terminal_id, status, kind)",
            """
            CREATE TABLE hxt_loadings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                terminal_id INTEGER NOT NULL
                    REFERENCES hxt_terminals(id),
                vessel_ref TEXT NOT NULL,
                loaded_on TEXT NOT NULL,
                nominated_g INTEGER NOT NULL CHECK (nominated_g > 0),
                loaded_g INTEGER NOT NULL CHECK (loaded_g >= 0),
                received_g INTEGER NOT NULL CHECK (received_g >= 0),
                boiloff_g INTEGER NOT NULL CHECK (boiloff_g >= 0),
                storage_start_g INTEGER NOT NULL
                    CHECK (storage_start_g >= 0),
                storage_end_g INTEGER NOT NULL
                    CHECK (storage_end_g >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (loaded_g + boiloff_g + storage_end_g
                    <= received_g + storage_start_g),
                CHECK (loaded_g * 100 <= nominated_g * 102),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX hxt_loadings_idx" " ON hxt_loadings(terminal_id, status, loaded_on)",
            "CREATE UNIQUE INDEX hxt_loadings_live_idx"
            " ON hxt_loadings(terminal_id, vessel_ref, loaded_on)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE hxt_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                terminal_id INTEGER NOT NULL
                    REFERENCES hxt_terminals(id),
                tank_id INTEGER REFERENCES hxt_tanks(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('purity','boiloff','loading_arm','mooring',
                     'gas_detection','insulation')),
                limit_milli INTEGER NOT NULL CHECK (limit_milli > 0),
                measured_milli INTEGER NOT NULL
                    CHECK (measured_milli >= 0),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','conditional','fail')),
                checked_on TEXT NOT NULL,
                next_due_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (next_due_on > checked_on),
                CHECK (result <> 'pass' OR measured_milli <= limit_milli),
                CHECK (result <> 'fail' OR measured_milli > limit_milli),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX hxt_checks_idx" " ON hxt_checks(terminal_id, status, kind, checked_on)",
            "CREATE INDEX hxt_checks_tank_idx" " ON hxt_checks(tank_id, status)",
            "CREATE UNIQUE INDEX hxt_checks_live_idx"
            " ON hxt_checks(terminal_id, kind, checked_on)"
            " WHERE status <> 'void' AND tank_id IS NULL",
        ),
    ),
)
