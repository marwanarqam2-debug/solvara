"""Schema migrations (versions 26-29), split from ``migrations_final``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_final`` module without editing a statement;
``migrations_final`` concatenates them back in version order.
"""

from __future__ import annotations

FINAL_26_29_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        26,
        (
            """
            CREATE TABLE ancillary_products (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                kind TEXT NOT NULL CHECK (kind IN
                    ('frequency_response','reserve','reactive_power','black_start')),
                region TEXT NOT NULL,
                name TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('active','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ancillary_products_region_idx"
            " ON ancillary_products(region, kind, status)",
            """
            CREATE TABLE service_enrollments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                product_id INTEGER NOT NULL REFERENCES ancillary_products(id),
                capacity_w INTEGER NOT NULL CHECK (capacity_w > 0),
                availability_price_micro_cents_per_kw_h INTEGER NOT NULL
                    CHECK (availability_price_micro_cents_per_kw_h >= 0),
                utilisation_price_micro_cents_per_kw_h INTEGER NOT NULL
                    CHECK (utilisation_price_micro_cents_per_kw_h >= 0),
                penalty_bp INTEGER NOT NULL DEFAULT 0
                    CHECK (penalty_bp >= 0 AND penalty_bp <= 10000),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX service_enrollments_site_idx"
            " ON service_enrollments(site_id, product_id, status, starts_on)",
            "CREATE INDEX service_enrollments_product_idx"
            " ON service_enrollments(product_id, status, ends_on)",
            """
            CREATE TABLE service_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                enrollment_id INTEGER NOT NULL REFERENCES service_enrollments(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                instructed_w INTEGER NOT NULL CHECK (instructed_w > 0),
                delivered_w INTEGER CHECK (delivered_w IS NULL OR delivered_w >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('instructed','delivered','failed','verified')),
                created_by TEXT NOT NULL,
                recorded_by TEXT,
                verified_by TEXT,
                verified_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((status = 'instructed') = (delivered_w IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (status != 'failed' OR delivered_w = 0)
            )
            """,
            "CREATE INDEX service_events_enrollment_idx"
            " ON service_events(enrollment_id, status, starts_at)",
            "CREATE INDEX service_events_window_idx" " ON service_events(starts_at, status)",
        ),
    ),
    (
        27,
        (
            """
            CREATE TABLE asset_valuations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                as_of TEXT NOT NULL,
                method TEXT NOT NULL CHECK (method IN
                    ('straight_line','declining_balance','replacement_cost')),
                cost_cents INTEGER NOT NULL CHECK (cost_cents > 0),
                residual_cents INTEGER NOT NULL CHECK (residual_cents >= 0),
                useful_life_months INTEGER NOT NULL
                    CHECK (useful_life_months > 0 AND useful_life_months <= 600),
                age_months INTEGER NOT NULL CHECK (age_months >= 0),
                accumulated_depreciation_cents INTEGER NOT NULL
                    CHECK (accumulated_depreciation_cents >= 0),
                impairment_cents INTEGER NOT NULL DEFAULT 0
                    CHECK (impairment_cents >= 0),
                longest_open_fault_days INTEGER NOT NULL DEFAULT 0
                    CHECK (longest_open_fault_days >= 0),
                book_value_cents INTEGER NOT NULL CHECK (book_value_cents >= 0),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (asset_id, as_of, method),
                CHECK (residual_cents <= cost_cents),
                CHECK (book_value_cents >= residual_cents
                    AND book_value_cents <= cost_cents),
                CHECK (accumulated_depreciation_cents + impairment_cents
                    + book_value_cents = cost_cents)
            )
            """,
            "CREATE INDEX asset_valuations_asset_idx" " ON asset_valuations(asset_id, as_of)",
            """
            CREATE TABLE repowering_projects (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                title TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','in_progress','completed','cancelled')),
                capex_cents INTEGER NOT NULL CHECK (capex_cents > 0),
                expected_uplift_bp INTEGER NOT NULL
                    CHECK (expected_uplift_bp >= 0
                        AND expected_uplift_bp <= 50000),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_at TEXT,
                completed_by TEXT,
                completed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'completed') = (completed_by IS NOT NULL)),
                CHECK ((approved_by IS NULL) = (approved_at IS NULL))
            )
            """,
            "CREATE INDEX repowering_projects_site_idx" " ON repowering_projects(site_id, status)",
            """
            CREATE TABLE repowering_assets (
                id INTEGER PRIMARY KEY,
                project_id INTEGER NOT NULL REFERENCES repowering_projects(id),
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                action TEXT NOT NULL CHECK (action IN
                    ('replace','refurbish','retire')),
                old_rated_w INTEGER NOT NULL CHECK (old_rated_w > 0),
                new_rated_w INTEGER NOT NULL CHECK (new_rated_w >= 0),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE (project_id, asset_id),
                CHECK ((action = 'retire') = (new_rated_w = 0))
            )
            """,
            "CREATE INDEX repowering_assets_asset_idx"
            " ON repowering_assets(asset_id, project_id)",
        ),
    ),
    (
        28,
        (
            """
            CREATE TABLE carbon_projects (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                standard TEXT NOT NULL CHECK (standard IN
                    ('vcs','gold_standard','article_6','other')),
                project_type TEXT NOT NULL CHECK (project_type IN
                    ('renewable_energy','avoidance','removal')),
                vintage_start INTEGER NOT NULL
                    CHECK (vintage_start BETWEEN 1990 AND 2100),
                vintage_end INTEGER NOT NULL
                    CHECK (vintage_end BETWEEN 1990 AND 2100),
                expected_annual_tco2e INTEGER NOT NULL
                    CHECK (expected_annual_tco2e > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('registered','validated','verified','suspended','closed')),
                validator TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (vintage_end >= vintage_start)
            )
            """,
            "CREATE INDEX carbon_projects_site_idx" " ON carbon_projects(site_id, status)",
            """
            CREATE TABLE credit_batches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                project_id INTEGER NOT NULL REFERENCES carbon_projects(id),
                vintage_year INTEGER NOT NULL
                    CHECK (vintage_year BETWEEN 1990 AND 2100),
                quantity_tco2e INTEGER NOT NULL CHECK (quantity_tco2e > 0),
                serial_start INTEGER NOT NULL CHECK (serial_start > 0),
                serial_end INTEGER NOT NULL CHECK (serial_end >= serial_start),
                status TEXT NOT NULL CHECK (status IN
                    ('issued','available','partially_retired','retired',
                     'transferred_out')),
                issued_on TEXT NOT NULL,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (serial_end - serial_start + 1 = quantity_tco2e)
            )
            """,
            "CREATE INDEX credit_batches_project_idx"
            " ON credit_batches(project_id, vintage_year, status)",
            "CREATE INDEX credit_batches_serial_idx" " ON credit_batches(serial_start, serial_end)",
            """
            CREATE TABLE credit_transfers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES credit_batches(id),
                quantity_tco2e INTEGER NOT NULL CHECK (quantity_tco2e > 0),
                counterparty TEXT NOT NULL,
                transfer_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('pending','approved','completed','rejected')),
                requested_by TEXT NOT NULL,
                approved_by TEXT,
                decided_on TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((approved_by IS NULL) = (decided_on IS NULL)),
                CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
                CHECK (status NOT IN ('approved','completed')
                    OR approved_by IS NOT NULL)
            )
            """,
            "CREATE INDEX credit_transfers_batch_idx"
            " ON credit_transfers(batch_id, status, transfer_on)",
            """
            CREATE TABLE credit_retirements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES credit_batches(id),
                quantity_tco2e INTEGER NOT NULL CHECK (quantity_tco2e > 0),
                beneficiary TEXT NOT NULL,
                purpose TEXT NOT NULL CHECK (purpose IN
                    ('offset','compliance','voluntary')),
                retired_on TEXT NOT NULL,
                certificate_ref TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK (status IN ('recorded','cancelled')),
                recorded_by TEXT NOT NULL,
                cancelled_by TEXT,
                cancelled_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'cancelled') = (cancelled_by IS NOT NULL)),
                CHECK ((cancelled_by IS NULL) = (cancelled_on IS NULL))
            )
            """,
            "CREATE INDEX credit_retirements_batch_idx"
            " ON credit_retirements(batch_id, status, retired_on)",
            """
            CREATE TABLE emissions_inventory (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                period TEXT NOT NULL,
                scope INTEGER NOT NULL CHECK (scope IN (1, 2, 3)),
                category TEXT NOT NULL,
                tco2e_milli INTEGER NOT NULL CHECK (tco2e_milli >= 0),
                methodology TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL CHECK (status IN
                    ('draft','verified','locked')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (site_id, period, scope, category),
                CHECK ((status = 'draft') = (verified_by IS NULL)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL))
            )
            """,
            "CREATE INDEX emissions_inventory_site_idx"
            " ON emissions_inventory(site_id, period, scope, status)",
        ),
    ),
    (
        29,
        (
            """
            CREATE TABLE ot_devices (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('inverter_controller','rtu','scada_server','network_switch')),
                firmware_version TEXT NOT NULL,
                ip_ref TEXT NOT NULL DEFAULT '',
                zone TEXT NOT NULL CHECK (zone IN
                    ('field','control','operations','dmz')),
                status TEXT NOT NULL CHECK (status IN
                    ('active','isolated','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE UNIQUE INDEX ot_devices_ip_ref_idx" " ON ot_devices(ip_ref) WHERE ip_ref != ''",
            "CREATE INDEX ot_devices_asset_idx ON ot_devices(asset_id, kind, status)",
            "CREATE INDEX ot_devices_zone_idx ON ot_devices(zone, status, kind)",
            """
            CREATE TABLE firmware_releases (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                device_kind TEXT NOT NULL CHECK (device_kind IN
                    ('inverter_controller','rtu','scada_server','network_switch')),
                version TEXT NOT NULL,
                released_on TEXT NOT NULL,
                critical INTEGER NOT NULL DEFAULT 0 CHECK (critical IN (0, 1)),
                status TEXT NOT NULL CHECK (status IN ('available','withdrawn')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (device_kind, version)
            )
            """,
            "CREATE INDEX firmware_releases_kind_idx"
            " ON firmware_releases(device_kind, status, released_on)",
            """
            CREATE TABLE vulnerabilities (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                device_kind TEXT NOT NULL CHECK (device_kind IN
                    ('inverter_controller','rtu','scada_server','network_switch')),
                title TEXT NOT NULL,
                affected_versions TEXT NOT NULL,
                cvss_bp INTEGER NOT NULL CHECK (cvss_bp >= 0 AND cvss_bp <= 10000),
                severity TEXT NOT NULL CHECK (severity IN
                    ('none','low','medium','high','critical')),
                disclosed_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('open','patched','mitigated','accepted')),
                created_by TEXT NOT NULL,
                accepted_by TEXT,
                accepted_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'accepted') = (accepted_by IS NOT NULL)),
                CHECK ((accepted_by IS NULL) = (accepted_at IS NULL)),
                CHECK ((cvss_bp = 0) = (severity = 'none')),
                CHECK (severity != 'critical' OR cvss_bp >= 9000),
                CHECK (severity != 'high' OR (cvss_bp >= 7000 AND cvss_bp < 9000)),
                CHECK (severity != 'medium' OR (cvss_bp >= 4000 AND cvss_bp < 7000)),
                CHECK (severity != 'low' OR (cvss_bp > 0 AND cvss_bp < 4000))
            )
            """,
            "CREATE INDEX vulnerabilities_kind_idx"
            " ON vulnerabilities(device_kind, status, severity, disclosed_on)",
            """
            CREATE TABLE patch_campaigns (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                device_kind TEXT NOT NULL CHECK (device_kind IN
                    ('inverter_controller','rtu','scada_server','network_switch')),
                target_version TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','in_progress','completed','cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_at TEXT,
                completed_by TEXT,
                completed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'completed') = (completed_by IS NOT NULL)),
                CHECK ((approved_by IS NULL) = (approved_at IS NULL)),
                CHECK ((completed_by IS NULL) = (completed_at IS NULL))
            )
            """,
            "CREATE INDEX patch_campaigns_kind_idx"
            " ON patch_campaigns(device_kind, status, target_version)",
            """
            CREATE TABLE campaign_devices (
                id INTEGER PRIMARY KEY,
                campaign_id INTEGER NOT NULL REFERENCES patch_campaigns(id),
                device_id INTEGER NOT NULL REFERENCES ot_devices(id),
                status TEXT NOT NULL CHECK (status IN
                    ('pending','patched','failed','skipped')),
                from_version TEXT NOT NULL,
                to_version TEXT,
                patched_by TEXT,
                patched_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (campaign_id, device_id),
                CHECK ((status = 'patched') = (patched_by IS NOT NULL)),
                CHECK ((patched_by IS NULL) = (patched_at IS NULL)),
                CHECK ((status = 'patched') = (to_version IS NOT NULL))
            )
            """,
            "CREATE INDEX campaign_devices_device_idx"
            " ON campaign_devices(device_id, status, campaign_id)",
        ),
    ),
)
