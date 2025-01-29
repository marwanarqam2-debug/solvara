"""CLI for dynamic line rating / transmission capacity operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    dlr_assessments,
    dlr_bookings,
    dlr_lines,
    dlr_reports,
    dlr_sensors,
)
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_LINE_REQ, _LINE_FILTER = _cf.ref_fields("line")

_report_lines = _cf.report_lines(
    "{line_count} transmission lines ({active_count} active) as of "
    "{as_of}: {concern_count} with concerns, {derated_count} derated, "
    "headroom {headroom_w}W",
    (
        "lines",
        [
            "line",
            "site",
            "status",
            "static_rating_w",
            "dynamic_rating_w",
            "uplift_bp",
            "booked_w",
            "headroom_w",
            "live_sensors",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "dlrline",
        "transmission line",
        "dlr_line",
        [
            "code",
            "site",
            "from_node",
            "to_node",
            "voltage_kv",
            "status",
            "static_rating_kw",
            "emergency_rating_kw",
        ],
        add=(
            dlr_lines.add_line,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F("--from-node", **REQ),
                _F("--to-node", **REQ),
                _F("--voltage-kv", type=int, **REQ),
                _F("--conductor", choices=dlr_lines.CONDUCTORS, **REQ),
                _F("--length-m", type=int, **REQ),
                _F(
                    "--static-rating-kw",
                    kw="static_rating_w",
                    conv=_cf.power("static_rating"),
                    **REQ,
                ),
                _F(
                    "--emergency-rating-kw",
                    kw="emergency_rating_w",
                    conv=_cf.power("emergency_rating"),
                    **REQ,
                ),
                _F(
                    "--max-conductor-temp-c",
                    kw="max_conductor_temp_tenths",
                    conv=_cf.tenths("max_conductor_temp"),
                    **REQ,
                ),
                _F("--commissioned-on"),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=dlr_lines.LINE_STATUSES),
            _F("--conductor", choices=dlr_lines.CONDUCTORS),
        ),
        get_one=dlr_lines.get_line,
        list_fn=dlr_lines.list_lines,
        status=(dlr_lines.set_line_status, dlr_lines.LINE_STATUSES, ()),
        extra=(
            _cf.lines_report_command(
                "report",
                "capacity headroom against the live dynamic rating",
                "dlr_capacity_report",
                dlr_reports.capacity_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_dlr_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "dlrsensor",
        "line sensor",
        "dlr_sensor",
        ["code", "line", "kind", "status", "span_ref", "calibration_due_on"],
        add=(
            dlr_sensors.add_sensor,
            (
                _F("code"),
                _LINE_REQ,
                _F("--kind", choices=dlr_sensors.SENSOR_KINDS, **REQ),
                _F("--span-ref", **REQ),
                _F("--installed-on", **REQ),
                _F("--calibration-due-on", **REQ),
                _F(
                    "--accuracy-percent",
                    kw="accuracy_bp",
                    conv=_cf.percent("accuracy"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _LINE_FILTER,
            _F("--status", choices=dlr_sensors.SENSOR_STATUSES),
            _F("--kind", choices=dlr_sensors.SENSOR_KINDS),
        ),
        get_one=dlr_sensors.get_sensor,
        list_fn=dlr_sensors.list_sensors,
        status=(dlr_sensors.set_sensor_status, dlr_sensors.SENSOR_STATUSES, ()),
    )
    _cf.register_group(
        sub,
        "dlrassess",
        "rating assessment",
        "dlr_assessment",
        [
            "code",
            "line",
            "assessed_on",
            "status",
            "dynamic_rating_kw",
            "uplift_bp",
            "limiting_factor",
        ],
        add=(
            dlr_assessments.add_assessment,
            (
                _F("code"),
                _LINE_REQ,
                _F("--assessed-on", **REQ),
                _F(
                    "--ambient-temp-c",
                    kw="ambient_temp_tenths",
                    conv=_cf.tenths("ambient_temp"),
                    **REQ,
                ),
                _F(
                    "--wind-speed-m-s",
                    kw="wind_speed_tenths",
                    conv=_cf.tenths("wind_speed"),
                    **REQ,
                ),
                _F("--solar-w-m2", type=int, **REQ),
                _F(
                    "--conductor-temp-c",
                    kw="conductor_temp_tenths",
                    conv=_cf.tenths("conductor_temp"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _LINE_FILTER,
            _F("--status", choices=dlr_assessments.ASSESSMENT_STATUSES),
            _F("--limiting-factor", choices=dlr_assessments.LIMITING_FACTORS),
        ),
        get_one=dlr_assessments.get_assessment,
        list_fn=dlr_assessments.list_assessments,
        status=(
            dlr_assessments.set_assessment_status,
            dlr_assessments.ASSESSMENT_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "dlrbook",
        "capacity booking",
        "dlr_booking",
        ["code", "line", "counterparty", "status", "starts_on", "ends_on", "capacity_kw"],
        add=(
            dlr_bookings.add_booking,
            (
                _F("code"),
                _LINE_REQ,
                _F("--counterparty", **REQ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _F(
                    "--capacity-kw",
                    kw="capacity_w",
                    conv=_cf.power("capacity"),
                    **REQ,
                ),
                _F(
                    "--price-per-kw-usd",
                    kw="price_cents_per_kw",
                    conv=_cf.money("price_per_kw"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _LINE_FILTER,
            _F("--status", choices=dlr_bookings.BOOKING_STATUSES),
        ),
        get_one=dlr_bookings.get_booking,
        list_fn=dlr_bookings.list_bookings,
        status=(dlr_bookings.set_booking_status, dlr_bookings.BOOKING_STATUSES, (_ON,)),
    )
