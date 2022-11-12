"""Table registry: insertion order and coded-table allowlist.

One list serves export/import ordering and the coded-table
allowlist, so a new table is registered exactly once.
"""

from __future__ import annotations

# Foreign-key-safe insertion order for the tables this version knows.
TABLE_ORDER = (
    "sites",
    "assets",
    "meters",
    "readings",
    "tariffs",
    "curtailments",
    "grid_agreements",
    "grid_limit_schedules",
    "grid_instructions",
    "settlements",
    "settlement_lines",
    "work_orders",
    "permits",
    "inspections",
    "faults",
    "outages",
    "crew_members",
    "certifications",
    "shifts",
    "spare_parts",
    "part_consumption",
    "stock_movements",
    "dispatch_plans",
    "forecasts",
    "contracts",
    "billing_periods",
    "decommission_plans",
    "decommission_steps",
    "telemetry_channels",
    "telemetry_samples",
    "price_indices",
    "index_values",
    "escalation_clauses",
    "settlement_disputes",
    "billing_adjustments",
    "maintenance_plans",
    "plan_occurrences",
    "safety_incidents",
    "corrective_actions",
    "access_permits",
    "warranties",
    "warranty_claims",
    "emission_factors",
    "alarm_rules",
    "alarms",
    "alarm_events",
    "land_leases",
    "lease_payments",
    "site_permits",
    "insurance_policies",
    "insurance_claims",
    "contractors",
    "work_assignments",
    "cost_entries",
    "budgets",
    "budget_allocations",
    "asset_links",
    "availability_guarantees",
    "suppliers",
    "supplier_parts",
    "purchase_orders",
    "purchase_lines",
    "goods_receipts",
    "receipt_lines",
    "documents",
    "users",
    "audit_log",
)

# Tables whose rows carry a unique operator-facing code: every table
# except child/ledger rows keyed by their parent.
UNCODED_TABLES = frozenset(
    {
        "readings",
        "settlement_lines",
        "part_consumption",
        "decommission_steps",
        "telemetry_samples",
        "index_values",
        "plan_occurrences",
        "alarm_events",
        "budget_allocations",
        "supplier_parts",
        "purchase_lines",
        "receipt_lines",
        "audit_log",
    }
)
CODED_TABLES = frozenset(TABLE_ORDER) - UNCODED_TABLES
