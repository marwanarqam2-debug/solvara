"""Per-heliostat pointing calibrations for a CSP tower field.

The field register counts mirrors in aggregate; this ledger names
one heliostat at a time: how its pointing was measured (beam
target, camera, encoder or inclinometer), the signed azimuth and
elevation error in milli-degrees, and how much of that error the
correction removed. The result must agree with the numbers: a
pass means residual error within a quarter degree on both axes
and at least ninety percent corrected, a conditional pass error
within three quarters of a degree, so a badly mispointed mirror
cannot be waved through by typing ``pass``. Expiry is derived,
never typed: one tower calibration interval after the calibration
date. One live calibration per heliostat per day, and a
calibration cannot predate the tower's commissioning.
Verification is second-person; a verified calibration may still
be voided second-person when the target or camera is later found
misaligned, which the tower report then surfaces as lost cover.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import cspt_towers as towers
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day

METHODS = ("beam_target", "camera", "encoder", "inclinometer")
RESULTS = ("pass", "conditional", "fail")
CALIBRATION_STATUSES = ("recorded", "verified", "void")
CALIBRATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": ("void",),
    "void": (),
}
PASS_ERROR_MDEG = 250
PASS_CORRECTION_BP = 9000
CONDITIONAL_ERROR_MDEG = 750

_SELECT = (
    "SELECT cspt_calibrations.*, cspt_towers.code AS tower_code,"
    " heliostat_fields.code AS field_code"
    " FROM cspt_calibrations"
    " JOIN cspt_towers ON cspt_towers.id = cspt_calibrations.tower_id"
    " JOIN heliostat_fields ON heliostat_fields.id = cspt_towers.field_id"
)
_SPEC: entity.Spec = (
    "code",
    ("tower", "tower_code"),
    ("field", "field_code"),
    "heliostat_ref",
    "method",
    "calibrated_on",
    "expires_on",
    "azimuth_error_mdeg",
    "elevation_error_mdeg",
    "correction_bp",
    "result",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
calibration_row = entity.row_lookup(
    _SELECT,
    "cspt_calibrations",
    "heliostat calibration",
    "cspt_calibration_not_found",
)


def present_calibration(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    calibrated = parse_day(str(row["calibrated_on"]), "calibrated_on")
    expires = parse_day(str(row["expires_on"]), "expires_on")
    presented["valid_days"] = (expires - calibrated).days
    presented["max_abs_error_mdeg"] = max(
        abs(int(row["azimuth_error_mdeg"])), abs(int(row["elevation_error_mdeg"]))
    )
    presented["covers_tower"] = row["status"] == "verified" and row["result"] in (
        "pass",
        "conditional",
    )
    return presented


get_calibration = entity.derived_presenter(calibration_row, present_calibration)
list_calibrations = entity.presenting_lister(
    "list_calibrations",
    _SELECT,
    _SPEC,
    "cspt_calibrations.calibrated_on, cspt_calibrations.code",
    (
        ("tower_code", "cspt_towers.code", validate.optional_code),
        ("method", "cspt_calibrations.method", validate.choice_filter(METHODS, "method")),
        ("result", "cspt_calibrations.result", validate.choice_filter(RESULTS, "result")),
        (
            "status",
            "cspt_calibrations.status",
            validate.choice_filter(CALIBRATION_STATUSES, "status"),
        ),
    ),
    get_calibration,
)


def _check_result(
    result: str, azimuth_error_mdeg: int, elevation_error_mdeg: int, correction_bp: int
) -> None:
    worst = max(abs(azimuth_error_mdeg), abs(elevation_error_mdeg))
    if result == "pass" and (worst > PASS_ERROR_MDEG or correction_bp < PASS_CORRECTION_BP):
        raise errors.ValidationError(
            "a passing calibration needs error within"
            f" {PASS_ERROR_MDEG}mdeg on both axes and correction at"
            f" least {PASS_CORRECTION_BP}bp; record conditional or fail",
            code="cspt_calibration_pass_inconsistent",
        )
    if result == "conditional" and worst > CONDITIONAL_ERROR_MDEG:
        raise errors.ValidationError(
            "a conditional calibration needs error within"
            f" {CONDITIONAL_ERROR_MDEG}mdeg; record fail",
            code="cspt_calibration_conditional_inconsistent",
        )


def add_calibration(
    store: Store,
    actor: str,
    *,
    code: str,
    tower_code: str,
    heliostat_ref: str,
    method: str,
    calibrated_on: str,
    azimuth_error_mdeg: int,
    elevation_error_mdeg: int,
    correction_bp: int,
    result: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    heliostat_ref = validate.require_name(heliostat_ref, "heliostat_ref", max_len=80)
    method = validate.require_choice(method, METHODS, "method")
    result = validate.require_choice(result, RESULTS, "result")
    calibrated = parse_day(calibrated_on, "calibrated_on")
    for label, value, low, high in (
        ("azimuth_error_mdeg", azimuth_error_mdeg, -5000, 5000),
        ("elevation_error_mdeg", elevation_error_mdeg, -5000, 5000),
        ("correction_bp", correction_bp, 0, 10000),
    ):
        if not low <= value <= high:
            raise errors.ValidationError(
                f"{label} must be between {low} and {high}",
                code=f"cspt_{label}_out_of_range",
            )
    _check_result(result, azimuth_error_mdeg, elevation_error_mdeg, correction_bp)
    note = validate.optional_text(note, "note")
    with store.transaction():
        tower = towers.require_open_tower(store, tower_code)
        if calibrated.isoformat() < str(tower["commissioned_on"]):
            raise errors.ValidationError(
                f"calibrated_on {calibrated} precedes tower"
                f" commissioned_on {tower['commissioned_on']}",
                code="cspt_calibrated_before_commissioned",
            )
        clash = store.fetch_one(
            "SELECT code FROM cspt_calibrations WHERE tower_id = ?"
            " AND heliostat_ref = ? AND calibrated_on = ?"
            " AND status <> 'void'",
            (tower["id"], heliostat_ref, calibrated.isoformat()),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"heliostat {heliostat_ref} already has live"
                f" calibration {clash['code']} on {calibrated}",
                code="cspt_calibration_duplicate_day",
            )
        expires = calibrated + timedelta(days=int(tower["calibration_interval_days"]))
        return entity.create_row(
            store,
            actor,
            table="cspt_calibrations",
            label="heliostat calibration",
            values={
                "code": code,
                "tower_id": tower["id"],
                "heliostat_ref": heliostat_ref,
                "method": method,
                "calibrated_on": calibrated.isoformat(),
                "expires_on": expires.isoformat(),
                "azimuth_error_mdeg": azimuth_error_mdeg,
                "elevation_error_mdeg": elevation_error_mdeg,
                "correction_bp": correction_bp,
                "result": result,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="csptcalib.add",
            entity="cspt_calibration",
            detail=f"{tower_code} {heliostat_ref} {result}",
            present_row=lambda s, c: get_calibration(s, c),
        )


def set_calibration_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CALIBRATION_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = calibration_row(store, code)
        entity.check_transition(
            "heliostat calibration",
            code,
            str(row["status"]),
            target,
            CALIBRATION_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "heliostat calibration",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["calibrated_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes calibrated_on {row['calibrated_on']}",
                    code="cspt_verified_before_calibrated",
                )
            extra = {"verified_by": actor, "verified_on": day}
        if target == "void" and row["status"] == "verified":
            entity.second_person(
                row,
                "verified_by",
                actor,
                "heliostat calibration",
                code,
                "verified",
                "void it",
            )
            extra = {"verified_by": None, "verified_on": None}
        entity.apply_status_change(
            store,
            actor,
            table="cspt_calibrations",
            label="heliostat calibration",
            row=row,
            target=target,
            transitions=CALIBRATION_TRANSITIONS,
            audit_action="csptcalib.status",
            entity="cspt_calibration",
            extra=extra,
        )
        return get_calibration(store, code)
