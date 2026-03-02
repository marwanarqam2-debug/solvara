"""CLI for enhanced geothermal stimulation operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    egs_flow_tests,
    egs_monitors,
    egs_reports,
    egs_seismic,
    egs_stages,
    egs_wells,
)
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_WELL_REQ, _WELL_FILTER = _cf.ref_fields("well")
_MONITOR_REQ, _MONITOR_FILTER = _cf.ref_fields("monitor")
_STAGE_FILTER = _F("--stage", kw="stage_code")

_report_lines = _cf.report_lines(
    "{well_count} enhanced geothermal wells ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, "
    "{completed_stage_count} completed stages, "
    "{pumping_stage_count} pumping, {red_event_count} red and "
    "{amber_event_count} amber seismic events, "
    "{unverified_event_count} unverified events",
    (
        "wells",
        [
            "well",
            "site",
            "role",
            "status",
            "completed_stages",
            "pumping_stages",
            "max_magnitude_milli",
            "red_events",
            "verified_flow_tests",
            "active_monitors",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "egswell",
        "enhanced geothermal well",
        "egs_well",
        ["code", "site", "role", "status", "completed_stages"],
        add=(
            egs_wells.add_well,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--role", choices=egs_wells.WELL_ROLES, **REQ),
                _F("--pad-ref", **REQ),
                _F("--wellbore-ref", **REQ),
                _F("--drilled-on", **REQ),
                _F("--depth-milli-m", conv=int, **REQ),
                _F("--reservoir-top-milli-m", conv=int, **REQ),
                _F("--reservoir-bottom-milli-m", conv=int, **REQ),
                _F("--target-temp-milli-c", conv=int, **REQ),
                _F("--max-pressure-milli-bar", conv=int, **REQ),
                _F("--max-rate-milli-l-s", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--role", choices=egs_wells.WELL_ROLES),
            _F("--status", choices=egs_wells.WELL_STATUSES),
            _F("--pad-ref"),
        ),
        get_one=egs_wells.get_well,
        list_fn=egs_wells.list_wells,
        status=(
            egs_wells.set_well_status,
            egs_wells.WELL_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "stimulation, seismicity and flow-test concerns",
                "egs_well_report",
                egs_reports.well_report,
                (
                    _F("--role", choices=egs_wells.WELL_ROLES),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_egs_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "egsstage",
        "stimulation stage",
        "egs_stage",
        ["code", "well", "stage_no", "status", "scheduled_on"],
        add=(
            egs_stages.add_stage,
            (
                _F("code"),
                _WELL_REQ,
                _F("--stage-no", conv=int, **REQ),
                _F("--scheduled-on", **REQ),
                _F("--planned-fluid-milli-m3", conv=int, **REQ),
                _F("--planned-proppant-kg", conv=int, **REQ),
                _F("--design-pressure-milli-bar", conv=int, **REQ),
                _F("--design-rate-milli-l-s", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _WELL_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=egs_stages.STAGE_STATUSES),
        ),
        get_one=egs_stages.get_stage,
        list_fn=egs_stages.list_stages,
        status=(
            egs_stages.set_stage_status,
            egs_stages.STAGE_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "egsmonitor",
        "microseismic monitor",
        "egs_monitor",
        ["code", "site", "kind", "status", "seismic_events"],
        add=(
            egs_monitors.add_monitor,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--array-ref", **REQ),
                _F("--kind", choices=egs_monitors.MONITOR_KINDS, **REQ),
                _F("--installed-on", **REQ),
                _F("--sensor-count", conv=int, **REQ),
                _F("--depth-milli-m", conv=int, **REQ),
                _F("--sample-rate-hz", conv=int, **REQ),
                _F(
                    "--detection-threshold-milli-mag",
                    conv=int,
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--kind", choices=egs_monitors.MONITOR_KINDS),
            _F("--status", choices=egs_monitors.MONITOR_STATUSES),
        ),
        get_one=egs_monitors.get_monitor,
        list_fn=egs_monitors.list_monitors,
        status=(
            egs_monitors.set_monitor_status,
            egs_monitors.MONITOR_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "egsseis",
        "microseismic event",
        "egs_seismic_event",
        ["code", "well", "magnitude_milli", "traffic_light", "status"],
        add=(
            egs_seismic.add_event,
            (
                _F("code"),
                _MONITOR_REQ,
                _WELL_REQ,
                _STAGE_FILTER,
                _F("--detected-at", **REQ),
                _F("--magnitude-milli", conv=int, **REQ),
                _F("--depth-milli-m", conv=int, **REQ),
                _F("--distance-milli-m", conv=int, **REQ),
                _F("--uncertainty-milli-m", conv=int, **REQ),
                _F(
                    "--quality",
                    choices=egs_seismic.EVENT_QUALITIES,
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _MONITOR_FILTER,
            _WELL_FILTER,
            _STAGE_FILTER,
            _F("--quality", choices=egs_seismic.EVENT_QUALITIES),
            _F("--status", choices=egs_seismic.EVENT_STATUSES),
        ),
        get_one=egs_seismic.get_event,
        list_fn=egs_seismic.list_events,
        status=(
            egs_seismic.set_event_status,
            egs_seismic.EVENT_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "egsflow",
        "flow test",
        "egs_flow_test",
        ["code", "well", "kind", "status", "grade"],
        add=(
            egs_flow_tests.add_test,
            (
                _F("code"),
                _WELL_REQ,
                _F("--kind", choices=egs_flow_tests.TEST_KINDS, **REQ),
                _F("--tested-on", **REQ),
                _F("--duration-minutes", conv=int, **REQ),
                _F("--rate-milli-l-s", conv=int, **REQ),
                _F("--wellhead-pressure-milli-bar", conv=int, **REQ),
                _F("--bottomhole-temp-milli-c", conv=int, **REQ),
                _F("--recovery-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _WELL_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--kind", choices=egs_flow_tests.TEST_KINDS),
            _F("--status", choices=egs_flow_tests.TEST_STATUSES),
        ),
        get_one=egs_flow_tests.get_test,
        list_fn=egs_flow_tests.list_tests,
        status=(
            egs_flow_tests.set_test_status,
            egs_flow_tests.TEST_STATUSES,
            (_ON,),
        ),
    )
