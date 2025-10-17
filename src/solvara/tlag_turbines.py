"""Lagoon turbines: bulb machines judged against the head band.

Each turbine states its kind, rated power, runner diameter and
the head it can work under -- minimum, rated and maximum --
which must sit inside the lagoon's own level span, because a
machine rated for more head than the basin can ever hold is a
typing error, not a design. The fleet together may not claim
more than the grid export cap, and the layout locks once the
lagoon leaves draft: adding or voiding a machine after
approval would rewrite the consented capacity. Installation
and commissioning are dated events recorded second-person
against the creator, and commissioning needs the lagoon
approved, so a draft basin cannot claim generating plant.
Specific power per runner area is derived, never typed.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import tlag_lagoons as lagoons
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import half_up_div, require_positive

TURBINE_KINDS = ("bulb", "rim", "straflo")
TURBINE_STATUSES = ("planned", "installed", "commissioned", "void")
TURBINE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("installed", "void"),
    "installed": ("commissioned",),
    "commissioned": (),
    "void": (),
}

_SELECT = (
    "SELECT tlag_turbines.*, tlag_lagoons.code AS lagoon_code,"
    " tlag_lagoons.status AS lagoon_status,"
    " tlag_lagoons.min_level_milli_m AS lagoon_min_level_milli_m,"
    " tlag_lagoons.max_level_milli_m AS lagoon_max_level_milli_m,"
    " tlag_lagoons.grid_export_cap_w AS grid_export_cap_w,"
    " sites.code AS site_code FROM tlag_turbines"
    " JOIN tlag_lagoons ON tlag_lagoons.id = tlag_turbines.lagoon_id"
    " JOIN sites ON sites.id = tlag_lagoons.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("lagoon", "lagoon_code"),
    ("site", "site_code"),
    "kind",
    "rated_w",
    entity.kw_field("rated_kw", "rated_w"),
    "runner_milli_m",
    entity.milli_field("runner_m", "runner_milli_m"),
    "min_head_milli_m",
    entity.milli_field("min_head_m", "min_head_milli_m"),
    "rated_head_milli_m",
    entity.milli_field("rated_head_m", "rated_head_milli_m"),
    "max_head_milli_m",
    entity.milli_field("max_head_m", "max_head_milli_m"),
    "status",
    "event_on",
    "event_by",
    "created_by",
    *entity.SPEC_TAIL,
)
turbine_row = entity.row_lookup(
    _SELECT, "tlag_turbines", "lagoon turbine", "tlag_turbine_not_found"
)


def specific_power_milli_w_m2(rated_w: int, runner_milli_m: int) -> int:
    """Rated watts per runner square metre, in milli-W/m2."""
    return half_up_div(rated_w * 4_000_000_000_000_000, 3_141_593 * runner_milli_m**2)


def present_turbine(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["head_band_milli_m"] = int(row["max_head_milli_m"]) - int(row["min_head_milli_m"])
    presented["specific_power_milli_w_m2"] = specific_power_milli_w_m2(
        int(row["rated_w"]), int(row["runner_milli_m"])
    )
    presented["lagoon_status"] = row["lagoon_status"]
    return presented


get_turbine = entity.derived_presenter(turbine_row, present_turbine)
list_turbines = entity.presenting_lister(
    "list_turbines",
    _SELECT,
    _SPEC,
    "tlag_turbines.code",
    (
        ("lagoon_code", "tlag_lagoons.code", validate.optional_code),
        ("kind", "tlag_turbines.kind", validate.choice_filter(TURBINE_KINDS, "kind")),
        ("status", "tlag_turbines.status", validate.choice_filter(TURBINE_STATUSES, "status")),
    ),
    get_turbine,
)


def add_turbine(
    store: Store,
    actor: str,
    *,
    code: str,
    lagoon_code: str,
    kind: str,
    rated_w: int,
    runner_milli_m: int,
    min_head_milli_m: int,
    rated_head_milli_m: int,
    max_head_milli_m: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, TURBINE_KINDS, "kind")
    require_positive(rated_w, "rated")
    require_positive(runner_milli_m, "runner")
    require_positive(min_head_milli_m, "min_head")
    require_positive(rated_head_milli_m, "rated_head")
    require_positive(max_head_milli_m, "max_head")
    if not min_head_milli_m < rated_head_milli_m <= max_head_milli_m:
        raise errors.ValidationError(
            "head band must satisfy min < rated <= max", code="tlag_bad_head_band"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        lagoon = lagoons.require_open_lagoon(store, lagoon_code)
        if lagoon["status"] != "draft":
            raise errors.ConflictError(
                f"tidal lagoon {lagoon_code} is {lagoon['status']};"
                " the turbine layout locked at approval",
                code="tlag_layout_locked",
            )
        span = int(lagoon["max_level_milli_m"]) - int(lagoon["min_level_milli_m"])
        if max_head_milli_m > span:
            raise errors.ValidationError(
                f"max head {max_head_milli_m} milli-m exceeds the lagoon"
                f" level span {span} milli-m",
                code="tlag_head_above_span",
            )
        totals = lagoons.fleet_totals(store, lagoon["id"])
        claimed = int(totals["turbine_capacity_w"]) + rated_w
        if claimed > int(lagoon["grid_export_cap_w"]):
            raise errors.ValidationError(
                f"turbine fleet would claim {claimed}W past the grid"
                f" export cap {lagoon['grid_export_cap_w']}W",
                code="tlag_fleet_above_grid_cap",
            )
        return entity.create_row(
            store,
            actor,
            table="tlag_turbines",
            label="lagoon turbine",
            values={
                "code": code,
                "lagoon_id": lagoon["id"],
                "kind": kind,
                "rated_w": rated_w,
                "runner_milli_m": runner_milli_m,
                "min_head_milli_m": min_head_milli_m,
                "rated_head_milli_m": rated_head_milli_m,
                "max_head_milli_m": max_head_milli_m,
                "status": "planned",
                "event_on": None,
                "event_by": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="tlagturbine.add",
            entity="tlag_turbine",
            detail=f"{kind} {rated_w}W in {lagoon_code}",
            present_row=lambda s, c: get_turbine(s, c),
        )


def set_turbine_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, TURBINE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = turbine_row(store, code)
        entity.check_transition(
            "lagoon turbine", code, str(row["status"]), target, TURBINE_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "void" and row["lagoon_status"] != "draft":
            raise errors.ConflictError(
                f"tidal lagoon {row['lagoon_code']} is {row['lagoon_status']};"
                " the turbine layout locked at approval",
                code="tlag_layout_locked",
            )
        if target in ("installed", "commissioned"):
            entity.second_person(
                row, "created_by", actor, "lagoon turbine", code, "planned", f"mark it {target}"
            )
            if row["event_on"] is not None and day < str(row["event_on"]):
                raise errors.ValidationError(
                    f"event_on {day} precedes the previous event {row['event_on']}",
                    code="tlag_event_out_of_order",
                )
            extra = {"event_on": day, "event_by": actor}
        if target == "commissioned" and row["lagoon_status"] not in (
            "approved",
            "operating",
        ):
            raise errors.ConflictError(
                f"tidal lagoon {row['lagoon_code']} is {row['lagoon_status']};"
                " commissioning needs it approved",
                code="tlag_lagoon_not_approved",
            )
        entity.apply_status_change(
            store,
            actor,
            table="tlag_turbines",
            label="lagoon turbine",
            row=row,
            target=target,
            transitions=TURBINE_TRANSITIONS,
            audit_action="tlagturbine.status",
            entity="tlag_turbine",
            extra=extra,
        )
        return get_turbine(store, code)
