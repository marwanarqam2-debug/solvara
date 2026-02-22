"""Nowcast alerts: a signed irradiance change over a short window.

An alert is the forecasting network's short-horizon warning for
one active station: a ramp down or up, an approaching cloud
front, suspected soiling or suspected sensor drift, with the
expected signed irradiance change in basis points and the GHI
threshold it crosses. The sign must agree with the kind -- a ramp
down or cloud front is a fall, a ramp up is a rise, soiling only
ever dims -- so an alert cannot be raised with its direction
typed backwards. Windows are at most forty-eight hours (a nowcast,
not a forecast run), and one open alert per station and kind may
cover a window, so the same ramp is not alerted twice under two
codes. Acknowledgement records who picked it up; clearing is
second-person against the raiser, so the hand that raised an
alert cannot quietly clear its own warning.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import solcast_stations as stations
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, format_instant, parse_instant

ALERT_KINDS = (
    "ramp_down",
    "ramp_up",
    "cloud_front",
    "soiling_suspect",
    "sensor_drift",
)
SEVERITIES = ("minor", "major", "critical")
ALERT_STATUSES = ("raised", "acknowledged", "cleared", "void")
ALERT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "raised": ("acknowledged", "void"),
    "acknowledged": ("cleared", "void"),
    "cleared": (),
    "void": (),
}
_NEGATIVE_KINDS = ("ramp_down", "cloud_front", "soiling_suspect")
MAX_WINDOW_MINUTES = 48 * 60

_SELECT = (
    "SELECT solcast_alerts.*, solcast_stations.code AS station_code"
    " FROM solcast_alerts"
    " JOIN solcast_stations"
    " ON solcast_stations.id = solcast_alerts.station_id"
)
_SPEC: entity.Spec = (
    "code",
    ("station", "station_code"),
    "kind",
    "severity",
    "starts_at",
    "ends_at",
    "expected_change_bp",
    "threshold_ghi_milli",
    "status",
    "created_by",
    "acknowledged_by",
    "acknowledged_on",
    "cleared_by",
    "cleared_on",
    *entity.SPEC_TAIL,
)
alert_row = entity.row_lookup(_SELECT, "solcast_alerts", "nowcast alert", "solcast_alert_not_found")


def present_alert(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    start = parse_instant(str(row["starts_at"]), "starts_at")
    end = parse_instant(str(row["ends_at"]), "ends_at")
    presented["duration_minutes"] = int((end - start).total_seconds()) // 60
    presented["is_open"] = row["status"] in ("raised", "acknowledged")
    return presented


get_alert = entity.derived_presenter(alert_row, present_alert)
list_alerts = entity.presenting_lister(
    "list_alerts",
    _SELECT,
    _SPEC,
    "solcast_alerts.starts_at, solcast_alerts.code",
    (
        ("station_code", "solcast_stations.code", validate.optional_code),
        (
            "kind",
            "solcast_alerts.kind",
            validate.choice_filter(ALERT_KINDS, "kind"),
        ),
        (
            "severity",
            "solcast_alerts.severity",
            validate.choice_filter(SEVERITIES, "severity"),
        ),
        (
            "status",
            "solcast_alerts.status",
            validate.choice_filter(ALERT_STATUSES, "status"),
        ),
    ),
    get_alert,
)


def _check_sign(kind: str, expected_change_bp: int) -> None:
    if kind in _NEGATIVE_KINDS and expected_change_bp > 0:
        raise errors.ValidationError(
            f"a {kind} alert is an irradiance fall;" " expected_change_bp must be negative",
            code="solcast_alert_sign_mismatch",
        )
    if kind == "ramp_up" and expected_change_bp < 0:
        raise errors.ValidationError(
            "a ramp_up alert is an irradiance rise;" " expected_change_bp must be positive",
            code="solcast_alert_sign_mismatch",
        )


def add_alert(
    store: Store,
    actor: str,
    *,
    code: str,
    station_code: str,
    kind: str,
    severity: str,
    starts_at: str,
    ends_at: str,
    expected_change_bp: int,
    threshold_ghi_milli: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, ALERT_KINDS, "kind")
    severity = validate.require_choice(severity, SEVERITIES, "severity")
    start = parse_instant(starts_at, "starts_at")
    end = parse_instant(ends_at, "ends_at")
    if end <= start:
        raise errors.ValidationError(
            "ends_at must follow starts_at", code="solcast_alert_window_inverted"
        )
    minutes = int((end - start).total_seconds()) // 60
    if minutes > MAX_WINDOW_MINUTES:
        raise errors.ValidationError(
            "a nowcast alert window is at most 48 hours",
            code="solcast_alert_window_too_long",
        )
    if expected_change_bp == 0 or not -10000 <= expected_change_bp <= 10000:
        raise errors.ValidationError(
            "expected_change_bp must be nonzero and between" " -10000 and 10000",
            code="solcast_expected_change_bp_out_of_range",
        )
    _check_sign(kind, expected_change_bp)
    if severity == "critical" and abs(expected_change_bp) < 3000:
        raise errors.ValidationError(
            "a critical nowcast alert needs an expected change of"
            " at least 3000bp; record major or minor",
            code="solcast_alert_critical_too_small",
        )
    if not 0 <= threshold_ghi_milli <= 1_500_000:
        raise errors.ValidationError(
            "threshold_ghi_milli must be between 0 and 1500000",
            code="solcast_threshold_ghi_milli_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        station = stations.require_active_station(store, station_code)
        clash = store.fetch_one(
            "SELECT code FROM solcast_alerts WHERE station_id = ?"
            " AND kind = ? AND status IN ('raised','acknowledged')"
            " AND starts_at < ? AND ends_at > ?"
            " ORDER BY code LIMIT 1",
            (
                station["id"],
                kind,
                format_instant(end),
                format_instant(start),
            ),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"open {kind} alert {clash['code']} already covers"
                f" this window for station {station_code}",
                code="solcast_alert_open_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="solcast_alerts",
            label="nowcast alert",
            values={
                "code": code,
                "station_id": station["id"],
                "kind": kind,
                "severity": severity,
                "starts_at": format_instant(start),
                "ends_at": format_instant(end),
                "expected_change_bp": expected_change_bp,
                "threshold_ghi_milli": threshold_ghi_milli,
                "status": "raised",
                "created_by": actor,
                "acknowledged_by": None,
                "acknowledged_on": None,
                "cleared_by": None,
                "cleared_on": None,
                "note": note,
            },
            audit_action="solalert.add",
            entity="solcast_alert",
            detail=f"{station_code} {kind} {severity} {expected_change_bp}bp",
            present_row=lambda s, c: get_alert(s, c),
        )


def set_alert_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, ALERT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = alert_row(store, code)
        entity.check_transition(
            "nowcast alert", code, str(row["status"]), target, ALERT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        starts_day = parse_instant(str(row["starts_at"]), "starts_at").date()
        if target in ("acknowledged", "cleared") and day < starts_day.isoformat():
            raise errors.ValidationError(
                f"{target} on {day} precedes the alert window start" f" {starts_day}",
                code="solcast_alert_decided_before_window",
            )
        if target == "acknowledged":
            extra = {"acknowledged_by": actor, "acknowledged_on": day}
        if target == "cleared":
            entity.second_person(
                row,
                "created_by",
                actor,
                "nowcast alert",
                code,
                "raised",
                "clear it",
            )
            extra = {"cleared_by": actor, "cleared_on": day}
        if target == "void" and row["status"] == "acknowledged":
            extra = {"acknowledged_by": None, "acknowledged_on": None}
        entity.apply_status_change(
            store,
            actor,
            table="solcast_alerts",
            label="nowcast alert",
            row=row,
            target=target,
            transitions=ALERT_TRANSITIONS,
            audit_action="solalert.status",
            entity="solcast_alert",
            extra=extra,
        )
        return get_alert(store, code)
