"""WEC mooring lines: station-keeping for the array.

Each line ties one device to one anchor -- drag, embedment,
suction, gravity or pile -- through chain, wire, synthetic or
hybrid rode. The register fixes the design load the line is
rated for, the pretension it is installed at (always below the
design load, so the safety margin is structural rather than
asserted), the planned installation date and the inspection due
date the line will be judged overdue against. A line starts
planned; installation is confirmed second-person and dated, and
only an installed line counts toward a device's approval or its
derived design-load total. A failed line stays on the register
as failed -- it blocks device approval and return from
maintenance until retired and replaced -- because a parted
mooring is exactly the history an array operator must not lose.
One live line per line reference per device, so the same leg of
a spread cannot be registered twice under two codes. Distinct
from dynamic positioning or vessel station-keeping (not
modelled) and from tidal turbine foundations (fixed to the
seabed, no lines, anchors or pretension).
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import wec_devices as devices
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

LINE_TYPES = ("chain", "wire", "synthetic", "hybrid")
ANCHOR_TYPES = ("drag", "embedment", "suction", "gravity", "pile")
MOORING_STATUSES = ("planned", "installed", "failed", "retired")
MOORING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("installed", "retired"),
    "installed": ("failed", "retired"),
    "failed": ("retired",),
    "retired": (),
}
MAX_INSPECTION_INTERVAL_DAYS = 1825

_SELECT = (
    "SELECT wec_moorings.*, wec_devices.code AS device_code,"
    " wec_devices.rated_kw AS device_rated_kw"
    " FROM wec_moorings"
    " JOIN wec_devices ON wec_devices.id = wec_moorings.device_id"
)
_SPEC: entity.Spec = (
    "code",
    ("device", "device_code"),
    "line_ref",
    "line_type",
    "anchor_type",
    "design_load_kn",
    "pretension_kn",
    "planned_on",
    "installed_on",
    "inspection_due_on",
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
mooring_row = entity.row_lookup(
    _SELECT, "wec_moorings", "WEC mooring line", "wec_mooring_not_found"
)


def present_mooring(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    design = int(row["design_load_kn"])
    pretension = int(row["pretension_kn"])
    presented["load_margin_kn"] = design - pretension
    presented["pretension_bp"] = ratio_bp(pretension, design)
    planned = parse_day(str(row["planned_on"]), "planned_on")
    due = parse_day(str(row["inspection_due_on"]), "inspection_due_on")
    presented["inspection_interval_days"] = (due - planned).days
    return presented


get_mooring = entity.derived_presenter(mooring_row, present_mooring)
list_moorings = entity.presenting_lister(
    "list_moorings",
    _SELECT,
    _SPEC,
    "wec_moorings.planned_on, wec_moorings.code",
    (
        ("device_code", "wec_devices.code", validate.optional_code),
        (
            "line_type",
            "wec_moorings.line_type",
            validate.choice_filter(LINE_TYPES, "line_type"),
        ),
        (
            "anchor_type",
            "wec_moorings.anchor_type",
            validate.choice_filter(ANCHOR_TYPES, "anchor_type"),
        ),
        (
            "status",
            "wec_moorings.status",
            validate.choice_filter(MOORING_STATUSES, "status"),
        ),
    ),
    get_mooring,
)


def add_mooring(
    store: Store,
    actor: str,
    *,
    code: str,
    device_code: str,
    line_ref: str,
    line_type: str,
    anchor_type: str,
    design_load_kn: int,
    pretension_kn: int,
    planned_on: str,
    inspection_due_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    line_ref = validate.require_name(line_ref, "line_ref", max_len=80)
    line_type = validate.require_choice(line_type, LINE_TYPES, "line_type")
    anchor_type = validate.require_choice(anchor_type, ANCHOR_TYPES, "anchor_type")
    if not 100 <= design_load_kn <= 20000:
        raise errors.ValidationError(
            "design_load_kn must be between 100 and 20000",
            code="wec_design_load_out_of_range",
        )
    if not 1 <= pretension_kn <= 19999:
        raise errors.ValidationError(
            "pretension_kn must be between 1 and 19999",
            code="wec_pretension_out_of_range",
        )
    if pretension_kn >= design_load_kn:
        raise errors.ValidationError(
            "pretension must stay below the design load; a line"
            " installed at its rating has no storm margin",
            code="wec_pretension_above_design_load",
        )
    planned = parse_day(planned_on, "planned_on")
    due = parse_day(inspection_due_on, "inspection_due_on")
    if due <= planned:
        raise errors.ValidationError(
            "inspection_due_on must follow planned_on",
            code="wec_inspection_not_after_planned",
        )
    if (due - planned).days > MAX_INSPECTION_INTERVAL_DAYS:
        raise errors.ValidationError(
            "inspection interval exceeds five years; mooring lines"
            " are inspected inside that window",
            code="wec_inspection_interval_too_long",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        device = devices.require_open_device(store, device_code)
        if planned.isoformat() < str(device["commissioned_on"]):
            raise errors.ValidationError(
                f"planned_on {planned} precedes device commissioned_on"
                f" {device['commissioned_on']}",
                code="wec_mooring_before_device",
            )
        clash = store.fetch_one(
            "SELECT code FROM wec_moorings WHERE device_id = ?"
            " AND line_ref = ? AND status <> 'retired'",
            (device["id"], line_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"line {line_ref} on {device_code} already" f" registered as {clash['code']}",
                code="wec_mooring_line_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="wec_moorings",
            label="WEC mooring line",
            values={
                "code": code,
                "device_id": device["id"],
                "line_ref": line_ref,
                "line_type": line_type,
                "anchor_type": anchor_type,
                "design_load_kn": design_load_kn,
                "pretension_kn": pretension_kn,
                "planned_on": planned.isoformat(),
                "installed_on": None,
                "inspection_due_on": due.isoformat(),
                "status": "planned",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="wecmooring.add",
            entity="wec_mooring",
            detail=f"{line_ref} {line_type}/{anchor_type} for {device_code}",
            present_row=lambda s, c: get_mooring(s, c),
        )


def set_mooring_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, MOORING_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = mooring_row(store, code)
        entity.check_transition(
            "WEC mooring line",
            code,
            str(row["status"]),
            target,
            MOORING_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "installed":
            entity.second_person(
                row,
                "created_by",
                actor,
                "WEC mooring line",
                code,
                "planned",
                "confirm its installation",
            )
            if day < str(row["planned_on"]):
                raise errors.ValidationError(
                    f"installed_on {day} precedes planned_on {row['planned_on']}",
                    code="wec_installed_before_planned",
                )
            if day >= str(row["inspection_due_on"]):
                raise errors.ValidationError(
                    f"installed_on {day} is not before inspection_due_on"
                    f" {row['inspection_due_on']}; re-plan the inspection",
                    code="wec_installed_after_inspection_due",
                )
            extra = {
                "installed_on": day,
                "confirmed_by": actor,
                "confirmed_on": day,
            }
        if target == "failed" and day < str(row["installed_on"]):
            raise errors.ValidationError(
                f"failed_on {day} precedes installed_on {row['installed_on']}",
                code="wec_failed_before_installed",
            )
        if target == "retired" and row["status"] == "installed":
            totals = devices.device_totals(store, row["device_id"])
            device = devices.device_row(store, str(row["device_code"]))
            # A generating device may not be left unmoored; a
            # device in maintenance may be de-rigged for repair
            # or retirement.
            if device["status"] == "active" and int(totals["installed_moorings"]) <= 1:
                raise errors.ConflictError(
                    f"retiring {code} would leave operating device"
                    f" {row['device_code']} with no installed mooring line",
                    code="wec_last_installed_mooring",
                )
        entity.apply_status_change(
            store,
            actor,
            table="wec_moorings",
            label="WEC mooring line",
            row=row,
            target=target,
            transitions=MOORING_TRANSITIONS,
            audit_action="wecmooring.status",
            entity="wec_mooring",
            extra=extra,
        )
        return get_mooring(store, code)
