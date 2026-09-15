"""Schema migrations (versions 32-33), split from ``migrations_recent_30_33``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_recent_30_33`` module without editing a statement;
``migrations_recent_30_33`` concatenates them back in version order.
"""

from __future__ import annotations

from solvara.migrations_recent_33 import RECENT_33_MIGRATIONS

_RECENT_32_33_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        32,
        (
            """
            CREATE TABLE land_parcels (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                area_milli_ha INTEGER NOT NULL CHECK (area_milli_ha > 0),
                current_use TEXT NOT NULL CHECK (current_use IN
                    ('array','grazing','habitat','access','other')),
                land_grade TEXT NOT NULL CHECK (land_grade IN
                    ('1','2','3a','3b','4','5')),
                acquired_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('acquired','managed','restoration','returned')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX land_parcels_site_idx" " ON land_parcels(site_id, status, current_use)",
            """
            CREATE TABLE habitat_units (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                parcel_id INTEGER NOT NULL REFERENCES land_parcels(id),
                habitat_type TEXT NOT NULL CHECK (habitat_type IN
                    ('grassland','woodland','wetland','hedgerow','other')),
                baseline_units_milli INTEGER NOT NULL
                    CHECK (baseline_units_milli >= 0),
                current_units_milli INTEGER NOT NULL
                    CHECK (current_units_milli >= 0),
                target_units_milli INTEGER NOT NULL
                    CHECK (target_units_milli >= baseline_units_milli),
                condition TEXT NOT NULL CHECK (condition IN
                    ('poor','moderate','good')),
                status TEXT NOT NULL CHECK (status IN
                    ('baseline','managed','achieved','failed')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status != 'achieved'
                    OR current_units_milli >= target_units_milli)
            )
            """,
            "CREATE INDEX habitat_units_parcel_idx"
            " ON habitat_units(parcel_id, status, habitat_type)",
            """
            CREATE TABLE biodiversity_surveys (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                parcel_id INTEGER NOT NULL REFERENCES land_parcels(id),
                survey_on TEXT NOT NULL,
                surveyor TEXT NOT NULL,
                species_count INTEGER NOT NULL CHECK (species_count >= 0),
                method TEXT NOT NULL CHECK (method IN
                    ('transect','quadrat','point_count','camera_trap','other')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','verified','locked')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                notable_species TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'draft') = (verified_by IS NULL)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL))
            )
            """,
            "CREATE INDEX biodiversity_surveys_parcel_idx"
            " ON biodiversity_surveys(parcel_id, survey_on, status)",
            """
            CREATE TABLE land_works (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                parcel_id INTEGER NOT NULL REFERENCES land_parcels(id),
                work_type TEXT NOT NULL CHECK (work_type IN
                    ('seeding','planting','fencing','drainage',
                     'grazing_rotation','other')),
                planned_on TEXT NOT NULL,
                completed_on TEXT,
                contractor TEXT NOT NULL,
                cost_cents INTEGER NOT NULL CHECK (cost_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'completed') = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK (completed_on IS NULL OR completed_on >= planned_on)
            )
            """,
            "CREATE INDEX land_works_parcel_idx" " ON land_works(parcel_id, status, planned_on)",
            """
            CREATE TABLE community_funds (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                annual_amount_cents INTEGER NOT NULL
                    CHECK (annual_amount_cents > 0),
                currency TEXT NOT NULL DEFAULT 'USD',
                start_year INTEGER NOT NULL
                    CHECK (start_year BETWEEN 1990 AND 2100),
                status TEXT NOT NULL CHECK (status IN
                    ('active','paused','closed')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX community_funds_site_idx"
            " ON community_funds(site_id, status, start_year)",
            """
            CREATE TABLE community_grants (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                fund_id INTEGER NOT NULL REFERENCES community_funds(id),
                beneficiary TEXT NOT NULL,
                purpose TEXT NOT NULL,
                amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                application_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('applied','approved','rejected','paid')),
                created_by TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                paid_by TEXT,
                paid_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'applied') = (decided_by IS NULL)),
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK ((status = 'paid') = (paid_by IS NOT NULL)),
                CHECK ((paid_by IS NULL) = (paid_on IS NULL)),
                CHECK (decided_on IS NULL OR decided_on >= application_on),
                CHECK (paid_on IS NULL OR paid_on >= decided_on)
            )
            """,
            "CREATE INDEX community_grants_fund_idx"
            " ON community_grants(fund_id, status, application_on)",
            """
            CREATE TABLE grazing_agreements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                parcel_id INTEGER NOT NULL REFERENCES land_parcels(id),
                grazier TEXT NOT NULL,
                livestock_type TEXT NOT NULL CHECK (livestock_type IN
                    ('sheep','cattle','goats','horses','pigs','other')),
                head_count INTEGER NOT NULL CHECK (head_count > 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                rent_cents INTEGER NOT NULL CHECK (rent_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX grazing_agreements_parcel_idx"
            " ON grazing_agreements(parcel_id, status, starts_on)",
        ),
    ),
)

RECENT_32_33_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _RECENT_32_33_MIGRATIONS + RECENT_33_MIGRATIONS
)
