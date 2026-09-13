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

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.report_rows import share_checker
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day

from solvara.saf_trains_records import (
    ROUTES as ROUTES,
    CATALYSTS as CATALYSTS,
    TRAIN_STATUSES as TRAIN_STATUSES,
    TRAIN_TRANSITIONS as TRAIN_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    ROUTE_CATALYSTS as ROUTE_CATALYSTS,
    ROUTE_MAX_TEMP_MILLI_C as ROUTE_MAX_TEMP_MILLI_C,
    ROUTE_BLEND_CAP_BP as ROUTE_BLEND_CAP_BP,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    train_row as train_row,
    require_range as require_range,
    route_blend_cap_bp as route_blend_cap_bp,
    route_temp_ceiling_milli_c as route_temp_ceiling_milli_c,
    catalyst_agrees as catalyst_agrees,
    train_totals as train_totals,
    present_train as present_train,
)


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


require_open_train = entity.status_guard(
    train_row, "SAF train", forbidden={"retired": ("saf_train_retired", "is retired")}
)
require_active_train = entity.status_guard(
    train_row,
    "SAF train",
    forbidden={"retired": ("saf_train_retired", "is retired")},
    required=("active", "saf_train_not_active", "; a batch needs an active train"),
)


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


active_share_bp = share_checker("status", "active")
