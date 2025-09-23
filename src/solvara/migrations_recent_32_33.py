"""Schema migrations (versions 32-33), split from ``migrations_recent_30_33``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_recent_30_33`` module without editing a statement;
``migrations_recent_30_33`` concatenates them back in version order.
"""

from __future__ import annotations

RECENT_32_33_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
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
    (
        33,
        (
            """
            CREATE TABLE recycling_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                recycler TEXT NOT NULL,
                facility TEXT NOT NULL,
                permit_ref TEXT NOT NULL,
                scope TEXT NOT NULL CHECK (scope IN ('panel','turbine','both')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                target_recovery_bp INTEGER NOT NULL
                    CHECK (target_recovery_bp > 0 AND target_recovery_bp <= 10000),
                gate_fee_cents_per_tonne INTEGER NOT NULL
                    CHECK (gate_fee_cents_per_tonne >= 0),
                hazardous_licensed INTEGER NOT NULL DEFAULT 0
                    CHECK (hazardous_licensed IN (0, 1)),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status = 'draft' OR approved_by IS NOT NULL)
            )
            """,
            "CREATE INDEX recycling_contracts_status_idx"
            " ON recycling_contracts(status, starts_on, ends_on)",
            """
            CREATE TABLE eol_batches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER REFERENCES assets(id),
                contract_id INTEGER REFERENCES recycling_contracts(id),
                source_kind TEXT NOT NULL CHECK (source_kind IN
                    ('panel','turbine_blade','turbine_nacelle','inverter',
                     'battery','mounting','other')),
                origin TEXT NOT NULL CHECK (origin IN
                    ('end_of_life','repowering','damage','decommissioning')),
                unit_count INTEGER NOT NULL CHECK (unit_count > 0),
                unit_mass_grams INTEGER NOT NULL CHECK (unit_mass_grams > 0),
                retired_on TEXT NOT NULL,
                assigned_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('collected','stored','in_transit','at_recycler',
                     'processing','processed','quarantined','closed',
                     'cancelled')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((contract_id IS NULL) = (assigned_on IS NULL)),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK (closed_on IS NULL OR closed_on >= retired_on)
            )
            """,
            "CREATE INDEX eol_batches_site_idx" " ON eol_batches(site_id, status, source_kind)",
            "CREATE INDEX eol_batches_contract_idx" " ON eol_batches(contract_id, status)",
            """
            CREATE TABLE batch_compositions (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES eol_batches(id),
                material TEXT NOT NULL CHECK (material IN
                    ('glass','silicon','silver','copper','steel',
                     'blade_composite','aluminium','plastic','hazardous',
                     'residue','other')),
                expected_mass_grams INTEGER NOT NULL
                    CHECK (expected_mass_grams > 0),
                status TEXT NOT NULL CHECK (status IN ('declared','verified')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (batch_id, material),
                CHECK ((status = 'declared') = (verified_by IS NULL)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL))
            )
            """,
            "CREATE INDEX batch_compositions_batch_idx"
            " ON batch_compositions(batch_id, material, status)",
            """
            CREATE TABLE material_recoveries (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES eol_batches(id),
                material TEXT NOT NULL CHECK (material IN
                    ('glass','silicon','silver','copper','steel',
                     'blade_composite','aluminium','plastic','hazardous',
                     'residue','other')),
                disposition TEXT NOT NULL CHECK (disposition IN
                    ('reused','recycled','energy_recovery','landfill',
                     'hazardous_treatment')),
                mass_grams INTEGER NOT NULL CHECK (mass_grams > 0),
                purity_bp INTEGER CHECK (purity_bp IS NULL
                    OR (purity_bp >= 0 AND purity_bp <= 10000)),
                price_cents_per_tonne INTEGER
                    CHECK (price_cents_per_tonne IS NULL
                        OR price_cents_per_tonne >= 0),
                value_cents INTEGER NOT NULL CHECK (value_cents >= 0),
                recovered_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','rejected')),
                created_by TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'recorded') = (decided_by IS NULL)),
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (decided_on IS NULL OR decided_on >= recovered_on),
                CHECK ((material = 'hazardous')
                    = (disposition = 'hazardous_treatment'))
            )
            """,
            "CREATE INDEX material_recoveries_batch_idx"
            " ON material_recoveries(batch_id, material, status)",
            """
            CREATE TABLE custody_transfers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES eol_batches(id),
                contract_id INTEGER NOT NULL
                    REFERENCES recycling_contracts(id),
                from_party TEXT NOT NULL,
                to_party TEXT NOT NULL,
                dispatched_on TEXT,
                received_on TEXT,
                dispatched_mass_grams INTEGER NOT NULL
                    CHECK (dispatched_mass_grams > 0),
                received_mass_grams INTEGER
                    CHECK (received_mass_grams IS NULL
                        OR received_mass_grams > 0),
                vehicle_ref TEXT NOT NULL DEFAULT '',
                seal_ref TEXT NOT NULL DEFAULT '',
                discrepancy_accepted INTEGER NOT NULL DEFAULT 0
                    CHECK (discrepancy_accepted IN (0, 1)),
                status TEXT NOT NULL CHECK (status IN
                    ('prepared','dispatched','received','rejected',
                     'cancelled')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (from_party != to_party),
                CHECK ((status IN ('dispatched','received','rejected'))
                    = (dispatched_on IS NOT NULL)),
                CHECK ((status = 'received') = (received_on IS NOT NULL)),
                CHECK ((received_on IS NULL)
                    = (received_mass_grams IS NULL)),
                CHECK ((received_on IS NULL) = (confirmed_by IS NULL)),
                CHECK (received_on IS NULL OR received_on >= dispatched_on)
            )
            """,
            "CREATE INDEX custody_transfers_batch_idx"
            " ON custody_transfers(batch_id, status, dispatched_on)",
            """
            CREATE TABLE hazardous_lots (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES eol_batches(id),
                hazard_class TEXT NOT NULL CHECK (hazard_class IN
                    ('lead','cadmium','selenium','oil','resin_dust',
                     'battery_electrolyte','other')),
                mass_grams INTEGER NOT NULL CHECK (mass_grams > 0),
                containment TEXT NOT NULL CHECK (containment IN
                    ('sealed_container','drum','ibc','bunded_area','other')),
                storage_location TEXT NOT NULL,
                identified_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('identified','contained','in_transit','treated',
                     'disposed','quarantined')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                disposal_ref TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status IN ('treated','disposed'))
                    = (closed_by IS NOT NULL)),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK (closed_on IS NULL OR closed_on >= identified_on),
                CHECK (status != 'disposed' OR disposal_ref != '')
            )
            """,
            "CREATE INDEX hazardous_lots_batch_idx"
            " ON hazardous_lots(batch_id, status, hazard_class)",
            """
            CREATE TABLE recycled_certificates (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES eol_batches(id),
                contract_id INTEGER NOT NULL
                    REFERENCES recycling_contracts(id),
                issuer TEXT NOT NULL,
                issued_on TEXT NOT NULL,
                input_mass_grams INTEGER NOT NULL
                    CHECK (input_mass_grams > 0),
                accounted_mass_grams INTEGER NOT NULL
                    CHECK (accounted_mass_grams >= 0),
                recovered_mass_grams INTEGER NOT NULL
                    CHECK (recovered_mass_grams >= 0),
                recovery_rate_bp INTEGER NOT NULL
                    CHECK (recovery_rate_bp >= 0
                        AND recovery_rate_bp <= 10000),
                recycled_content_bp INTEGER NOT NULL
                    CHECK (recycled_content_bp >= 0
                        AND recycled_content_bp <= 10000),
                meets_target INTEGER NOT NULL CHECK (meets_target IN (0, 1)),
                status TEXT NOT NULL CHECK (status IN
                    ('issued','verified','revoked')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                revoked_by TEXT,
                revoked_on TEXT,
                revoke_reason TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (recovered_mass_grams <= accounted_mass_grams),
                CHECK (accounted_mass_grams <= input_mass_grams),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'revoked') = (revoked_by IS NOT NULL)),
                CHECK ((revoked_by IS NULL) = (revoked_on IS NULL)),
                CHECK (status != 'revoked' OR revoke_reason != ''),
                CHECK (verified_on IS NULL OR verified_on >= issued_on),
                CHECK (revoked_on IS NULL OR revoked_on >= issued_on)
            )
            """,
            "CREATE INDEX recycled_certificates_batch_idx"
            " ON recycled_certificates(batch_id, status, issued_on)",
        ),
    ),
)
