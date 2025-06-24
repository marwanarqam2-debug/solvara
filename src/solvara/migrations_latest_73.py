"""Schema migration (version 73): offshore wind O&M logistics.

The shore side of offshore operations, distinct from the marine
register (schema v39 onwards), which tracks vessels, charters,
transfers and weather windows at sea, and from generic spare-part
stock, which knows nothing of ports or crane capacity. An O&M base
fixes a port's distance to the field, berths, warehouse and laydown
area, crane capacity and maximum draft; staging lots park major
components (blades, gearboxes, generators, converters) at that
base with quantities, reservations and a minimum-stock promise;
heavy lifts move one component onto one turbine inside the base
crane's capacity and a stated wind limit; mobilisations package a
campaign's technicians, vessel days, helicopter hours and budget
against the base that must support it.
"""

from __future__ import annotations

LATEST_73_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        73,
        (
            """
            CREATE TABLE ofl_bases (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                port_name TEXT NOT NULL,
                distance_milli_nm INTEGER NOT NULL
                    CHECK (distance_milli_nm > 0),
                berth_count INTEGER NOT NULL CHECK (berth_count > 0),
                warehouse_area_m2 INTEGER NOT NULL
                    CHECK (warehouse_area_m2 >= 0),
                laydown_area_m2 INTEGER NOT NULL
                    CHECK (laydown_area_m2 >= 0),
                crane_capacity_kg INTEGER NOT NULL
                    CHECK (crane_capacity_kg > 0),
                max_draft_mm INTEGER NOT NULL CHECK (max_draft_mm > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (warehouse_area_m2 + laydown_area_m2 > 0),
                CHECK (status <> 'active' OR commissioned_on IS NOT NULL)
            )
            """,
            "CREATE INDEX ofl_bases_idx ON ofl_bases(site_id, status)",
            """
            CREATE TABLE ofl_staging (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                base_id INTEGER NOT NULL REFERENCES ofl_bases(id),
                component_kind TEXT NOT NULL CHECK (component_kind IN
                    ('blade','gearbox','generator','converter',
                     'transformer','yaw_drive','pitch_bearing',
                     'cable_joint','main_shaft','hub')),
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                reserved_quantity INTEGER NOT NULL
                    CHECK (reserved_quantity >= 0),
                unit_mass_kg INTEGER NOT NULL CHECK (unit_mass_kg > 0),
                criticality TEXT NOT NULL CHECK (criticality IN
                    ('critical','major','minor')),
                min_stock INTEGER NOT NULL CHECK (min_stock >= 0),
                staged_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','staged','depleted','cancelled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (reserved_quantity <= quantity),
                CHECK (status <> 'staged' OR staged_on IS NOT NULL)
            )
            """,
            "CREATE INDEX ofl_staging_idx"
            " ON ofl_staging(base_id, status, component_kind)",
            """
            CREATE TABLE ofl_lifts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                base_id INTEGER NOT NULL REFERENCES ofl_bases(id),
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                component_kind TEXT NOT NULL CHECK (component_kind IN
                    ('blade','gearbox','generator','converter',
                     'transformer','yaw_drive','pitch_bearing',
                     'cable_joint','main_shaft','hub')),
                lift_on TEXT NOT NULL,
                mass_kg INTEGER NOT NULL CHECK (mass_kg > 0),
                rigging_kg INTEGER NOT NULL CHECK (rigging_kg >= 0),
                wind_limit_milli_ms INTEGER NOT NULL
                    CHECK (wind_limit_milli_ms > 0),
                forecast_wind_milli_ms INTEGER NOT NULL
                    CHECK (forecast_wind_milli_ms >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','approved','completed','cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('approved','completed')
                       OR approved_by IS NOT NULL),
                CHECK (status <> 'planned' OR approved_by IS NULL),
                CHECK (approved_on IS NULL OR approved_on <= lift_on)
            )
            """,
            "CREATE INDEX ofl_lifts_idx"
            " ON ofl_lifts(base_id, status, lift_on)",
            "CREATE INDEX ofl_lifts_asset_idx ON ofl_lifts(asset_id, status)",
            """
            CREATE TABLE ofl_mobilisations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                base_id INTEGER NOT NULL REFERENCES ofl_bases(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('annual_service','major_component','cable_repair',
                     'blade_campaign','substation','inspection')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                planned_turbines INTEGER NOT NULL
                    CHECK (planned_turbines > 0),
                technician_count INTEGER NOT NULL
                    CHECK (technician_count > 0),
                vessel_days INTEGER NOT NULL CHECK (vessel_days >= 0),
                helicopter_milli_hours INTEGER NOT NULL
                    CHECK (helicopter_milli_hours >= 0),
                budget_cents INTEGER NOT NULL CHECK (budget_cents > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','completed','cancelled')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (status NOT IN ('active','completed')
                       OR confirmed_by IS NOT NULL),
                CHECK (status <> 'draft' OR confirmed_by IS NULL),
                CHECK (confirmed_on IS NULL OR confirmed_on >= starts_on)
            )
            """,
            "CREATE INDEX ofl_mobilisations_idx"
            " ON ofl_mobilisations(base_id, status, starts_on)",
        ),
    ),
)
