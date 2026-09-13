"""SAF synthesis trains: the reactors that make e-kerosene.

Split from ``saf_trains`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``saf_trains``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store

ROUTES = ("fischer_tropsch", "methanol_to_jet", "alcohol_to_jet")
CATALYSTS = ("cobalt", "iron", "zeolite")
TRAIN_STATUSES = ("draft", "active", "suspended", "retired")
TRAIN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
ROUTE_CATALYSTS: dict[str, tuple[str, ...]] = {
    "fischer_tropsch": ("cobalt", "iron"),
    "methanol_to_jet": ("zeolite",),
    "alcohol_to_jet": ("zeolite",),
}
# Highest reactor temperature each route tolerates, milli-C.
ROUTE_MAX_TEMP_MILLI_C = {
    "fischer_tropsch": 350_000,
    "methanol_to_jet": 450_000,
    "alcohol_to_jet": 400_000,
}
# Plant blend certification cap per route, bp of finished blend.
ROUTE_BLEND_CAP_BP = {
    "fischer_tropsch": 5_000,
    "methanol_to_jet": 3_000,
    "alcohol_to_jet": 5_000,
}

_SELECT = (
    "SELECT saf_trains.*, sites.code AS site_code"
    " FROM saf_trains"
    " JOIN sites ON sites.id = saf_trains.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "train_ref",
    "route",
    "catalyst_kind",
    "status",
    "commissioned_on",
    "capacity_kg_day",
    "max_temp_milli_c",
    entity.milli_field("max_temp_c", "max_temp_milli_c"),
    "pressure_milli_bar",
    entity.milli_field("pressure_bar", "pressure_milli_bar"),
    "min_yield_bp",
    entity.bp_field("min_yield_percent", "min_yield_bp"),
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
train_row = entity.row_lookup(_SELECT, "saf_trains", "SAF train", "saf_train_not_found")


require_range = validate.range_checker("saf")


def route_blend_cap_bp(route: str) -> int:
    """Blend share cap the route is certified to, in bp."""
    return ROUTE_BLEND_CAP_BP[validate.require_choice(route, ROUTES, "route")]


def route_temp_ceiling_milli_c(route: str) -> int:
    """Highest reactor temperature the route tolerates."""
    return ROUTE_MAX_TEMP_MILLI_C[validate.require_choice(route, ROUTES, "route")]


def catalyst_agrees(route: str, catalyst_kind: str) -> bool:
    """Whether the catalyst belongs on the route at all."""
    chosen = validate.require_choice(route, ROUTES, "route")
    catalyst = validate.require_choice(catalyst_kind, CATALYSTS, "catalyst_kind")
    return catalyst in ROUTE_CATALYSTS[chosen]


def train_totals(store: Store, train_id: object) -> Row:
    """Child-record figures derived from batch and assay rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM saf_batches"
            "   WHERE train_id = ? AND status <> 'void') AS batches,"
            " (SELECT COUNT(*) FROM saf_batches"
            "   WHERE train_id = ? AND status = 'verified')"
            "   AS verified_batches,"
            " (SELECT COUNT(*) FROM saf_batches"
            "   WHERE train_id = ? AND status = 'recorded')"
            "   AS unverified_batches,"
            " (SELECT COALESCE(SUM(output_kg_milli), 0)"
            "   FROM saf_batches"
            "   WHERE train_id = ? AND status = 'verified')"
            "   AS verified_output_kg_milli,"
            " (SELECT COUNT(*) FROM saf_batches"
            "   WHERE train_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_batches,"
            " (SELECT MAX(produced_on) FROM saf_batches"
            "   WHERE train_id = ? AND status <> 'void')"
            "   AS last_produced_on,"
            " (SELECT COUNT(*) FROM saf_assays"
            "   JOIN saf_batches ON saf_batches.id = saf_assays.batch_id"
            "   WHERE saf_batches.train_id = ?"
            "   AND saf_assays.status <> 'void') AS assays,"
            " (SELECT COUNT(*) FROM saf_assays"
            "   JOIN saf_batches ON saf_batches.id = saf_assays.batch_id"
            "   WHERE saf_batches.train_id = ?"
            "   AND saf_assays.status = 'recorded')"
            "   AS unverified_assays,"
            " (SELECT COUNT(*) FROM saf_assays"
            "   JOIN saf_batches ON saf_batches.id = saf_assays.batch_id"
            "   WHERE saf_batches.train_id = ?"
            "   AND saf_assays.status <> 'void'"
            "   AND saf_assays.result = 'fail') AS failed_assays",
            (train_id,) * 9,
        )
    )


def present_train(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = train_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "batches",
            "verified_batches",
            "unverified_batches",
            "verified_output_kg_milli",
            "failed_batches",
            "assays",
            "unverified_assays",
            "failed_assays",
        )
    )
    presented["last_produced_on"] = totals["last_produced_on"]
    presented["blend_cap_bp"] = route_blend_cap_bp(str(row["route"]))
    presented["unverified_count"] = int(totals["unverified_batches"]) + int(
        totals["unverified_assays"]
    )
    return presented
