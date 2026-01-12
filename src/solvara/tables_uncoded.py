"""Uncoded tables: child and ledger rows keyed by their parent.

Split from tables.py at the coded/uncoded seam: that module
owns the foreign-key-safe insertion order, while the set of
tables whose rows carry no unique operator-facing code lives
here so neither module crosses the 500-line layout guard as
new domains register their tables.
"""

from __future__ import annotations

# Tables whose rows carry a unique operator-facing code: every table
# except child/ledger rows keyed by their parent.
UNCODED_TABLES = frozenset(
    {
        "readings",
        "settlement_lines",
        "part_consumption",
        "decommission_steps",
        "repowering_assets",
        "campaign_devices",
        "telemetry_samples",
        "index_values",
        "plan_occurrences",
        "alarm_events",
        "budget_allocations",
        "supplier_parts",
        "purchase_lines",
        "receipt_lines",
        "pack_lines",
        "cs_bill_credits",
        "retrofit_package_measures",
        "sl_batch_modules",
        "audit_log",
    }
)
