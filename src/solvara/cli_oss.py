"""CLI for offshore substation and subsea export cable operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    oss_checks,
    oss_circuits,
    oss_faults,
    oss_joints,
    oss_reports,
    oss_substations,
    oss_surveys,
)
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_SUB_REQ, _SUB_FILTER = _cf.ref_fields("substation")
_CIRCUIT_REQ, _CIRCUIT_FILTER = _cf.ref_fields("circuit")

_report_lines = _cf.report_lines(
    "{substation_count} offshore substations ({operating_count} "
    "operating) as of {as_of}: {concern_count} with concerns, "
    "route {route_milli_km} milli-km, verified surveys "
    "{verified_surveys}",
    (
        "substations",
        [
            "substation",
            "site",
            "status",
            "energised_circuits",
            "capacity_cover_bp",
            "open_faults",
            "exposed_surveys",
            "overdue_checks",
            "concern",
        ],
    ),
)


def _milli(flag: str, kw: str, label: str) -> _cf.FieldSpec:
    return _F(flag, kw=kw, conv=_cf.milli(label), **REQ)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "osssub",
        "offshore substation",
        "oss_substation",
        ["code", "site", "status", "platform_kind", "energised_circuits", "planned_circuits"],
        add=(
            oss_substations.add_substation,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F("--platform-kind", choices=oss_substations.PLATFORM_KINDS, **REQ),
                _milli("--array-voltage-kv", "array_voltage_milli_kv", "array_voltage"),
                _milli("--export-voltage-kv", "export_voltage_milli_kv", "export_voltage"),
                _milli("--rated-mva", "rated_milli_mva", "rated"),
                _milli("--water-depth-m", "water_depth_milli_m", "water_depth"),
                _milli("--distance-km", "distance_milli_km", "distance"),
                _F("--planned-circuits", conv=int, **REQ),
                _F("--starts-on", **REQ),
                _F("--grid-ref", conv=_cf.or_empty),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=oss_substations.SUBSTATION_STATUSES),
            _F("--platform-kind", choices=oss_substations.PLATFORM_KINDS),
        ),
        get_one=oss_substations.get_substation,
        list_fn=oss_substations.list_substations,
        status=(oss_substations.set_substation_status, oss_substations.SUBSTATION_STATUSES, (_ON,)),
        extra=(
            _cf.lines_report_command(
                "report",
                "circuit, burial and fault concerns",
                "oss_substation_report",
                oss_reports.substation_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_oss_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "osscircuit",
        "export circuit",
        "oss_circuit",
        ["code", "substation", "kind", "status", "route_km", "rated_mva"],
        add=(
            oss_circuits.add_circuit,
            (
                _F("code"),
                _SUB_REQ,
                _F("--kind", choices=oss_circuits.CIRCUIT_KINDS, **REQ),
                _milli("--route-km", "route_milli_km", "route"),
                _milli("--voltage-kv", "voltage_milli_kv", "voltage"),
                _milli("--conductor-mm2", "conductor_milli_mm2", "conductor"),
                _milli("--continuous-a", "continuous_milli_a", "continuous"),
                _milli("--rated-mva", "rated_milli_mva", "rated"),
                _milli("--burial-target-m", "burial_target_milli_m", "burial_target"),
                _F("--landing-ref", conv=_cf.or_empty),
                _NOTE,
            ),
        ),
        list_filters=(
            _SUB_FILTER,
            _F("--kind", choices=oss_circuits.CIRCUIT_KINDS),
            _F("--status", choices=oss_circuits.CIRCUIT_STATUSES),
        ),
        get_one=oss_circuits.get_circuit,
        list_fn=oss_circuits.list_circuits,
        status=(oss_circuits.set_circuit_status, oss_circuits.CIRCUIT_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "ossjoint",
        "cable joint",
        "oss_joint",
        ["code", "circuit", "kind", "status", "chainage_km", "installed_on"],
        add=(
            oss_joints.add_joint,
            (
                _F("code"),
                _CIRCUIT_REQ,
                _F("--kind", choices=oss_joints.JOINT_KINDS, **REQ),
                _milli("--chainage-km", "chainage_milli_km", "chainage"),
                _milli("--water-depth-m", "water_depth_milli_m", "water_depth"),
                _F("--installed-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CIRCUIT_FILTER,
            _F("--kind", choices=oss_joints.JOINT_KINDS),
            _F("--status", choices=oss_joints.JOINT_STATUSES),
        ),
        get_one=oss_joints.get_joint,
        list_fn=oss_joints.list_joints,
        status=(oss_joints.set_joint_status, oss_joints.JOINT_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "osssurvey",
        "burial survey",
        "oss_survey",
        ["code", "circuit", "recorded_on", "status", "min_burial_m", "exposed_m"],
        add=(
            oss_surveys.add_survey,
            (
                _F("code"),
                _CIRCUIT_REQ,
                _F("--recorded-on", **REQ),
                _milli("--surveyed-km", "surveyed_milli_km", "surveyed"),
                _milli("--min-burial-m", "min_burial_milli_m", "min_burial"),
                _milli("--mean-burial-m", "mean_burial_milli_m", "mean_burial"),
                _milli("--exposed-m", "exposed_milli_m", "exposed"),
                _F("--free-spans", conv=int, **REQ),
                _milli("--max-span-m", "max_span_milli_m", "max_span"),
                _F("--protection-kind", choices=oss_surveys.PROTECTION_KINDS, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CIRCUIT_FILTER,
            _F("--protection-kind", choices=oss_surveys.PROTECTION_KINDS),
            _F("--status", choices=oss_surveys.SURVEY_STATUSES),
        ),
        get_one=oss_surveys.get_survey,
        list_fn=oss_surveys.list_surveys,
        status=(oss_surveys.set_survey_status, oss_surveys.SURVEY_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "osscheck",
        "thermal check",
        "oss_check",
        ["code", "circuit", "kind", "result", "status", "next_due_on"],
        add=(
            oss_checks.add_check,
            (
                _F("code"),
                _CIRCUIT_REQ,
                _F("--kind", choices=oss_checks.CHECK_KINDS, **REQ),
                _F(
                    "--limit-temp-c",
                    kw="limit_temp_tenths_c",
                    conv=_cf.tenths("limit_temp"),
                    **REQ,
                ),
                _F(
                    "--measured-temp-c",
                    kw="measured_temp_tenths_c",
                    conv=_cf.tenths("measured_temp"),
                    **REQ,
                ),
                _milli("--load-a", "load_milli_a", "load"),
                _milli("--assessed-a", "assessed_milli_a", "assessed"),
                _F("--result", choices=oss_checks.CHECK_RESULTS, **REQ),
                _F("--checked-on", **REQ),
                _F("--next-due-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CIRCUIT_FILTER,
            _F("--kind", choices=oss_checks.CHECK_KINDS),
            _F("--result", choices=oss_checks.CHECK_RESULTS),
            _F("--status", choices=oss_checks.CHECK_STATUSES),
        ),
        get_one=oss_checks.get_check,
        list_fn=oss_checks.list_checks,
        status=(oss_checks.set_check_status, oss_checks.CHECK_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "ossfault",
        "cable fault",
        "oss_fault",
        ["code", "circuit", "kind", "status", "occurred_on", "lost_mva"],
        add=(
            oss_faults.add_fault,
            (
                _F("code"),
                _CIRCUIT_REQ,
                _F("--kind", choices=oss_faults.FAULT_KINDS, **REQ),
                _F("--occurred-on", **REQ),
                _milli("--chainage-km", "chainage_milli_km", "chainage"),
                _milli("--lost-mva", "lost_milli_mva", "lost"),
                _NOTE,
            ),
        ),
        list_filters=(
            _CIRCUIT_FILTER,
            _F("--kind", choices=oss_faults.FAULT_KINDS),
            _F("--status", choices=oss_faults.FAULT_STATUSES),
        ),
        get_one=oss_faults.get_fault,
        list_fn=oss_faults.list_faults,
        status=(oss_faults.set_fault_status, oss_faults.FAULT_STATUSES, (_ON,)),
    )
