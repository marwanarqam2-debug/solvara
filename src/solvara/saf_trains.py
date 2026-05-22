"""SAF synthesis trains: the reactors that make e-kerosene.

A train is one synthesis line at one site. It fixes the route
(Fischer-Tropsch, methanol-to-jet or alcohol-to-jet), the
catalyst the route runs on (cobalt or iron for Fischer-Tropsch,
zeolite for the jet-conversion routes -- the pairing is checked,
never assumed), nameplate capacity, the temperature ceiling the
route tolerates, operating pressure and the minimum mass yield a
batch must clear. The route also caps how much of the finished
fuel may be blended into Jet A: Fischer-Tropsch and
alcohol-to-jet product is certified to a half blend at this
plant, methanol-to-jet to three tenths. One live train reference
per site. Approval and retirement are second-person, and
retirement needs no unverified batch or assay left open. Child
figures are derived from batch and assay rows, never typed.

Distinct from e-fuel synthesis (ammonia/methanol) and green
hydrogen electrolysis: this train's product is a jet-range
liquid hydrocarbon, judged on fuel specification, not on gas
purity or ammonia tonnage.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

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


def require_range(label: str, value: int, low: int, high: int) -> None:
    """Shared numeric bound for the SAF registers."""
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"saf_{label}_out_of_range",
        )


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


get_train = entity.derived_presenter(train_row, present_train)
list_trains = entity.presenting_lister(
    "list_trains",
    _SELECT,
    _SPEC,
    "saf_trains.train_ref, saf_trains.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("route", "saf_trains.route", validate.choice_filter(ROUTES, "route")),
        (
            "catalyst_kind",
            "saf_trains.catalyst_kind",
            validate.choice_filter(CATALYSTS, "catalyst_kind"),
        ),
        ("status", "saf_trains.status", validate.choice_filter(TRAIN_STATUSES, "status")),
        ("train_ref", "saf_trains.train_ref", validate.optional_code),
    ),
    get_train,
)


def require_open_train(store: Store, code: str) -> Row:
    """Train row for child records; retired trains take none."""
    row = train_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"SAF train {code} is {row['status']}",
            code="saf_train_retired",
        )
    return row


def require_active_train(store: Store, code: str) -> Row:
    """Train row for a batch; only active trains synthesise."""
    row = require_open_train(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"SAF train {code} is {row['status']}; a batch needs an active train",
            code="saf_train_not_active",
        )
    return row


def add_train(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    train_ref: str,
    route: str,
    catalyst_kind: str,
    commissioned_on: str,
    capacity_kg_day: int,
    max_temp_milli_c: int,
    pressure_milli_bar: int,
    min_yield_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    route = validate.require_choice(route, ROUTES, "route")
    catalyst_kind = validate.require_choice(catalyst_kind, CATALYSTS, "catalyst_kind")
    train_ref = validate.require_code(train_ref, "train_ref")
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    require_range("capacity_kg_day", capacity_kg_day, 1, 10_000_000)
    require_range("max_temp_milli_c", max_temp_milli_c, 100_000, 500_000)
    require_range("pressure_milli_bar", pressure_milli_bar, 1_000, 100_000)
    require_range("min_yield_bp", min_yield_bp, 1_000, 9_000)
    if not catalyst_agrees(route, catalyst_kind):
        raise errors.ValidationError(
            f"catalyst {catalyst_kind} does not run on route {route}",
            code="saf_catalyst_route_mismatch",
        )
    ceiling = route_temp_ceiling_milli_c(route)
    if max_temp_milli_c > ceiling:
        raise errors.ValidationError(
            f"max_temp_milli_c {max_temp_milli_c} exceeds the {route} ceiling {ceiling}",
            code="saf_temp_above_route",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM saf_trains WHERE site_id = ?"
            " AND train_ref = ? AND status <> 'retired'",
            (site["id"], train_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live SAF train {clash['code']}" f" for {train_ref}",
                code="saf_train_duplicate_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="saf_trains",
            label="SAF train",
            values={
                "code": code,
                "site_id": site["id"],
                "train_ref": train_ref,
                "route": route,
                "catalyst_kind": catalyst_kind,
                "status": "draft",
                "commissioned_on": commissioned,
                "capacity_kg_day": capacity_kg_day,
                "max_temp_milli_c": max_temp_milli_c,
                "pressure_milli_bar": pressure_milli_bar,
                "min_yield_bp": min_yield_bp,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="saftrain.add",
            entity="saf_train",
            detail=f"{site_code} {route} {train_ref}",
            present_row=lambda s, c: get_train(s, c),
        )


def set_train_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, TRAIN_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = train_row(store, code)
        entity.check_transition("SAF train", code, str(row["status"]), target, TRAIN_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes commissioned_on {row['commissioned_on']}",
                    code="saf_train_activated_before_commissioned",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row, "created_by", actor, "SAF train", code, "registered", "approve it"
                )
                extra = {"approved_by": actor, "approved_on": day}
        if target == "retired":
            entity.second_person(
                row, "created_by", actor, "SAF train", code, "registered", "retire it"
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes commissioned_on {row['commissioned_on']}",
                    code="saf_train_retired_before_commissioned",
                )
            entity.require_no_blockers(
                store,
                row,
                "SAF train",
                (
                    (
                        "SELECT code FROM saf_batches"
                        " WHERE train_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified batch",
                        "saf_train_batches_unverified",
                    ),
                    (
                        "SELECT saf_assays.code FROM saf_assays"
                        " JOIN saf_batches"
                        "   ON saf_batches.id = saf_assays.batch_id"
                        " WHERE saf_batches.train_id = ?"
                        " AND saf_assays.status = 'recorded'"
                        " ORDER BY saf_assays.code LIMIT 1",
                        "unverified assay",
                        "saf_train_assays_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="saf_trains",
            label="SAF train",
            row=row,
            target=target,
            transitions=TRAIN_TRANSITIONS,
            audit_action="saftrain.status",
            entity="saf_train",
            extra=extra,
        )
        return get_train(store, code)


def active_share_bp(trains: list[Payload]) -> int | None:
    """Share of listed trains currently active, in bp."""
    active = sum(1 for row in trains if row["status"] == "active")
    return ratio_bp(active, len(trains))
