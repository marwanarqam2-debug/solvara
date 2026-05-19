"""Latest table registry entries, split from tables.py.

The registry grows one domain per round; the newest entries
live here so no registry module exceeds the layout cap.
Order is foreign-key-safe and continues tables.TABLE_ORDER.
"""

from __future__ import annotations

LATEST_TABLE_ORDER = (
    "gtes_units",
    "gtes_cycles",
    "gtes_audits",
    "gtes_checks",
    "gtes_tests",
    "go_accounts",
    "go_issuances",
    "go_transfers",
    "go_cancellations",
    "go_statements",
    "wec_devices",
    "wec_moorings",
    "wec_pto_systems",
    "wec_pto_tests",
    "wec_survival_events",
    "solcast_stations",
    "solcast_calibrations",
    "solcast_runs",
    "solcast_scores",
    "solcast_alerts",
    "cspt_towers",
    "cspt_calibrations",
    "cspt_stress_checks",
    "cspt_flux_maps",
    "egs_wells",
    "egs_stages",
    "egs_monitors",
    "egs_seismic_events",
    "egs_flow_tests",
    "ofs_foundations",
    "ofs_surveys",
    "ofs_rock_placements",
    "ofs_cable_protections",
    "giga_channels",
    "giga_racks",
    "giga_grades",
    "giga_safety_checks",
    "dri_shafts",
    "dri_supplies",
    "dri_lots",
    "dri_safety_checks",
    "dac_contactors",
    "dac_regenerations",
    "dac_purity_assays",
    "dac_ageing_assays",
    "users",
    "audit_log",
)
