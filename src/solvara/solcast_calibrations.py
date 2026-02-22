"""Irradiance sensor calibrations: drift against a named reference.

A calibration is one comparison of one station's sensor against a
named reference (a laboratory standard, a travelling reference
pyranometer, or a transfer standard) by one method, recording the
signed drift and the uncertainty in basis points. The result must
agree with the numbers: a pass means drift within five percent and
uncertainty within three, a conditional pass drift within ten
percent, so a badly drifted sensor cannot be waved through by
typing ``pass``. Expiry is derived, never typed: one station
calibration interval after the calibration date, so shortening a
station's cadence cannot be undone by back-dating expiry. One live
calibration per station per day, and a calibration cannot predate
the station's installation. Verification is second-person; a
verified calibration may still be voided second-person when the
reference itself is later found faulty, which the station report
then surfaces as lost cover rather than hiding.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, errors, validate
from solvara import solcast_stations as stations
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day

METHODS = ("laboratory", "field", "transfer")
RESULTS = ("pass", "conditional", "fail")
CALIBRATION_STATUSES = ("recorded", "verified", "void")
CALIBRATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": ("void",),
    "void": (),
}
PASS_DRIFT_BP = 500
PASS_UNCERTAINTY_BP = 300
CONDITIONAL_DRIFT_BP = 1000

_SELECT = (
    "SELECT solcast_calibrations.*, solcast_stations.code AS station_code,"
    " solcast_stations.sensor_kind AS sensor_kind"
    " FROM solcast_calibrations"
    " JOIN solcast_stations"
    " ON solcast_stations.id = solcast_calibrations.station_id"
)
_SPEC: entity.Spec = (
    "code",
    ("station", "station_code"),
    "sensor_kind",
    "method",
    "calibrated_on",
    "expires_on",
    "reference_ref",
    "drift_bp",
    "uncertainty_bp",
    "result",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
calibration_row = entity.row_lookup(
    _SELECT,
    "solcast_calibrations",
    "irradiance calibration",
    "solcast_calibration_not_found",
)


def present_calibration(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    calibrated = parse_day(str(row["calibrated_on"]), "calibrated_on")
    expires = parse_day(str(row["expires_on"]), "expires_on")
    presented["valid_days"] = (expires - calibrated).days
    presented["abs_drift_bp"] = abs(int(row["drift_bp"]))
    presented["covers_station"] = row["status"] == "verified" and row["result"] in (
        "pass",
        "conditional",
    )
    return presented


get_calibration = entity.derived_presenter(calibration_row, present_calibration)
list_calibrations = entity.presenting_lister(
    "list_calibrations",
    _SELECT,
    _SPEC,
    "solcast_calibrations.calibrated_on, solcast_calibrations.code",
    (
        ("station_code", "solcast_stations.code", validate.optional_code),
        (
            "method",
            "solcast_calibrations.method",
            validate.choice_filter(METHODS, "method"),
        ),
        (
            "result",
            "solcast_calibrations.result",
            validate.choice_filter(RESULTS, "result"),
        ),
        (
            "status",
            "solcast_calibrations.status",
            validate.choice_filter(CALIBRATION_STATUSES, "status"),
        ),
    ),
    get_calibration,
)


def _check_result(result: str, drift_bp: int, uncertainty_bp: int) -> None:
    if result == "pass" and (abs(drift_bp) > PASS_DRIFT_BP or uncertainty_bp > PASS_UNCERTAINTY_BP):
        raise errors.ValidationError(
            "a passing calibration needs drift within"
            f" {PASS_DRIFT_BP}bp and uncertainty within"
            f" {PASS_UNCERTAINTY_BP}bp; record conditional or fail",
            code="solcast_calibration_pass_inconsistent",
        )
    if result == "conditional" and abs(drift_bp) > CONDITIONAL_DRIFT_BP:
        raise errors.ValidationError(
            "a conditional calibration needs drift within"
            f" {CONDITIONAL_DRIFT_BP}bp; record fail",
            code="solcast_calibration_conditional_inconsistent",
        )


def add_calibration(
    store: Store,
    actor: str,
    *,
    code: str,
    station_code: str,
    method: str,
    calibrated_on: str,
    reference_ref: str,
    drift_bp: int,
    uncertainty_bp: int,
    result: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    method = validate.require_choice(method, METHODS, "method")
    result = validate.require_choice(result, RESULTS, "result")
    reference_ref = validate.require_name(reference_ref, "reference_ref", max_len=80)
    calibrated = parse_day(calibrated_on, "calibrated_on")
    if not -2000 <= drift_bp <= 2000:
        raise errors.ValidationError(
            "drift_bp must be between -2000 and 2000",
            code="solcast_drift_bp_out_of_range",
        )
    if not 0 <= uncertainty_bp <= 2000:
        raise errors.ValidationError(
            "uncertainty_bp must be between 0 and 2000",
            code="solcast_uncertainty_bp_out_of_range",
        )
    _check_result(result, drift_bp, uncertainty_bp)
    note = validate.optional_text(note, "note")
    with store.transaction():
        station = stations.require_open_station(store, station_code)
        if calibrated.isoformat() < str(station["installed_on"]):
            raise errors.ValidationError(
                f"calibrated_on {calibrated} precedes station"
                f" installed_on {station['installed_on']}",
                code="solcast_calibrated_before_installed",
            )
        clash = store.fetch_one(
            "SELECT code FROM solcast_calibrations"
            " WHERE station_id = ? AND calibrated_on = ?"
            " AND status <> 'void'",
            (station["id"], calibrated.isoformat()),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"station {station_code} already has live calibration"
                f" {clash['code']} on {calibrated}",
                code="solcast_calibration_duplicate_day",
            )
        expires = calibrated + timedelta(days=int(station["calibration_interval_days"]))
        return entity.create_row(
            store,
            actor,
            table="solcast_calibrations",
            label="irradiance calibration",
            values={
                "code": code,
                "station_id": station["id"],
                "method": method,
                "calibrated_on": calibrated.isoformat(),
                "expires_on": expires.isoformat(),
                "reference_ref": reference_ref,
                "drift_bp": drift_bp,
                "uncertainty_bp": uncertainty_bp,
                "result": result,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="solcalib.add",
            entity="solcast_calibration",
            detail=f"{station_code} {method} {result} drift {drift_bp}bp",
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
            "irradiance calibration",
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
                "irradiance calibration",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["calibrated_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes calibrated_on" f" {row['calibrated_on']}",
                    code="solcast_verified_before_calibrated",
                )
            extra = {"verified_by": actor, "verified_on": day}
        if target == "void" and row["status"] == "verified":
            entity.second_person(
                row,
                "verified_by",
                actor,
                "irradiance calibration",
                code,
                "verified",
                "void it",
            )
            # The schema pairs verified stamps with verified status;
            # voiding clears them so the row cannot claim both.
            extra = {"verified_by": None, "verified_on": None}
        entity.apply_status_change(
            store,
            actor,
            table="solcast_calibrations",
            label="irradiance calibration",
            row=row,
            target=target,
            transitions=CALIBRATION_TRANSITIONS,
            audit_action="solcalib.status",
            entity="solcast_calibration",
            extra=extra,
        )
        return get_calibration(store, code)
