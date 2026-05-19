"""Receiver thermal-stress checks and flux maps for a CSP tower.

Two ledgers share one lifecycle (recorded, verified second-person,
voidable second-person) but judge different physics. A stress
check names one receiver panel: peak and delta temperature,
measured strain against the panel allowable, and the thermal
cycle count; a pass needs strain within eighty percent of the
allowable and a conditional pass within the allowable itself, and
the next-due date is derived one tower stress interval out, never
typed. A flux map is one measured aim strategy: the DNI it was
taken at, peak and mean flux, uniformity and spillage, and how
many of the tower's aim points it used; a pass needs peak flux at
or under the tower limit, uniformity at least seventy percent and
spillage at most ten, and it expires one calibration interval
out because the aim strategy drifts with the field. Neither
record may predate the tower's commissioning, and one live record
per panel (stress) or per tower per day (flux) stops the same
measurement being filed twice under two codes.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import cspt_towers as towers
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day, shifted_day
from solvara.units import ratio_bp

STRESS_METHODS = ("thermography", "strain_gauge", "ultrasonic", "visual")
RESULTS = ("pass", "conditional", "fail")
CHECK_STATUSES = ("recorded", "verified", "void")
CHECK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": ("void",),
    "void": (),
}
PASS_STRAIN_BP = 8000
PASS_UNIFORMITY_BP = 7000
PASS_SPILLAGE_BP = 1000
CONDITIONAL_SPILLAGE_BP = 2500

_STRESS_SELECT = (
    "SELECT cspt_stress_checks.*, cspt_towers.code AS tower_code,"
    " csp_receivers.code AS receiver_code"
    " FROM cspt_stress_checks"
    " JOIN cspt_towers ON cspt_towers.id = cspt_stress_checks.tower_id"
    " JOIN csp_receivers ON csp_receivers.id = cspt_towers.receiver_id"
)
_STRESS_SPEC: entity.Spec = (
    "code",
    ("tower", "tower_code"),
    ("receiver", "receiver_code"),
    "panel_ref",
    "method",
    "checked_on",
    "next_due_on",
    "peak_temp_tenths_c",
    entity.tenths_field("peak_temp_c", "peak_temp_tenths_c"),
    "delta_temp_tenths_c",
    "strain_micro",
    "allowable_strain_micro",
    "cycle_count",
    "result",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
stress_row = entity.row_lookup(
    _STRESS_SELECT,
    "cspt_stress_checks",
    "receiver stress check",
    "cspt_stress_not_found",
)

_FLUX_SELECT = (
    "SELECT cspt_flux_maps.*, cspt_towers.code AS tower_code,"
    " cspt_towers.max_flux_kw_m2 AS max_flux_kw_m2,"
    " cspt_towers.design_flux_kw_m2 AS design_flux_kw_m2"
    " FROM cspt_flux_maps"
    " JOIN cspt_towers ON cspt_towers.id = cspt_flux_maps.tower_id"
)
_FLUX_SPEC: entity.Spec = (
    "code",
    ("tower", "tower_code"),
    "mapped_on",
    "expires_on",
    "dni_w_m2",
    "peak_flux_kw_m2",
    "mean_flux_kw_m2",
    "design_flux_kw_m2",
    "max_flux_kw_m2",
    "uniformity_bp",
    "spillage_bp",
    "aim_points_used",
    "result",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
flux_row = entity.row_lookup(_FLUX_SELECT, "cspt_flux_maps", "flux map", "cspt_flux_not_found")


def present_stress(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _STRESS_SPEC)
    presented["strain_bp"] = ratio_bp(int(row["strain_micro"]), int(row["allowable_strain_micro"]))
    presented["covers_tower"] = row["status"] == "verified" and row["result"] in (
        "pass",
        "conditional",
    )
    return presented


def present_flux(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _FLUX_SPEC)
    presented["peak_to_mean_bp"] = ratio_bp(
        int(row["peak_flux_kw_m2"]), int(row["mean_flux_kw_m2"])
    )
    presented["flux_headroom_kw_m2"] = int(row["max_flux_kw_m2"]) - int(row["peak_flux_kw_m2"])
    presented["covers_tower"] = row["status"] == "verified" and row["result"] == "pass"
    return presented


get_stress = entity.derived_presenter(stress_row, present_stress)
get_flux = entity.derived_presenter(flux_row, present_flux)
list_stress = entity.presenting_lister(
    "list_stress",
    _STRESS_SELECT,
    _STRESS_SPEC,
    "cspt_stress_checks.checked_on, cspt_stress_checks.code",
    (
        ("tower_code", "cspt_towers.code", validate.optional_code),
        ("method", "cspt_stress_checks.method", validate.choice_filter(STRESS_METHODS, "method")),
        ("result", "cspt_stress_checks.result", validate.choice_filter(RESULTS, "result")),
        ("status", "cspt_stress_checks.status", validate.choice_filter(CHECK_STATUSES, "status")),
    ),
    get_stress,
)
list_flux = entity.presenting_lister(
    "list_flux",
    _FLUX_SELECT,
    _FLUX_SPEC,
    "cspt_flux_maps.mapped_on, cspt_flux_maps.code",
    (
        ("tower_code", "cspt_towers.code", validate.optional_code),
        ("result", "cspt_flux_maps.result", validate.choice_filter(RESULTS, "result")),
        ("status", "cspt_flux_maps.status", validate.choice_filter(CHECK_STATUSES, "status")),
    ),
    get_flux,
)


def _range(label: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"cspt_{label}_out_of_range",
        )


def _not_before_commissioned(tower: Row, day: str, label: str) -> None:
    if day < str(tower["commissioned_on"]):
        raise errors.ValidationError(
            f"{label} {day} precedes tower commissioned_on" f" {tower['commissioned_on']}",
            code=f"cspt_{label}_before_commissioned",
        )


def add_stress(
    store: Store,
    actor: str,
    *,
    code: str,
    tower_code: str,
    panel_ref: str,
    method: str,
    checked_on: str,
    peak_temp_tenths_c: int,
    delta_temp_tenths_c: int,
    strain_micro: int,
    allowable_strain_micro: int,
    cycle_count: int = 0,
    result: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    panel_ref = validate.require_name(panel_ref, "panel_ref", max_len=80)
    method = validate.require_choice(method, STRESS_METHODS, "method")
    result = validate.require_choice(result, RESULTS, "result")
    checked = parse_day(checked_on, "checked_on")
    _range("peak_temp_tenths_c", peak_temp_tenths_c, 0, 12000)
    _range("delta_temp_tenths_c", delta_temp_tenths_c, 0, 8000)
    _range("strain_micro", strain_micro, 0, 20000)
    _range("allowable_strain_micro", allowable_strain_micro, 1, 20000)
    if cycle_count < 0:
        raise errors.ValidationError(
            "cycle_count must be at least 0", code="cspt_cycle_count_out_of_range"
        )
    if result == "pass" and strain_micro * 10000 > allowable_strain_micro * PASS_STRAIN_BP:
        raise errors.ValidationError(
            "a passing stress check needs strain within"
            f" {PASS_STRAIN_BP}bp of the allowable; record"
            " conditional or fail",
            code="cspt_stress_pass_inconsistent",
        )
    if result == "conditional" and strain_micro > allowable_strain_micro:
        raise errors.ValidationError(
            "a conditional stress check needs strain within the" " allowable; record fail",
            code="cspt_stress_conditional_inconsistent",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        tower = towers.require_open_tower(store, tower_code)
        _not_before_commissioned(tower, checked.isoformat(), "checked_on")
        clash = store.fetch_one(
            "SELECT code FROM cspt_stress_checks WHERE tower_id = ?"
            " AND panel_ref = ? AND checked_on = ?"
            " AND status <> 'void'",
            (tower["id"], panel_ref, checked.isoformat()),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"panel {panel_ref} already has live stress check" f" {clash['code']} on {checked}",
                code="cspt_stress_duplicate_day",
            )
        next_due = shifted_day(checked, int(tower["stress_interval_days"]), "next_due_on")
        return entity.create_row(
            store,
            actor,
            table="cspt_stress_checks",
            label="receiver stress check",
            values={
                "code": code,
                "tower_id": tower["id"],
                "panel_ref": panel_ref,
                "method": method,
                "checked_on": checked.isoformat(),
                "next_due_on": next_due.isoformat(),
                "peak_temp_tenths_c": peak_temp_tenths_c,
                "delta_temp_tenths_c": delta_temp_tenths_c,
                "strain_micro": strain_micro,
                "allowable_strain_micro": allowable_strain_micro,
                "cycle_count": cycle_count,
                "result": result,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="csptstress.add",
            entity="cspt_stress_check",
            detail=f"{tower_code} {panel_ref} {result}",
            present_row=lambda s, c: get_stress(s, c),
        )


def add_flux(
    store: Store,
    actor: str,
    *,
    code: str,
    tower_code: str,
    mapped_on: str,
    dni_w_m2: int,
    peak_flux_kw_m2: int,
    mean_flux_kw_m2: int,
    uniformity_bp: int,
    spillage_bp: int,
    aim_points_used: int,
    result: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    result = validate.require_choice(result, RESULTS, "result")
    mapped = parse_day(mapped_on, "mapped_on")
    _range("dni_w_m2", dni_w_m2, 1, 1500)
    _range("peak_flux_kw_m2", peak_flux_kw_m2, 1, 2500)
    _range("mean_flux_kw_m2", mean_flux_kw_m2, 1, 2500)
    _range("uniformity_bp", uniformity_bp, 0, 10000)
    _range("spillage_bp", spillage_bp, 0, 10000)
    _range("aim_points_used", aim_points_used, 1, 500)
    if mean_flux_kw_m2 > peak_flux_kw_m2:
        raise errors.ValidationError(
            "mean_flux_kw_m2 cannot exceed peak_flux_kw_m2",
            code="cspt_mean_flux_above_peak",
        )
    if result == "pass" and (uniformity_bp < PASS_UNIFORMITY_BP or spillage_bp > PASS_SPILLAGE_BP):
        raise errors.ValidationError(
            "a passing flux map needs uniformity at least"
            f" {PASS_UNIFORMITY_BP}bp and spillage at most"
            f" {PASS_SPILLAGE_BP}bp; record conditional or fail",
            code="cspt_flux_pass_inconsistent",
        )
    if result == "conditional" and spillage_bp > CONDITIONAL_SPILLAGE_BP:
        raise errors.ValidationError(
            "a conditional flux map needs spillage at most"
            f" {CONDITIONAL_SPILLAGE_BP}bp; record fail",
            code="cspt_flux_conditional_inconsistent",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        tower = towers.require_open_tower(store, tower_code)
        _not_before_commissioned(tower, mapped.isoformat(), "mapped_on")
        if aim_points_used > int(tower["aim_point_count"]):
            raise errors.ConflictError(
                f"aim_points_used {aim_points_used} exceeds tower"
                f" {tower_code} aim_point_count {tower['aim_point_count']}",
                code="cspt_aim_points_above_tower",
            )
        if result == "pass" and peak_flux_kw_m2 > int(tower["max_flux_kw_m2"]):
            raise errors.ConflictError(
                f"peak flux {peak_flux_kw_m2} kW/m2 exceeds tower"
                f" {tower_code} limit {tower['max_flux_kw_m2']}; a"
                " passing map cannot over-flux the receiver",
                code="cspt_flux_above_limit",
            )
        clash = store.fetch_one(
            "SELECT code FROM cspt_flux_maps WHERE tower_id = ?"
            " AND mapped_on = ? AND status <> 'void'",
            (tower["id"], mapped.isoformat()),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"tower {tower_code} already has live flux map" f" {clash['code']} on {mapped}",
                code="cspt_flux_duplicate_day",
            )
        expires = shifted_day(mapped, int(tower["calibration_interval_days"]), "expires_on")
        return entity.create_row(
            store,
            actor,
            table="cspt_flux_maps",
            label="flux map",
            values={
                "code": code,
                "tower_id": tower["id"],
                "mapped_on": mapped.isoformat(),
                "expires_on": expires.isoformat(),
                "dni_w_m2": dni_w_m2,
                "peak_flux_kw_m2": peak_flux_kw_m2,
                "mean_flux_kw_m2": mean_flux_kw_m2,
                "uniformity_bp": uniformity_bp,
                "spillage_bp": spillage_bp,
                "aim_points_used": aim_points_used,
                "result": result,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="csptflux.add",
            entity="cspt_flux_map",
            detail=f"{tower_code} peak {peak_flux_kw_m2} {result}",
            present_row=lambda s, c: get_flux(s, c),
        )


def _status_setter(
    *,
    table: str,
    label: str,
    audit: str,
    entity_name: str,
    lookup: Callable[[Store, str], Row],
    get_one: Callable[[Store, str], Payload],
    date_field: str,
) -> Callable[[Store, str, str, str, str | None], Payload]:
    def setter(store: Store, actor: str, code: str, status: str, on: str | None = None) -> Payload:
        target = validate.require_choice(status, CHECK_STATUSES, "status")
        day = day_or_today(on, "on")
        with store.transaction():
            row = lookup(store, code)
            entity.check_transition(label, code, str(row["status"]), target, CHECK_TRANSITIONS)
            extra: dict[str, object] = {}
            if target == "verified":
                entity.second_person(row, "created_by", actor, label, code, "recorded", "verify it")
                if day < str(row[date_field]):
                    raise errors.ValidationError(
                        f"verified_on {day} precedes {date_field} {row[date_field]}",
                        code="cspt_verified_before_recorded",
                    )
                extra = {"verified_by": actor, "verified_on": day}
            if target == "void" and row["status"] == "verified":
                entity.second_person(row, "verified_by", actor, label, code, "verified", "void it")
                extra = {"verified_by": None, "verified_on": None}
            entity.apply_status_change(
                store,
                actor,
                table=table,
                label=label,
                row=row,
                target=target,
                transitions=CHECK_TRANSITIONS,
                audit_action=audit,
                entity=entity_name,
                extra=extra,
            )
            return get_one(store, code)

    return setter


set_stress_status = _status_setter(
    table="cspt_stress_checks",
    label="receiver stress check",
    audit="csptstress.status",
    entity_name="cspt_stress_check",
    lookup=stress_row,
    get_one=get_stress,
    date_field="checked_on",
)
set_flux_status = _status_setter(
    table="cspt_flux_maps",
    label="flux map",
    audit="csptflux.status",
    entity_name="cspt_flux_map",
    lookup=flux_row,
    get_one=get_flux,
    date_field="mapped_on",
)
