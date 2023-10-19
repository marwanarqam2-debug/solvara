"""Grazing rotations on dual-use plots, split from ``agri_ops``.

Rotations move livestock through paddocks on livestock/mixed plots
under a per-type stocking-density cap, with no two live rotations on
one plot at once; head-days and density are derived, never stored.
"""

from __future__ import annotations

from solvara import agri_ops, agrivoltaics, entity, errors, land_ops, validate
from solvara.agri_ops import ROTATION_STATUSES, ROTATION_TRANSITIONS, STOCKING_CAPS_MILLI
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, require_positive

_ROTATION_SPEC: entity.Spec = (
    "code",
    ("plot", "plot_code"),
    ("site", "site_code"),
    "paddock",
    "livestock_type",
    "head_count",
    "starts_on",
    "ends_on",
    "status",
    "created_by",
    "completed_by",
    "completed_on",
    *entity.SPEC_TAIL,
)
rotation_row = entity.row_lookup(
    agri_ops.plot_select("grazing_rotations"), "grazing_rotations", "grazing rotation"
)


def stocking_milli(head_count: int, area_milli_ha: int) -> int:
    """Head per hectare in milli-head, half-up."""
    return half_up_div(head_count * 1_000_000, area_milli_ha)


def present_rotation(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _ROTATION_SPEC)
    density = stocking_milli(int(row["head_count"]), int(row["plot_area_milli_ha"]))
    presented["stocking_milli_head_ha"] = density
    presented["stocking_cap_milli_head_ha"] = STOCKING_CAPS_MILLI[str(row["livestock_type"])]
    presented["within_cap"] = density <= STOCKING_CAPS_MILLI[str(row["livestock_type"])]
    presented["term_days"] = (
        parse_day(str(row["ends_on"])) - parse_day(str(row["starts_on"]))
    ).days
    presented["head_days"] = int(row["head_count"]) * int(presented["term_days"])  # type: ignore[arg-type]
    return presented


get_rotation = entity.derived_presenter(rotation_row, present_rotation)

list_rotations = entity.presenting_lister(
    "list_rotations",
    agri_ops.plot_select("grazing_rotations"),
    _ROTATION_SPEC,
    "grazing_rotations.starts_on, grazing_rotations.code",
    (
        ("plot_code", "dual_use_plots.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "grazing_rotations.status",
            validate.choice_filter(ROTATION_STATUSES, "status"),
        ),
        (
            "livestock_type",
            "grazing_rotations.livestock_type",
            validate.choice_filter(land_ops.LIVESTOCK_TYPES, "livestock_type"),
        ),
    ),
    get_rotation,
)


def add_rotation(
    store: Store,
    actor: str,
    *,
    code: str,
    plot_code: str,
    paddock: str,
    livestock_type: str,
    head_count: int,
    starts_on: str,
    ends_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    paddock = validate.require_name(paddock, "paddock", max_len=80)
    livestock_type = validate.require_choice(
        livestock_type, land_ops.LIVESTOCK_TYPES, "livestock_type"
    )
    require_positive(head_count, "head_count")
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    if ends <= starts:
        raise errors.ValidationError(
            f"ends_on {ends} must be after starts_on {starts}", code="bad_period"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plot = agrivoltaics.require_active_plot(store, plot_code)
        if plot["plot_kind"] == "crop":
            raise errors.ConflictError(
                f"dual-use plot {plot_code} is crop-only; it takes no grazing rotations",
                code="plot_not_livestock",
            )
        density = stocking_milli(head_count, int(plot["area_milli_ha"]))
        cap = STOCKING_CAPS_MILLI[livestock_type]
        if density > cap:
            raise errors.ValidationError(
                f"stocking {density} milli-head/ha exceeds the {livestock_type}"
                f" cap of {cap} on plot {plot_code}",
                code="stocking_over_cap",
            )
        clash = store.fetch_one(
            "SELECT code FROM grazing_rotations WHERE plot_id = ?"
            " AND status IN ('planned','active')"
            " AND starts_on < ? AND ? < ends_on ORDER BY code LIMIT 1",
            (plot["id"], ends.isoformat(), starts.isoformat()),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"grazing rotation overlaps live rotation {clash['code']}" f" on plot {plot_code}",
                code="rotation_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="grazing_rotations",
            label="grazing rotation",
            values={
                "code": code,
                "plot_id": plot["id"],
                "paddock": paddock,
                "livestock_type": livestock_type,
                "head_count": head_count,
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="grazerot.add",
            entity="grazing_rotation",
            detail=f"{head_count} {livestock_type} in {paddock} {starts}..{ends}",
            present_row=lambda s, c: get_rotation(s, c),
        )


def set_rotation_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, ROTATION_STATUSES, "status")
    day = parse_day(on, "completed_on").isoformat() if on else None
    with store.transaction():
        row = rotation_row(store, code)
        entity.check_transition(
            "grazing rotation", code, str(row["status"]), target, ROTATION_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "completed":
            completed_on = day or str(row["ends_on"])
            if completed_on < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"completed_on {completed_on} precedes starts_on {row['starts_on']}",
                    code="completed_before_start",
                )
            extra = {"completed_by": actor, "completed_on": completed_on}
        entity.apply_status_change(
            store,
            actor,
            table="grazing_rotations",
            label="grazing rotation",
            row=row,
            target=target,
            transitions=ROTATION_TRANSITIONS,
            audit_action="grazerot.status",
            entity="grazing_rotation",
            extra=extra,
        )
        return get_rotation(store, code)
