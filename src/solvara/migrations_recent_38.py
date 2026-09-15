"""Schema migrations (versions 38-38).

Split verbatim from ``migrations_recent_37_39`` so each module stays
small; the aggregator concatenates in version order and
the registry sequence is unchanged.
"""

from __future__ import annotations

RECENT_38_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        38,
        (
            """
            CREATE TABLE dual_use_plots (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                parcel_id INTEGER NOT NULL REFERENCES land_parcels(id),
                asset_id INTEGER REFERENCES assets(id),
                plot_kind TEXT NOT NULL CHECK (plot_kind IN
                    ('crop','livestock','mixed')),
                area_milli_ha INTEGER NOT NULL CHECK (area_milli_ha > 0),
                array_coverage_bp INTEGER NOT NULL
                    CHECK (array_coverage_bp BETWEEN 0 AND 10000),
                panel_height_milli_m INTEGER NOT NULL
                    CHECK (panel_height_milli_m > 0),
                min_light_bp INTEGER NOT NULL
                    CHECK (min_light_bp BETWEEN 0 AND 10000),
                target_moisture_bp INTEGER NOT NULL
                    CHECK (target_moisture_bp BETWEEN 0 AND 10000),
                min_yield_ratio_bp INTEGER NOT NULL
                    CHECK (min_yield_ratio_bp BETWEEN 0 AND 20000),
                landowner TEXT NOT NULL,
                revenue_share_bp INTEGER NOT NULL
                    CHECK (revenue_share_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (plot_kind != 'livestock' OR min_yield_ratio_bp = 0)
            )
            """,
            "CREATE INDEX dual_use_plots_parcel_idx"
            " ON dual_use_plots(parcel_id, status, plot_kind)",
            """
            CREATE TABLE crop_cycles (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plot_id INTEGER NOT NULL REFERENCES dual_use_plots(id),
                crop_name TEXT NOT NULL,
                season_year INTEGER NOT NULL
                    CHECK (season_year BETWEEN 1990 AND 2100),
                sown_on TEXT NOT NULL,
                expected_harvest_on TEXT NOT NULL,
                reference_yield_milli_t_ha INTEGER NOT NULL
                    CHECK (reference_yield_milli_t_ha > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','sown','growing','harvested',
                     'failed','cancelled')),
                harvested_on TEXT,
                actual_yield_milli_t_ha INTEGER
                    CHECK (actual_yield_milli_t_ha >= 0),
                created_by TEXT NOT NULL,
                harvested_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (expected_harvest_on > sown_on),
                CHECK ((status = 'harvested')
                    = (harvested_by IS NOT NULL)),
                CHECK ((harvested_by IS NULL)
                    = (harvested_on IS NULL)),
                CHECK ((status = 'harvested')
                    = (actual_yield_milli_t_ha IS NOT NULL)),
                CHECK (harvested_on IS NULL
                    OR harvested_on >= sown_on)
            )
            """,
            "CREATE INDEX crop_cycles_plot_idx" " ON crop_cycles(plot_id, status, season_year)",
            """
            CREATE TABLE light_schedules (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plot_id INTEGER NOT NULL REFERENCES dual_use_plots(id),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                tracker_mode TEXT NOT NULL CHECK (tracker_mode IN
                    ('fixed','single_axis','dual_axis','stow')),
                shade_bp INTEGER NOT NULL
                    CHECK (shade_bp BETWEEN 0 AND 10000),
                light_share_bp INTEGER NOT NULL
                    CHECK (light_share_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','superseded','cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK (light_share_bp + shade_bp <= 10000),
                CHECK (status != 'draft' OR approved_by IS NULL),
                CHECK (status NOT IN ('active','superseded')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (approved_on IS NULL
                    OR approved_on >= starts_on)
            )
            """,
            "CREATE INDEX light_schedules_plot_idx"
            " ON light_schedules(plot_id, status, starts_on)",
            """
            CREATE TABLE soil_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plot_id INTEGER NOT NULL REFERENCES dual_use_plots(id),
                recorded_on TEXT NOT NULL,
                moisture_bp INTEGER NOT NULL
                    CHECK (moisture_bp BETWEEN 0 AND 10000),
                irrigation_milli_mm INTEGER NOT NULL
                    CHECK (irrigation_milli_mm >= 0),
                rainfall_milli_mm INTEGER NOT NULL
                    CHECK (rainfall_milli_mm >= 0),
                soil_temp_milli_c INTEGER NOT NULL
                    CHECK (soil_temp_milli_c BETWEEN -40000 AND 80000),
                method TEXT NOT NULL CHECK (method IN
                    ('probe','manual','satellite')),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK (verified_on IS NULL
                    OR verified_on >= recorded_on)
            )
            """,
            "CREATE INDEX soil_records_plot_idx" " ON soil_records(plot_id, status, recorded_on)",
            """
            CREATE TABLE grazing_rotations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plot_id INTEGER NOT NULL REFERENCES dual_use_plots(id),
                paddock TEXT NOT NULL,
                livestock_type TEXT NOT NULL CHECK (livestock_type IN
                    ('sheep','cattle','goats','horses','pigs','other')),
                head_count INTEGER NOT NULL CHECK (head_count > 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL)
                    = (completed_on IS NULL)),
                CHECK (completed_on IS NULL
                    OR completed_on >= starts_on)
            )
            """,
            "CREATE INDEX grazing_rotations_plot_idx"
            " ON grazing_rotations(plot_id, status, starts_on)",
            """
            CREATE TABLE revenue_shares (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plot_id INTEGER NOT NULL REFERENCES dual_use_plots(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                gross_revenue_cents INTEGER NOT NULL
                    CHECK (gross_revenue_cents >= 0),
                crop_revenue_cents INTEGER NOT NULL
                    CHECK (crop_revenue_cents >= 0),
                share_bp INTEGER NOT NULL
                    CHECK (share_bp BETWEEN 0 AND 10000),
                landowner_due_cents INTEGER NOT NULL
                    CHECK (landowner_due_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','settled','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                settled_by TEXT,
                settled_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK (gross_revenue_cents + crop_revenue_cents > 0),
                CHECK (landowner_due_cents
                    <= gross_revenue_cents + crop_revenue_cents),
                CHECK (status != 'draft' OR confirmed_by IS NULL),
                CHECK (status NOT IN ('confirmed','settled')
                    OR confirmed_by IS NOT NULL),
                CHECK ((confirmed_by IS NULL)
                    = (confirmed_on IS NULL)),
                CHECK ((status = 'settled')
                    = (settled_by IS NOT NULL)),
                CHECK ((settled_by IS NULL) = (settled_on IS NULL)),
                CHECK (confirmed_on IS NULL
                    OR confirmed_on >= period_end),
                CHECK (settled_on IS NULL
                    OR settled_on >= confirmed_on)
            )
            """,
            "CREATE INDEX revenue_shares_plot_idx"
            " ON revenue_shares(plot_id, status, period_start)",
        ),
    ),
)
