"""Schema migrations (version 54), split from ``migrations_latest_53_55``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_latest_53_55`` module without editing a statement;
``migrations_latest_53_55`` concatenates them back in version order.
"""

from __future__ import annotations

LATEST_54_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        54,
        (
            """
            CREATE TABLE h2n_pipelines (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                design_pressure_milli_bar INTEGER NOT NULL
                    CHECK (design_pressure_milli_bar > 0),
                max_flow_grams_per_day INTEGER NOT NULL
                    CHECK (max_flow_grams_per_day > 0),
                length_milli_km INTEGER NOT NULL CHECK (length_milli_km > 0),
                linepack_capacity_grams INTEGER NOT NULL
                    CHECK (linepack_capacity_grams > 0),
                linepack_min_grams INTEGER NOT NULL
                    CHECK (linepack_min_grams >= 0),
                linepack_max_grams INTEGER NOT NULL
                    CHECK (linepack_max_grams > 0),
                min_purity_bp INTEGER NOT NULL
                    CHECK (min_purity_bp BETWEEN 9000 AND 10000),
                max_oxygen_ppm INTEGER NOT NULL CHECK (max_oxygen_ppm >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (linepack_min_grams <= linepack_max_grams),
                CHECK (linepack_max_grams <= linepack_capacity_grams)
            )
            """,
            "CREATE INDEX h2n_pipelines_idx ON h2n_pipelines(site_id, status)",
            """
            CREATE TABLE h2n_segments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pipeline_id INTEGER NOT NULL REFERENCES h2n_pipelines(id),
                name TEXT NOT NULL,
                from_node TEXT NOT NULL,
                to_node TEXT NOT NULL,
                length_milli_km INTEGER NOT NULL CHECK (length_milli_km > 0),
                diameter_milli_mm INTEGER NOT NULL
                    CHECK (diameter_milli_mm > 0),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar > 0),
                max_flow_grams_per_day INTEGER NOT NULL
                    CHECK (max_flow_grams_per_day > 0),
                material TEXT NOT NULL CHECK (material IN
                    ('carbon_steel','stainless_steel','composite','lined')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (from_node != to_node)
            )
            """,
            "CREATE INDEX h2n_segments_idx ON h2n_segments(pipeline_id, status)",
            """
            CREATE TABLE h2n_compressors (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pipeline_id INTEGER NOT NULL REFERENCES h2n_pipelines(id),
                segment_id INTEGER REFERENCES h2n_segments(id),
                name TEXT NOT NULL,
                rated_power_w INTEGER NOT NULL CHECK (rated_power_w > 0),
                max_discharge_milli_bar INTEGER NOT NULL
                    CHECK (max_discharge_milli_bar > 0),
                max_flow_grams_per_day INTEGER NOT NULL
                    CHECK (max_flow_grams_per_day > 0),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 1000 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX h2n_compressors_idx" " ON h2n_compressors(pipeline_id, status)",
            "CREATE INDEX h2n_compressors_segment_idx" " ON h2n_compressors(segment_id, status)",
            """
            CREATE TABLE h2n_caverns (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                pipeline_id INTEGER REFERENCES h2n_pipelines(id),
                name TEXT NOT NULL,
                working_capacity_grams INTEGER NOT NULL
                    CHECK (working_capacity_grams > 0),
                cushion_grams INTEGER NOT NULL CHECK (cushion_grams >= 0),
                max_injection_grams_per_day INTEGER NOT NULL
                    CHECK (max_injection_grams_per_day > 0),
                max_withdrawal_grams_per_day INTEGER NOT NULL
                    CHECK (max_withdrawal_grams_per_day > 0),
                min_pressure_milli_bar INTEGER NOT NULL
                    CHECK (min_pressure_milli_bar > 0),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar > 0),
                depth_milli_m INTEGER NOT NULL CHECK (depth_milli_m > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (min_pressure_milli_bar < max_pressure_milli_bar)
            )
            """,
            "CREATE INDEX h2n_caverns_idx ON h2n_caverns(site_id, status)",
            "CREATE INDEX h2n_caverns_pipeline_idx" " ON h2n_caverns(pipeline_id, status)",
            """
            CREATE TABLE h2n_cavern_moves (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                cavern_id INTEGER NOT NULL REFERENCES h2n_caverns(id),
                kind TEXT NOT NULL CHECK (kind IN ('injection','withdrawal')),
                quantity_grams INTEGER NOT NULL CHECK (quantity_grams > 0),
                occurred_on TEXT NOT NULL,
                pressure_milli_bar INTEGER NOT NULL
                    CHECK (pressure_milli_bar > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= occurred_on)
            )
            """,
            "CREATE INDEX h2n_cavern_moves_idx"
            " ON h2n_cavern_moves(cavern_id, status, occurred_on)",
            """
            CREATE TABLE h2n_linepack (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pipeline_id INTEGER NOT NULL REFERENCES h2n_pipelines(id),
                recorded_on TEXT NOT NULL,
                quantity_grams INTEGER NOT NULL CHECK (quantity_grams >= 0),
                avg_pressure_milli_bar INTEGER NOT NULL
                    CHECK (avg_pressure_milli_bar > 0),
                temperature_tenths_c INTEGER NOT NULL,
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
                CHECK (verified_on IS NULL OR verified_on >= recorded_on)
            )
            """,
            "CREATE INDEX h2n_linepack_idx" " ON h2n_linepack(pipeline_id, status, recorded_on)",
            "CREATE UNIQUE INDEX h2n_linepack_day_idx"
            " ON h2n_linepack(pipeline_id, recorded_on) WHERE status != 'void'",
            """
            CREATE TABLE h2n_purity (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pipeline_id INTEGER NOT NULL REFERENCES h2n_pipelines(id),
                segment_id INTEGER REFERENCES h2n_segments(id),
                sampled_on TEXT NOT NULL,
                purity_bp INTEGER NOT NULL
                    CHECK (purity_bp BETWEEN 0 AND 10000),
                oxygen_ppm INTEGER NOT NULL CHECK (oxygen_ppm >= 0),
                water_ppm INTEGER NOT NULL CHECK (water_ppm >= 0),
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
            "CREATE INDEX h2n_purity_idx" " ON h2n_purity(pipeline_id, status, sampled_on)",
            """
            CREATE TABLE h2n_bookings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pipeline_id INTEGER NOT NULL REFERENCES h2n_pipelines(id),
                shipper TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('firm','interruptible')),
                capacity_grams_per_day INTEGER NOT NULL
                    CHECK (capacity_grams_per_day > 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                tariff_cents_per_tonne INTEGER NOT NULL
                    CHECK (tariff_cents_per_tonne >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX h2n_bookings_idx" " ON h2n_bookings(pipeline_id, status, starts_on)",
            """
            CREATE TABLE h2n_nominations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                booking_id INTEGER NOT NULL REFERENCES h2n_bookings(id),
                gas_day TEXT NOT NULL,
                quantity_grams INTEGER NOT NULL CHECK (quantity_grams > 0),
                entry_point TEXT NOT NULL,
                exit_point TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','submitted','confirmed','rejected','cancelled')),
                created_by TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (entry_point != exit_point),
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (status NOT IN ('confirmed','rejected')
                    OR decided_by IS NOT NULL)
            )
            """,
            "CREATE INDEX h2n_nominations_idx" " ON h2n_nominations(booking_id, status, gas_day)",
            """
            CREATE TABLE h2n_leaks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                segment_id INTEGER REFERENCES h2n_segments(id),
                cavern_id INTEGER REFERENCES h2n_caverns(id),
                source TEXT NOT NULL CHECK (source IN
                    ('joint','valve','corrosion','third_party','wellhead',
                     'unknown')),
                detected_on TEXT NOT NULL,
                estimated_grams INTEGER NOT NULL CHECK (estimated_grams > 0),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                status TEXT NOT NULL CHECK (status IN
                    ('reported','investigating','contained','remediated',
                     'closed')),
                contained_on TEXT,
                closed_by TEXT,
                closed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((segment_id IS NULL) != (cavern_id IS NULL)),
                CHECK (contained_on IS NULL OR contained_on >= detected_on),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK (closed_on IS NULL OR closed_on >= detected_on)
            )
            """,
            "CREATE INDEX h2n_leaks_segment_idx" " ON h2n_leaks(segment_id, status, detected_on)",
            "CREATE INDEX h2n_leaks_cavern_idx" " ON h2n_leaks(cavern_id, status, detected_on)",
        ),
    ),
)
