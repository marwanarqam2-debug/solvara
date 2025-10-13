"""Repowering turbine positions: old machines out, new in.

Each row is one position in the swap: an old turbine on its
existing foundation, or a new turbine reusing, extending or
replacing a foundation. Rated power, rotor diameter and hub
height must agree with each other -- blade-tip clearance of at
least three metres, specific power inside the band real rotors
are built to -- and the new layout together may not claim more
than the project's grid export cap. The layout locks once the
project is approved. Removal, installation and commissioning
are not typed here: completing the matching dismantle, crane
lift or commissioning work moves the turbine in the same
transaction, so a turbine can never claim an event no work
recorded. Only voiding a planned position is direct, and only
while the project is still draft.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import wrp_projects as projects
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import half_up_div, require_positive

TURBINE_ROLES = ("old", "new")
FOUNDATIONS = ("existing", "reused", "extended", "new")
TURBINE_STATUSES = ("planned", "removed", "installed", "commissioned", "void")
TURBINE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("removed", "installed", "void"),
    "removed": (),
    "installed": ("commissioned",),
    "commissioned": (),
    "void": (),
}
MIN_CLEARANCE_MILLI_M = 3000
MIN_SPECIFIC_MILLI_W_M2 = 80_000
MAX_SPECIFIC_MILLI_W_M2 = 700_000

_SELECT = (
    "SELECT wrp_turbines.*, wrp_projects.code AS project_code,"
    " wrp_projects.status AS project_status,"
    " wrp_projects.starts_on AS project_starts_on,"
    " wrp_projects.grid_export_cap_w AS grid_export_cap_w,"
    " sites.code AS site_code FROM wrp_turbines"
    " JOIN wrp_projects ON wrp_projects.id = wrp_turbines.project_id"
    " JOIN sites ON sites.id = wrp_projects.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("project", "project_code"),
    ("site", "site_code"),
    "role",
    "model",
    "rated_w",
    entity.kw_field("rated_kw", "rated_w"),
    "rotor_milli_m",
    entity.milli_field("rotor_m", "rotor_milli_m"),
    "hub_milli_m",
    entity.milli_field("hub_m", "hub_milli_m"),
    "foundation",
    "status",
    "event_on",
    "event_by",
    "created_by",
    *entity.SPEC_TAIL,
)
turbine_row = entity.row_lookup(
    _SELECT, "wrp_turbines", "repowering turbine", "wrp_turbine_not_found"
)


def specific_power_milli_w_m2(rated_w: int, rotor_milli_m: int) -> int:
    """Rated watts per swept square metre, in milli-W/m2."""
    return half_up_div(rated_w * 4_000_000_000_000_000, 3_141_593 * rotor_milli_m**2)


def present_turbine(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    rotor = int(row["rotor_milli_m"])
    hub = int(row["hub_milli_m"])
    presented["tip_height_milli_m"] = hub + rotor // 2
    presented["blade_clearance_milli_m"] = hub - rotor // 2
    presented["specific_power_milli_w_m2"] = specific_power_milli_w_m2(int(row["rated_w"]), rotor)
    presented["project_status"] = row["project_status"]
    return presented


get_turbine = entity.derived_presenter(turbine_row, present_turbine)
list_turbines = entity.presenting_lister(
    "list_turbines",
    _SELECT,
    _SPEC,
    "wrp_turbines.role, wrp_turbines.code",
    (
        ("project_code", "wrp_projects.code", validate.optional_code),
        ("role", "wrp_turbines.role", validate.choice_filter(TURBINE_ROLES, "role")),
        ("status", "wrp_turbines.status", validate.choice_filter(TURBINE_STATUSES, "status")),
        (
            "foundation",
            "wrp_turbines.foundation",
            validate.choice_filter(FOUNDATIONS, "foundation"),
        ),
    ),
    get_turbine,
)


def add_turbine(
    store: Store,
    actor: str,
    *,
    code: str,
    project_code: str,
    role: str,
    model: str,
    rated_w: int,
    rotor_milli_m: int,
    hub_milli_m: int,
    foundation: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    role = validate.require_choice(role, TURBINE_ROLES, "role")
    model = validate.require_name(model, "model", max_len=80)
    foundation = validate.require_choice(foundation, FOUNDATIONS, "foundation")
    require_positive(rated_w, "rated")
    require_positive(rotor_milli_m, "rotor")
    require_positive(hub_milli_m, "hub")
    if (role == "old") != (foundation == "existing"):
        raise errors.ValidationError(
            "old turbines sit on existing foundations; new turbines"
            " reuse, extend or replace one",
            code="wrp_foundation_role_mismatch",
        )
    if hub_milli_m * 2 - rotor_milli_m < 2 * MIN_CLEARANCE_MILLI_M:
        raise errors.ValidationError(
            "blade-tip clearance under three metres; hub or rotor is mistyped",
            code="wrp_blade_clearance_too_low",
        )
    specific = specific_power_milli_w_m2(rated_w, rotor_milli_m)
    if not MIN_SPECIFIC_MILLI_W_M2 <= specific <= MAX_SPECIFIC_MILLI_W_M2:
        raise errors.ValidationError(
            f"specific power {specific} milli-W/m2 outside the"
            " 80..700 W/m2 band real rotors are built to",
            code="wrp_specific_power_out_of_band",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        project = projects.require_open_project(store, project_code)
        if project["status"] != "draft":
            raise errors.ConflictError(
                f"wind repowering project {project_code} is"
                f" {project['status']}; the layout locked at approval",
                code="wrp_layout_locked",
            )
        if role == "new":
            layout = projects.layout_totals(store, project["id"])
            claimed = int(layout["new_capacity_w"]) + rated_w
            if claimed > int(project["grid_export_cap_w"]):
                raise errors.ValidationError(
                    f"new layout would claim {claimed}W past the grid"
                    f" export cap {project['grid_export_cap_w']}W",
                    code="wrp_new_layout_above_grid_cap",
                )
        return entity.create_row(
            store,
            actor,
            table="wrp_turbines",
            label="repowering turbine",
            values={
                "code": code,
                "project_id": project["id"],
                "role": role,
                "model": model,
                "rated_w": rated_w,
                "rotor_milli_m": rotor_milli_m,
                "hub_milli_m": hub_milli_m,
                "foundation": foundation,
                "status": "planned",
                "event_on": None,
                "event_by": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="wrpturb.add",
            entity="wrp_turbine",
            detail=f"{role} {model} {rated_w}W in {project_code}",
            present_row=lambda s, c: get_turbine(s, c),
        )


def apply_turbine_event(store: Store, actor: str, row: Row, target: str, on: str) -> None:
    """Move a turbine on work completion, inside the caller's tx."""
    entity.check_transition(
        "repowering turbine",
        str(row["code"]),
        str(row["status"]),
        target,
        TURBINE_TRANSITIONS,
    )
    if row["project_status"] != "in_progress":
        raise errors.ConflictError(
            f"wind repowering project {row['project_code']} is"
            f" {row['project_status']}; turbine events need it in progress",
            code="wrp_project_not_in_progress",
        )
    if on < str(row["project_starts_on"]):
        raise errors.ValidationError(
            f"event_on {on} precedes project starts_on" f" {row['project_starts_on']}",
            code="wrp_event_before_project_start",
        )
    if row["event_on"] is not None and on < str(row["event_on"]):
        raise errors.ValidationError(
            f"event_on {on} precedes the previous event {row['event_on']}",
            code="wrp_event_out_of_order",
        )
    entity.apply_status_change(
        store,
        actor,
        table="wrp_turbines",
        label="repowering turbine",
        row=row,
        target=target,
        transitions=TURBINE_TRANSITIONS,
        audit_action="wrpturb.status",
        entity="wrp_turbine",
        extra={"event_on": on, "event_by": actor},
    )


def set_turbine_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, TURBINE_STATUSES, "status")
    if target != "void":
        raise errors.ConflictError(
            f"repowering turbine {code} reaches {target} only by"
            " completing its dismantle, crane lift or commissioning work",
            code="wrp_turbine_event_via_work",
        )
    with store.transaction():
        row = turbine_row(store, code)
        if row["project_status"] != "draft":
            raise errors.ConflictError(
                f"wind repowering project {row['project_code']} is"
                f" {row['project_status']}; the layout locked at approval",
                code="wrp_layout_locked",
            )
        entity.apply_status_change(
            store,
            actor,
            table="wrp_turbines",
            label="repowering turbine",
            row=row,
            target=target,
            transitions=TURBINE_TRANSITIONS,
            audit_action="wrpturb.status",
            entity="wrp_turbine",
        )
        return get_turbine(store, code)
