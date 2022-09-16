"""Later schema migrations (versions 8+), split from schema.py.

Append-only like the early migrations; schema.py concatenates
both tuples in version order and contiguity is checked on apply.
"""

from __future__ import annotations

LATE_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        8,
        (
            """
            CREATE TABLE forecasts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                source TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('active','superseded')),
                revision INTEGER NOT NULL CHECK (revision > 0),
                issued_at TEXT NOT NULL,
                valid_from TEXT NOT NULL,
                valid_to TEXT NOT NULL,
                expected_wh INTEGER NOT NULL CHECK (expected_wh >= 0),
                expected_peak_w INTEGER NOT NULL DEFAULT 0
                    CHECK (expected_peak_w >= 0),
                confidence_bp INTEGER NOT NULL
                    CHECK (confidence_bp >= 0 AND confidence_bp <= 10000),
                availability_bp INTEGER NOT NULL DEFAULT 10000
                    CHECK (availability_bp >= 0 AND availability_bp <= 10000),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                CHECK (valid_to > valid_from),
                CHECK (issued_at <= valid_from)
            )
            """,
            "CREATE INDEX forecasts_site_idx ON forecasts(site_id, source, valid_from)",
        ),
    ),
    (
        9,
        (
            """
            CREATE TABLE contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                counterparty TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('ppa','offtake','lease','service')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                billing_cycle TEXT NOT NULL
                    CHECK (billing_cycle IN ('monthly','quarterly','annual')),
                payment_terms_days INTEGER NOT NULL DEFAULT 30
                    CHECK (payment_terms_days >= 0 AND payment_terms_days <= 365),
                fixed_fee_cents INTEGER NOT NULL DEFAULT 0
                    CHECK (fixed_fee_cents >= 0),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX contracts_site_idx ON contracts(site_id, kind, status)",
            """
            CREATE TABLE billing_periods (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL REFERENCES contracts(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                due_on TEXT NOT NULL,
                status TEXT NOT NULL
                    CHECK (status IN ('open','invoiced','paid','void')),
                fixed_fee_cents INTEGER NOT NULL CHECK (fixed_fee_cents >= 0),
                settlement_cents INTEGER,
                amount_cents INTEGER,
                paid_cents INTEGER NOT NULL DEFAULT 0 CHECK (paid_cents >= 0),
                partial INTEGER NOT NULL DEFAULT 0 CHECK (partial IN (0, 1)),
                invoiced_at TEXT,
                invoiced_by TEXT,
                paid_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                UNIQUE (contract_id, period_start)
            )
            """,
            "CREATE INDEX billing_periods_contract_idx"
            " ON billing_periods(contract_id, period_start)",
        ),
    ),
    (
        10,
        (
            """
            CREATE TABLE decommission_plans (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                status TEXT NOT NULL
                    CHECK (status IN ('in_progress','completed','cancelled')),
                reason TEXT NOT NULL,
                started_by TEXT NOT NULL,
                approved_by TEXT,
                completed_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX decommission_plans_asset_idx" " ON decommission_plans(asset_id, status)",
            """
            CREATE TABLE decommission_steps (
                id INTEGER PRIMARY KEY,
                plan_id INTEGER NOT NULL REFERENCES decommission_plans(id),
                step TEXT NOT NULL CHECK (step IN
                    ('isolate','make_safe','remove','dispose_or_recycle','restore_site')),
                position INTEGER NOT NULL CHECK (position > 0),
                status TEXT NOT NULL CHECK (status IN ('pending','completed')),
                completed_by TEXT,
                completed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                UNIQUE (plan_id, step),
                UNIQUE (plan_id, position)
            )
            """,
        ),
    ),
    (
        11,
        (
            "ALTER TABLE spare_parts ADD COLUMN reorder_point INTEGER NOT NULL DEFAULT 0"
            " CHECK (reorder_point >= 0)",
            """
            CREATE TABLE stock_movements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                part_id INTEGER NOT NULL REFERENCES spare_parts(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('receipt','issue','return','adjustment')),
                quantity_delta INTEGER NOT NULL CHECK (quantity_delta != 0),
                work_order_id INTEGER REFERENCES work_orders(id),
                asset_id INTEGER REFERENCES assets(id),
                note TEXT NOT NULL DEFAULT '',
                actor TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX stock_movements_part_site_idx"
            " ON stock_movements(part_id, site_id, id)",
        ),
    ),
    (
        12,
        (
            """
            CREATE TABLE grid_agreements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                operator TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                export_limit_w INTEGER NOT NULL CHECK (export_limit_w > 0),
                import_limit_w INTEGER NOT NULL DEFAULT 0
                    CHECK (import_limit_w >= 0),
                ramp_limit_w_per_min INTEGER NOT NULL DEFAULT 0
                    CHECK (ramp_limit_w_per_min >= 0),
                voltage_v INTEGER NOT NULL DEFAULT 0 CHECK (voltage_v >= 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX grid_agreements_site_idx"
            " ON grid_agreements(site_id, status, starts_on)",
            """
            CREATE TABLE grid_limit_schedules (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                agreement_id INTEGER NOT NULL REFERENCES grid_agreements(id),
                label TEXT NOT NULL DEFAULT '',
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                export_limit_w INTEGER NOT NULL CHECK (export_limit_w >= 0),
                created_at TEXT NOT NULL,
                CHECK (ends_at > starts_at)
            )
            """,
            "CREATE INDEX grid_schedules_agreement_idx"
            " ON grid_limit_schedules(agreement_id, starts_at)",
            """
            CREATE TABLE grid_instructions (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                agreement_id INTEGER REFERENCES grid_agreements(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('curtailment','limit_change','disconnect','reconnect')),
                status TEXT NOT NULL CHECK (status IN
                    ('issued','acknowledged','complied','verified',
                     'rejected','cancelled')),
                issued_at TEXT NOT NULL,
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                limit_w INTEGER CHECK (limit_w IS NULL OR limit_w >= 0),
                reason TEXT NOT NULL DEFAULT '',
                acknowledged_by TEXT,
                acknowledged_at TEXT,
                complied_by TEXT,
                complied_at TEXT,
                curtailment_code TEXT,
                verified_by TEXT,
                verified_at TEXT,
                measured_peak_w INTEGER
                    CHECK (measured_peak_w IS NULL OR measured_peak_w >= 0),
                rejection_reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at)
            )
            """,
            "CREATE INDEX grid_instructions_site_idx"
            " ON grid_instructions(site_id, status, starts_at)",
        ),
    ),
    (
        13,
        (
            """
            CREATE TABLE telemetry_channels (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('power','energy','voltage','current','temperature',
                     'irradiance','wind_speed','soc','frequency')),
                unit TEXT NOT NULL,
                group_label TEXT NOT NULL DEFAULT '',
                sample_interval_seconds INTEGER NOT NULL
                    CHECK (sample_interval_seconds > 0),
                min_milli INTEGER,
                max_milli INTEGER,
                status TEXT NOT NULL CHECK (status IN ('active','retired')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (min_milli IS NULL OR max_milli IS NULL
                       OR max_milli > min_milli)
            )
            """,
            "CREATE INDEX telemetry_channels_asset_idx"
            " ON telemetry_channels(asset_id, kind, status)",
            """
            CREATE TABLE telemetry_samples (
                id INTEGER PRIMARY KEY,
                channel_id INTEGER NOT NULL REFERENCES telemetry_channels(id),
                at TEXT NOT NULL,
                value_milli INTEGER NOT NULL,
                quality TEXT NOT NULL
                    CHECK (quality IN ('good','suspect','bad')),
                source TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE (channel_id, at)
            )
            """,
            "CREATE INDEX telemetry_samples_channel_idx" " ON telemetry_samples(channel_id, at)",
        ),
    ),
    (
        14,
        (
            """
            CREATE TABLE price_indices (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                publisher TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE index_values (
                id INTEGER PRIMARY KEY,
                index_id INTEGER NOT NULL REFERENCES price_indices(id),
                period TEXT NOT NULL,
                value_milli INTEGER NOT NULL CHECK (value_milli > 0),
                created_at TEXT NOT NULL,
                UNIQUE (index_id, period)
            )
            """,
            "CREATE INDEX index_values_period_idx ON index_values(index_id, period)",
            """
            CREATE TABLE escalation_clauses (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL REFERENCES contracts(id),
                index_id INTEGER NOT NULL REFERENCES price_indices(id),
                base_period TEXT NOT NULL,
                base_value_milli INTEGER NOT NULL CHECK (base_value_milli > 0),
                cap_bp INTEGER CHECK (cap_bp IS NULL OR cap_bp >= 0),
                floor_bp INTEGER CHECK (floor_bp IS NULL OR floor_bp <= 0),
                applies_to TEXT NOT NULL
                    CHECK (applies_to IN ('fixed_fee','tariff_price')),
                status TEXT NOT NULL CHECK (status IN ('active','ended')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX escalation_contract_idx" " ON escalation_clauses(contract_id, status)",
            """
            CREATE TABLE settlement_disputes (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                settlement_id INTEGER NOT NULL REFERENCES settlements(id),
                status TEXT NOT NULL CHECK (status IN
                    ('open','under_review','accepted','rejected','resolved')),
                reason TEXT NOT NULL,
                disputed_cents INTEGER NOT NULL CHECK (disputed_cents > 0),
                raised_by TEXT NOT NULL,
                reviewed_by TEXT,
                resolution TEXT NOT NULL DEFAULT '',
                adjustment_cents INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX disputes_settlement_idx" " ON settlement_disputes(settlement_id, status)",
            """
            CREATE TABLE billing_adjustments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                billing_period_id INTEGER NOT NULL
                    REFERENCES billing_periods(id),
                dispute_id INTEGER REFERENCES settlement_disputes(id),
                kind TEXT NOT NULL CHECK (kind IN ('credit','debit')),
                amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
                reason TEXT NOT NULL,
                status TEXT NOT NULL
                    CHECK (status IN ('draft','approved','applied','rejected')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                applied_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX adjustments_period_idx"
            " ON billing_adjustments(billing_period_id, status)",
        ),
    ),
    (
        15,
        (
            """
            CREATE TABLE maintenance_plans (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                title TEXT NOT NULL,
                interval_days INTEGER CHECK (interval_days IS NULL OR interval_days > 0),
                interval_months INTEGER
                    CHECK (interval_months IS NULL OR interval_months > 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT,
                lead_days INTEGER NOT NULL DEFAULT 7 CHECK (lead_days >= 0),
                priority TEXT NOT NULL DEFAULT 'normal'
                    CHECK (priority IN ('low','normal','high','critical')),
                requires_permit INTEGER NOT NULL DEFAULT 0
                    CHECK (requires_permit IN (0, 1)),
                estimated_hours_milli INTEGER NOT NULL DEFAULT 0
                    CHECK (estimated_hours_milli >= 0),
                assigned_to TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL
                    CHECK (status IN ('active','paused','ended')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((interval_days IS NULL) != (interval_months IS NULL))
            )
            """,
            "CREATE INDEX plans_asset_idx ON maintenance_plans(asset_id, status)",
            """
            CREATE TABLE plan_occurrences (
                id INTEGER PRIMARY KEY,
                plan_id INTEGER NOT NULL REFERENCES maintenance_plans(id),
                work_order_id INTEGER NOT NULL REFERENCES work_orders(id),
                due_on TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (plan_id, due_on),
                UNIQUE (work_order_id)
            )
            """,
            "CREATE INDEX occurrences_due_idx ON plan_occurrences(due_on)",
        ),
    ),
    (
        16,
        (
            """
            CREATE TABLE safety_incidents (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER REFERENCES assets(id),
                fault_id INTEGER REFERENCES faults(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('injury','near_miss','equipment','environmental','security')),
                severity TEXT NOT NULL
                    CHECK (severity IN ('minor','major','critical')),
                occurred_at TEXT NOT NULL,
                description TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('reported','investigating','actions_pending','closed')),
                reported_by TEXT NOT NULL,
                investigator TEXT NOT NULL DEFAULT '',
                root_cause TEXT NOT NULL DEFAULT '',
                closed_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX incidents_site_idx ON safety_incidents(site_id, status)",
            """
            CREATE TABLE corrective_actions (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                incident_id INTEGER NOT NULL REFERENCES safety_incidents(id),
                title TEXT NOT NULL,
                owner TEXT NOT NULL,
                due_on TEXT NOT NULL,
                status TEXT NOT NULL
                    CHECK (status IN ('open','done','verified','cancelled')),
                completed_by TEXT NOT NULL DEFAULT '',
                completed_at TEXT,
                verified_by TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX actions_incident_idx" " ON corrective_actions(incident_id, status)",
            """
            CREATE TABLE access_permits (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                visitor_name TEXT NOT NULL,
                company TEXT NOT NULL DEFAULT '',
                kind TEXT NOT NULL
                    CHECK (kind IN ('visitor','contractor','delivery')),
                host TEXT NOT NULL,
                escort_name TEXT NOT NULL DEFAULT '',
                induction_completed INTEGER NOT NULL DEFAULT 0
                    CHECK (induction_completed IN (0, 1)),
                valid_from TEXT NOT NULL,
                valid_to TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('requested','approved','checked_in','checked_out',
                     'denied','cancelled')),
                requested_by TEXT NOT NULL,
                approved_by TEXT NOT NULL DEFAULT '',
                checked_in_at TEXT,
                checked_out_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX access_site_idx ON access_permits(site_id, status)",
        ),
    ),
    (
        17,
        (
            """
            CREATE TABLE warranties (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                asset_id INTEGER NOT NULL REFERENCES assets(id),
                provider TEXT NOT NULL,
                kind TEXT NOT NULL
                    CHECK (kind IN ('parts','labour','full','performance')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                claim_limit_cents INTEGER
                    CHECK (claim_limit_cents IS NULL OR claim_limit_cents > 0),
                status TEXT NOT NULL CHECK (status IN ('active','void')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX warranties_asset_idx ON warranties(asset_id, status)",
            """
            CREATE TABLE warranty_claims (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                warranty_id INTEGER NOT NULL REFERENCES warranties(id),
                fault_id INTEGER REFERENCES faults(id),
                title TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','submitted','approved','rejected','settled','withdrawn')),
                claimed_cents INTEGER NOT NULL CHECK (claimed_cents > 0),
                approved_cents INTEGER
                    CHECK (approved_cents IS NULL OR approved_cents >= 0),
                submitted_by TEXT NOT NULL DEFAULT '',
                decided_by TEXT NOT NULL DEFAULT '',
                decision_note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX claims_warranty_idx ON warranty_claims(warranty_id, status)",
            """
            CREATE TABLE emission_factors (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                region TEXT NOT NULL,
                kg_co2e_per_mwh_milli INTEGER NOT NULL
                    CHECK (kg_co2e_per_mwh_milli >= 0),
                valid_from TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX emission_region_idx" " ON emission_factors(region, valid_from)",
        ),
    ),
    (
        20,
        (
            """
            CREATE TABLE contractors (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('oem','epc','om_provider','specialist','general')),
                contact_email TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL
                    CHECK (status IN ('active','suspended','terminated')),
                day_rate_cents INTEGER NOT NULL DEFAULT 0
                    CHECK (day_rate_cents >= 0),
                hourly_rate_cents INTEGER NOT NULL DEFAULT 0
                    CHECK (hourly_rate_cents >= 0),
                insurance_expiry_on TEXT,
                rating_bp INTEGER CHECK (rating_bp IS NULL
                    OR (rating_bp >= 0 AND rating_bp <= 10000)),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX contractors_status_idx ON contractors(status, kind)",
            """
            CREATE TABLE work_assignments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                work_order_id INTEGER NOT NULL REFERENCES work_orders(id),
                contractor_id INTEGER NOT NULL REFERENCES contractors(id),
                role TEXT NOT NULL CHECK (role IN
                    ('lead','support','specialist','supervisor')),
                starts_on TEXT NOT NULL,
                ends_on TEXT,
                status TEXT NOT NULL
                    CHECK (status IN ('active','completed','cancelled')),
                assigned_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on IS NULL OR ends_on > starts_on)
            )
            """,
            "CREATE INDEX assignments_contractor_idx" " ON work_assignments(contractor_id, status)",
            "CREATE INDEX assignments_work_idx" " ON work_assignments(work_order_id, status)",
            """
            CREATE TABLE cost_entries (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                work_order_id INTEGER NOT NULL REFERENCES work_orders(id),
                contractor_id INTEGER REFERENCES contractors(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('labour','parts','equipment','travel','other')),
                description TEXT NOT NULL,
                quantity_milli INTEGER NOT NULL CHECK (quantity_milli > 0),
                unit_rate_cents INTEGER NOT NULL CHECK (unit_rate_cents >= 0),
                amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('estimated','actual','approved','void')),
                incurred_on TEXT NOT NULL,
                created_by TEXT NOT NULL,
                approved_by TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX cost_work_idx ON cost_entries(work_order_id, status)",
            "CREATE INDEX cost_contractor_idx" " ON cost_entries(contractor_id, status)",
            "CREATE INDEX cost_incurred_idx ON cost_entries(incurred_on, status)",
            """
            CREATE TABLE budgets (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER REFERENCES sites(id),
                year INTEGER NOT NULL CHECK (year >= 2000 AND year <= 2100),
                created_by TEXT NOT NULL,
                approved_by TEXT NOT NULL DEFAULT '',
                amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
                status TEXT NOT NULL
                    CHECK (status IN ('draft','approved','locked')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX budgets_year_idx ON budgets(year, site_id, status)",
            """
            CREATE TABLE budget_allocations (
                id INTEGER PRIMARY KEY,
                budget_id INTEGER NOT NULL REFERENCES budgets(id),
                category TEXT NOT NULL CHECK (category IN
                    ('labour','parts','contractors','insurance','land','other')),
                month INTEGER NOT NULL CHECK (month >= 1 AND month <= 12),
                amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (budget_id, category, month)
            )
            """,
            "CREATE INDEX allocations_budget_idx"
            " ON budget_allocations(budget_id, category, month)",
        ),
    ),
)
