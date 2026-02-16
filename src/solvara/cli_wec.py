"""CLI for wave-energy converter array operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import wec_devices, wec_moorings, wec_pto, wec_pto_tests, wec_survival
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_DEVICE_REQ, _DEVICE_FILTER = _cf.ref_fields("device")
_PTO_REQ, _PTO_FILTER = _cf.ref_fields("pto")

_report_lines = _cf.report_lines(
    "{device_count} WEC devices ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, rated "
    "{rated_kw} kW, {installed_moorings} installed mooring "
    "lines, {open_survival_events} open survival events",
    (
        "devices",
        [
            "device",
            "device_type",
            "array_ref",
            "status",
            "rated_kw",
            "installed_moorings",
            "failed_moorings",
            "overdue_inspections",
            "active_pto_systems",
            "latest_efficiency_bp",
            "open_survival_events",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "wecdevice",
        "WEC device",
        "wec_device",
        ["code", "site", "device_type", "array_ref", "status", "rated_kw"],
        add=(
            wec_devices.add_device,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--device-type", choices=wec_devices.DEVICE_TYPES, **REQ),
                _F("--array-ref", **REQ),
                _F("--position-ref", **REQ),
                _F("--rated-kw", conv=int, **REQ),
                _F("--capture-width-tenths-m", conv=int, **REQ),
                _F("--water-depth-m", conv=int, **REQ),
                _F("--operating-hs-tenths", conv=int, **REQ),
                _F("--survival-hs-tenths", conv=int, **REQ),
                _F("--commissioned-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--device-type", choices=wec_devices.DEVICE_TYPES),
            _F("--status", choices=wec_devices.DEVICE_STATUSES),
            _F("--array-ref"),
        ),
        get_one=wec_devices.get_device,
        list_fn=wec_devices.list_devices,
        status=(
            wec_devices.set_device_status,
            wec_devices.DEVICE_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "mooring, PTO, test and survival concerns",
                "wec_device_report",
                wec_survival.device_report,
                (
                    _F("--device-type", choices=wec_devices.DEVICE_TYPES),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_wec_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "wecmooring",
        "WEC mooring line",
        "wec_mooring",
        ["code", "device", "line_ref", "line_type", "anchor_type", "status"],
        add=(
            wec_moorings.add_mooring,
            (
                _F("code"),
                _DEVICE_REQ,
                _F("--line-ref", **REQ),
                _F("--line-type", choices=wec_moorings.LINE_TYPES, **REQ),
                _F("--anchor-type", choices=wec_moorings.ANCHOR_TYPES, **REQ),
                _F("--design-load-kn", conv=int, **REQ),
                _F("--pretension-kn", conv=int, **REQ),
                _F("--planned-on", **REQ),
                _F("--inspection-due-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _DEVICE_FILTER,
            _F("--line-type", choices=wec_moorings.LINE_TYPES),
            _F("--anchor-type", choices=wec_moorings.ANCHOR_TYPES),
            _F("--status", choices=wec_moorings.MOORING_STATUSES),
        ),
        get_one=wec_moorings.get_mooring,
        list_fn=wec_moorings.list_moorings,
        status=(
            wec_moorings.set_mooring_status,
            wec_moorings.MOORING_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "wecpto",
        "WEC PTO system",
        "wec_pto_system",
        ["code", "device", "pto_type", "status", "rated_pressure_bar"],
        add=(
            wec_pto.add_pto,
            (
                _F("code"),
                _DEVICE_REQ,
                _F("--pto-type", choices=wec_pto.PTO_TYPES, **REQ),
                _F("--rated-pressure-bar", conv=int, **REQ),
                _F("--relief-pressure-bar", conv=int, **REQ),
                _F("--commissioned-on", **REQ),
                _F("--fluid-ref", conv=_cf.or_empty),
                _F("--accumulator-litres", conv=_cf.opt(int, 0)),
                _NOTE,
            ),
        ),
        list_filters=(
            _DEVICE_FILTER,
            _F("--pto-type", choices=wec_pto.PTO_TYPES),
            _F("--status", choices=wec_pto.PTO_STATUSES),
        ),
        get_one=wec_pto.get_pto,
        list_fn=wec_pto.list_ptos,
        status=(
            wec_pto.set_pto_status,
            wec_pto.PTO_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "wecptest",
        "WEC PTO test",
        "wec_pto_test",
        ["code", "pto", "tested_on", "status", "efficiency_bp", "outcome"],
        add=(
            wec_pto_tests.add_test,
            (
                _F("code"),
                _PTO_REQ,
                _F("--tested-on", **REQ),
                _F("--hs-tenths", conv=int, **REQ),
                _F("--period-tenths", conv=int, **REQ),
                _F("--absorbed-kw", conv=int, **REQ),
                _F("--electrical-kw", conv=int, **REQ),
                _F("--peak-pressure-bar", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PTO_FILTER,
            _F("--status", choices=wec_pto_tests.TEST_STATUSES),
        ),
        get_one=wec_pto_tests.get_test,
        list_fn=wec_pto_tests.list_tests,
        status=(
            wec_pto_tests.set_test_status,
            wec_pto_tests.TEST_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "wecsurvival",
        "WEC survival event",
        "wec_survival_event",
        ["code", "device", "trigger_kind", "started_on", "status", "peak_hs_tenths"],
        add=(
            wec_survival.add_event,
            (
                _F("code"),
                _DEVICE_REQ,
                _F("--trigger-kind", choices=wec_survival.TRIGGER_KINDS, **REQ),
                _F("--started-on", **REQ),
                _F("--peak-hs-tenths", conv=int, **REQ),
                _F("--peak-wind-kmh", conv=_cf.opt(int, 0)),
                _NOTE,
            ),
        ),
        list_filters=(
            _DEVICE_FILTER,
            _F("--trigger-kind", choices=wec_survival.TRIGGER_KINDS),
            _F("--status", choices=wec_survival.EVENT_STATUSES),
        ),
        get_one=wec_survival.get_event,
        list_fn=wec_survival.list_events,
        status=(
            wec_survival.set_event_status,
            wec_survival.EVENT_STATUSES,
            (_ON,),
        ),
    )
