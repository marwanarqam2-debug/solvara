"""Schema migrations (version 47), split from ``migrations_recent_46_48``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_recent_46_48`` module without editing a statement;
``migrations_recent_46_48`` concatenates them back in version order.
"""

from __future__ import annotations

RECENT_47_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        47,
        (
            """
            CREATE TABLE pvm_lines (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                technology TEXT NOT NULL CHECK (technology IN
                    ('mono_perc','topcon','hjt','backcontact','thin_film')),
                capacity_modules_per_day INTEGER NOT NULL
                    CHECK (capacity_modules_per_day > 0),
                target_yield_bp INTEGER NOT NULL
                    CHECK (target_yield_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                opened_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status = 'draft' OR opened_on IS NOT NULL
                    OR status = 'retired')
            )
            """,
            "CREATE INDEX pvm_lines_site_idx ON pvm_lines(site_id, status)",
            """
            CREATE TABLE pvm_stations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL REFERENCES pvm_lines(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('cell_sorting','stringer','layup','laminator',
                     'framing','junction_box','flash_test',
                     'el_inspection','packing')),
                sequence INTEGER NOT NULL CHECK (sequence > 0),
                throughput_per_hour INTEGER NOT NULL
                    CHECK (throughput_per_hour > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE UNIQUE INDEX pvm_stations_sequence_idx"
            " ON pvm_stations(line_id, sequence) WHERE status != 'retired'",
            "CREATE INDEX pvm_stations_line_idx ON pvm_stations(line_id, status)",
            """
            CREATE TABLE pvm_batches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL REFERENCES pvm_lines(id),
                model TEXT NOT NULL,
                module_power_w INTEGER NOT NULL CHECK (module_power_w > 0),
                planned_modules INTEGER NOT NULL CHECK (planned_modules > 0),
                warranty_years INTEGER NOT NULL
                    CHECK (warranty_years BETWEEN 1 AND 40),
                degradation_bp_per_year INTEGER NOT NULL
                    CHECK (degradation_bp_per_year BETWEEN 0 AND 1000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_production','qc_hold','completed',
                     'shipped','closed','cancelled')),
                started_on TEXT,
                completed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status IN ('planned','cancelled'))
                    = (started_on IS NULL)),
                CHECK ((status IN ('completed','shipped','closed'))
                    = (completed_on IS NOT NULL)),
                CHECK (completed_on IS NULL OR completed_on >= started_on)
            )
            """,
            "CREATE INDEX pvm_batches_line_idx ON pvm_batches(line_id, status)",
            """
            CREATE TABLE pvm_flash_tests (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES pvm_batches(id),
                station_id INTEGER NOT NULL REFERENCES pvm_stations(id),
                tested_on TEXT NOT NULL,
                sample_modules INTEGER NOT NULL CHECK (sample_modules > 0),
                passed_modules INTEGER NOT NULL CHECK (passed_modules >= 0),
                failed_modules INTEGER NOT NULL CHECK (failed_modules >= 0),
                mean_power_w INTEGER NOT NULL CHECK (mean_power_w > 0),
                min_power_w INTEGER NOT NULL CHECK (min_power_w > 0),
                max_power_w INTEGER NOT NULL CHECK (max_power_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (passed_modules + failed_modules = sample_modules),
                CHECK (min_power_w <= mean_power_w
                    AND mean_power_w <= max_power_w),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= tested_on)
            )
            """,
            "CREATE INDEX pvm_flash_batch_idx" " ON pvm_flash_tests(batch_id, status, tested_on)",
            """
            CREATE TABLE pvm_defects (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES pvm_batches(id),
                station_id INTEGER REFERENCES pvm_stations(id),
                defect_class TEXT NOT NULL CHECK (defect_class IN
                    ('microcrack','snail_trail','delamination','hot_spot',
                     'solder_joint','cell_mismatch','frame_damage',
                     'junction_box','glass_break','pid','other')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                disposition TEXT NOT NULL CHECK (disposition IN
                    ('rework','scrap','use_as_is','return_to_supplier')),
                status TEXT NOT NULL CHECK (status IN
                    ('open','contained','resolved','closed')),
                detected_on TEXT NOT NULL,
                resolved_by TEXT,
                resolved_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((resolved_by IS NULL) = (resolved_on IS NULL)),
                CHECK ((status IN ('resolved','closed'))
                    = (resolved_by IS NOT NULL)),
                CHECK (resolved_on IS NULL OR resolved_on >= detected_on)
            )
            """,
            "CREATE INDEX pvm_defects_batch_idx" " ON pvm_defects(batch_id, status, defect_class)",
            """
            CREATE TABLE pvm_certifications (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES pvm_batches(id),
                standard TEXT NOT NULL CHECK (standard IN
                    ('iec_61215','iec_61730','ul_61730','iec_61701',
                     'iec_62716','iec_62804','iec_61215_2')),
                cert_body TEXT NOT NULL,
                certificate_no TEXT NOT NULL UNIQUE,
                issued_on TEXT NOT NULL,
                expires_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','withdrawn')),
                approved_by TEXT,
                approved_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (expires_on > issued_on),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status = 'draft' OR approved_by IS NOT NULL
                    OR status = 'withdrawn'),
                CHECK (approved_on IS NULL OR approved_on >= issued_on)
            )
            """,
            "CREATE INDEX pvm_certs_batch_idx"
            " ON pvm_certifications(batch_id, status, expires_on)",
            """
            CREATE TABLE pvm_shipments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES pvm_batches(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                modules INTEGER NOT NULL CHECK (modules > 0),
                carrier TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','dispatched','in_transit','delivered',
                     'rejected','cancelled')),
                shipped_on TEXT,
                delivered_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status IN ('planned','cancelled'))
                    = (shipped_on IS NULL)),
                CHECK ((status IN ('delivered','rejected'))
                    = (delivered_on IS NOT NULL)),
                CHECK (delivered_on IS NULL OR delivered_on >= shipped_on)
            )
            """,
            "CREATE INDEX pvm_shipments_batch_idx" " ON pvm_shipments(batch_id, status)",
            "CREATE INDEX pvm_shipments_site_idx" " ON pvm_shipments(site_id, status)",
            """
            CREATE TABLE pvm_claims (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES pvm_batches(id),
                shipment_id INTEGER REFERENCES pvm_shipments(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                claim_type TEXT NOT NULL CHECK (claim_type IN
                    ('product_warranty','performance_degradation',
                     'shipping_damage','connector','fire_safety','other')),
                modules_affected INTEGER NOT NULL
                    CHECK (modules_affected > 0),
                reported_on TEXT NOT NULL,
                measured_loss_bp INTEGER
                    CHECK (measured_loss_bp IS NULL
                        OR measured_loss_bp BETWEEN 0 AND 10000),
                claim_amount_cents INTEGER NOT NULL
                    CHECK (claim_amount_cents >= 0),
                approved_amount_cents INTEGER
                    CHECK (approved_amount_cents IS NULL
                        OR approved_amount_cents >= 0),
                remedy TEXT NOT NULL DEFAULT 'none' CHECK (remedy IN
                    ('none','replace','repair','refund','credit')),
                rma_code TEXT UNIQUE,
                status TEXT NOT NULL CHECK (status IN
                    ('submitted','under_review','approved','rejected',
                     'rma_issued','replaced','closed')),
                decided_by TEXT,
                decided_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (claim_type != 'performance_degradation'
                    OR measured_loss_bp IS NOT NULL),
                CHECK (approved_amount_cents IS NULL
                    OR approved_amount_cents <= claim_amount_cents),
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (status IN ('submitted','under_review')
                    OR decided_by IS NOT NULL),
                CHECK (decided_on IS NULL OR decided_on >= reported_on),
                CHECK (status NOT IN ('rma_issued','replaced')
                    OR rma_code IS NOT NULL)
            )
            """,
            "CREATE INDEX pvm_claims_batch_idx ON pvm_claims(batch_id, status)",
            "CREATE INDEX pvm_claims_site_idx ON pvm_claims(site_id, status)",
            """
            CREATE TABLE pvm_scorecards (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
                period TEXT NOT NULL CHECK (length(period) = 7),
                lots_received INTEGER NOT NULL CHECK (lots_received > 0),
                lots_rejected INTEGER NOT NULL CHECK (lots_rejected >= 0),
                defect_ppm INTEGER NOT NULL
                    CHECK (defect_ppm BETWEEN 0 AND 1000000),
                on_time_bp INTEGER NOT NULL
                    CHECK (on_time_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                confirmed_by TEXT,
                confirmed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (lots_rejected <= lots_received),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'draft') = (confirmed_by IS NULL))
            )
            """,
            "CREATE UNIQUE INDEX pvm_scorecards_period_idx"
            " ON pvm_scorecards(supplier_id, period)",
            "CREATE INDEX pvm_scorecards_supplier_idx"
            " ON pvm_scorecards(supplier_id, status, period)",
        ),
    ),
)
