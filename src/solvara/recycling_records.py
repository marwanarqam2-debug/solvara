"""Recycler contracts, end-of-life batches and material composition.

Split from ``recycling`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``recycling``, which
import surface.
"""

from __future__ import annotations

from solvara import assets, entity
from solvara.entity_lifecycle import DRAFT_STATUSES
from solvara.store import Row, Store

CONTRACT_SCOPES = ("panel", "turbine", "both")
CONTRACT_STATUSES = DRAFT_STATUSES
SOURCE_KINDS = (
    "panel",
    "turbine_blade",
    "turbine_nacelle",
    "inverter",
    "battery",
    "mounting",
    "other",
)
ORIGINS = ("end_of_life", "repowering", "damage", "decommissioning")
BATCH_STATUSES = (
    "collected",
    "stored",
    "in_transit",
    "at_recycler",
    "processing",
    "processed",
    "quarantined",
    "closed",
    "cancelled",
)
MATERIALS = (
    "glass",
    "silicon",
    "silver",
    "copper",
    "steel",
    "blade_composite",
    "aluminium",
    "plastic",
    "hazardous",
    "residue",
    "other",
)
COMPOSITION_STATUSES = ("declared", "verified")

CONTRACT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active",),
    "active": ("suspended", "expired", "terminated"),
    "suspended": ("active", "expired", "terminated"),
    "expired": (),
    "terminated": (),
}
BATCH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "collected": ("stored", "quarantined", "cancelled"),
    "stored": ("in_transit", "quarantined", "cancelled"),
    "in_transit": ("at_recycler", "quarantined"),
    "at_recycler": ("processing", "quarantined"),
    "processing": ("processed", "quarantined"),
    "processed": ("closed", "quarantined"),
    "quarantined": ("stored", "at_recycler", "processing", "cancelled"),
    "closed": (),
    "cancelled": (),
}
COMPOSITION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "declared": ("verified",),
    "verified": (),
}

# Which asset kinds a source kind may be retired from, when an asset
# is named. Mounting and other hardware may hang off any asset.
SOURCE_ASSET_KINDS: dict[str, tuple[str, ...]] = {
    "panel": ("solar_array",),
    "turbine_blade": ("wind_turbine",),
    "turbine_nacelle": ("wind_turbine",),
    "inverter": ("inverter",),
    "battery": ("battery",),
    "mounting": assets.ASSET_KINDS,
    "other": assets.ASSET_KINDS,
}
# Which contract scopes may take each source kind.
SOURCE_SCOPES: dict[str, tuple[str, ...]] = {
    "panel": ("panel", "both"),
    "inverter": ("panel", "both"),
    "turbine_blade": ("turbine", "both"),
    "turbine_nacelle": ("turbine", "both"),
    "battery": ("panel", "turbine", "both"),
    "mounting": ("panel", "turbine", "both"),
    "other": ("panel", "turbine", "both"),
}
# Dispositions that count as recovered material in the recovery rate.
RECOVERED_DISPOSITIONS = ("reused", "recycled")
# A batch may close once at most this share of input is unaccounted:
# weighbridge and moisture losses are real, a missing tenth is not.
CLOSE_TOLERANCE_BP = 200


def batch_input_grams(row: Row) -> int:
    """Input mass of a batch row: units times unit mass, exact grams."""
    return int(row["unit_count"]) * int(row["unit_mass_grams"])


def mass_balance(store: Store, batch_id: object) -> dict[str, int]:
    """Accounted mass of one batch by recovery state and disposition.

    Recorded (unverified) recovery counts toward the balance cap so
    two clerks cannot each book the same glass; only verified
    recovery counts toward the recovery rate and certificates.
    Rejected recovery counts toward neither.
    """
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " COALESCE(SUM(CASE WHEN status IN ('recorded','verified')"
            "   THEN mass_grams END), 0) AS accounted_grams,"
            " COALESCE(SUM(CASE WHEN status = 'verified'"
            "   THEN mass_grams END), 0) AS verified_grams,"
            " COALESCE(SUM(CASE WHEN status = 'verified'"
            "   AND disposition IN ('reused','recycled')"
            "   THEN mass_grams END), 0) AS recovered_grams,"
            " COALESCE(SUM(CASE WHEN status = 'verified'"
            "   AND disposition = 'landfill' THEN mass_grams END), 0)"
            "   AS landfill_grams,"
            " COALESCE(SUM(CASE WHEN status = 'verified'"
            "   AND disposition = 'energy_recovery' THEN mass_grams END), 0)"
            "   AS energy_grams,"
            " COALESCE(SUM(CASE WHEN status = 'verified'"
            "   AND disposition = 'hazardous_treatment'"
            "   THEN mass_grams END), 0) AS hazardous_grams,"
            " COALESCE(SUM(CASE WHEN status = 'verified'"
            "   THEN value_cents END), 0) AS verified_value_cents,"
            " COALESCE(SUM(CASE WHEN status = 'recorded'"
            "   THEN mass_grams END), 0) AS recorded_grams"
            " FROM material_recoveries WHERE batch_id = ?",
            (batch_id,),
        )
    )
    return {key: int(totals[key]) for key in totals}
