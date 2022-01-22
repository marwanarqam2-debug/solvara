"""Append-only schema migrations.

Each entry is (version, statements). Migrations are contiguity-checked
and applied atomically, statement by statement, inside one transaction.
Never edit a shipped migration; add the next version instead.
"""

from __future__ import annotations

MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        1,
        (
            """
            CREATE TABLE audit_log (
                id INTEGER PRIMARY KEY,
                at TEXT NOT NULL,
                actor TEXT NOT NULL,
                action TEXT NOT NULL,
                entity TEXT NOT NULL,
                entity_code TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT ''
            )
            """,
            "CREATE INDEX audit_log_entity_idx ON audit_log(entity, entity_code, id)",
            """
            CREATE TABLE sites (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('solar','wind','hybrid','storage')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','commissioning','operating','suspended','decommissioned')),
                grid_limit_w INTEGER NOT NULL CHECK (grid_limit_w >= 0),
                timezone TEXT NOT NULL DEFAULT 'UTC',
                commissioned_on TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE assets (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('solar_array','wind_turbine','battery','inverter')),
                name TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','installed','operating','maintenance','faulted',
                     'curtailed','decommissioned')),
                rated_power_w INTEGER NOT NULL CHECK (rated_power_w > 0),
                capacity_wh INTEGER NOT NULL DEFAULT 0 CHECK (capacity_wh >= 0),
                installed_on TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX assets_site_idx ON assets(site_id, status)",
        ),
    ),
)

SCHEMA_VERSION = MIGRATIONS[-1][0]
