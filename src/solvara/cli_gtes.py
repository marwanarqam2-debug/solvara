"""CLI for grid thermal energy storage operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import gtes_audits, gtes_checks, gtes_cycles, gtes_reports, gtes_tests, gtes_units
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_UNIT_REQ, _UNIT_FILTER = _cf.ref_fields("unit")

_report_lines = _cf.report_lines(
    "{unit_count} thermal storage units ({operating_count} operating) "
    "as of {as_of}: {concern_count} with concerns, charged {charged_wh} Wh, "
    "discharged {discharged_wh} Wh",
    (
        "units",
        [
            "unit",
            "site",
            "medium",
            "status",
            "roundtrip_bp",
            "heat_loss_bp_day",
            "tested_capacity_bp",
            "unverified_cycles",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "gtesunit",
        "thermal storage unit",
        "gtes_unit",
        ["code", "site", "medium", "status", "roundtrip_bp"],
        add=(
            gtes_units.add_unit,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F("--medium", choices=gtes_units.MEDIA, **REQ),
                _F("--capacity-kwh", kw="capacity_wh", conv=_cf.energy("capacity"), **REQ),
                _F(
                    "--charge-rate-kw",
                    kw="charge_rate_w",
                    conv=_cf.power("charge_rate"),
                    **REQ,
                ),
                _F(
                    "--discharge-rate-kw",
                    kw="discharge_rate_w",
                    conv=_cf.power("discharge_rate"),
                    **REQ,
                ),
                _F("--hot-temp-c", conv=int, **REQ),
                _F("--cold-temp-c", conv=int, **REQ),
                _F(
                    "--heat-loss-cap-percent-day",
                    kw="heat_loss_cap_bp",
                    conv=_cf.percent("heat_loss_cap"),
                    **REQ,
                ),
                _F(
                    "--roundtrip-target-percent",
                    kw="roundtrip_target_bp",
                    conv=_cf.percent("roundtrip_target"),
                    **REQ,
                ),
                _F("--starts-on", **REQ),
                _F("--permit-ref", conv=_cf.or_empty),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--medium", choices=gtes_units.MEDIA),
            _F("--status", choices=gtes_units.UNIT_STATUSES),
        ),
        get_one=gtes_units.get_unit,
        list_fn=gtes_units.list_units,
        status=(gtes_units.set_unit_status, gtes_units.UNIT_STATUSES, (_ON,)),
        extra=(
            _cf.lines_report_command(
                "report",
                "cycle, heat-loss and capacity-test concerns",
                "gtes_unit_report",
                gtes_reports.unit_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_gtes_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "gtescycle",
        "thermal cycle",
        "gtes_cycle",
        ["code", "unit", "cycle_on", "status", "roundtrip_bp"],
        add=(
            gtes_cycles.add_cycle,
            (
                _F("code"),
                _UNIT_REQ,
                _F("--cycle-on", **REQ),
                _F("--charged-kwh", kw="charged_wh", conv=_cf.energy("charged"), **REQ),
                _F(
                    "--discharged-kwh",
                    kw="discharged_wh",
                    conv=_cf.energy("discharged"),
                    **REQ,
                ),
                _F(
                    "--charge-hours",
                    kw="charge_hours_milli",
                    conv=_cf.milli("charge_hours"),
                    **REQ,
                ),
                _F(
                    "--discharge-hours",
                    kw="discharge_hours_milli",
                    conv=_cf.milli("discharge_hours"),
                    **REQ,
                ),
                _F(
                    "--start-soc-percent",
                    kw="start_soc_bp",
                    conv=_cf.percent("start_soc"),
                    **REQ,
                ),
                _F("--end-soc-percent", kw="end_soc_bp", conv=_cf.percent("end_soc"), **REQ),
                _F("--peak-temp-c", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _UNIT_FILTER,
            _F("--status", choices=gtes_cycles.CYCLE_STATUSES),
        ),
        get_one=gtes_cycles.get_cycle,
        list_fn=gtes_cycles.list_cycles,
        status=(gtes_cycles.set_cycle_status, gtes_cycles.CYCLE_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "gtesaudit",
        "heat-loss audit",
        "gtes_audit",
        ["code", "unit", "audit_on", "status", "loss_bp_per_day"],
        add=(
            gtes_audits.add_audit,
            (
                _F("code"),
                _UNIT_REQ,
                _F("--audit-on", **REQ),
                _F("--hold-hours", kw="hold_hours_milli", conv=_cf.milli("hold_hours"), **REQ),
                _F("--start-kwh", kw="start_wh", conv=_cf.energy("start"), **REQ),
                _F("--end-kwh", kw="end_wh", conv=_cf.energy("end"), **REQ),
                _F("--ambient-temp-c", conv=int, **REQ),
                _F("--surface-temp-c", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _UNIT_FILTER,
            _F("--status", choices=gtes_audits.AUDIT_STATUSES),
        ),
        get_one=gtes_audits.get_audit,
        list_fn=gtes_audits.list_audits,
        status=(gtes_audits.set_audit_status, gtes_audits.AUDIT_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "gtescheck",
        "insulation check",
        "gtes_check",
        ["code", "unit", "checked_on", "method", "status", "passable"],
        add=(
            gtes_checks.add_check,
            (
                _F("code"),
                _UNIT_REQ,
                _F("--checked-on", **REQ),
                _F("--method", choices=gtes_checks.CHECK_METHODS, **REQ),
                _F(
                    "--coverage-percent",
                    kw="coverage_bp",
                    conv=_cf.percent("coverage"),
                    **REQ,
                ),
                _F("--defects-found", conv=int, **REQ),
                _F("--max-surface-temp-c", conv=int, **REQ),
                _F("--insulation-thickness-mm", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _UNIT_FILTER,
            _F("--method", choices=gtes_checks.CHECK_METHODS),
            _F("--status", choices=gtes_checks.CHECK_STATUSES),
        ),
        get_one=gtes_checks.get_check,
        list_fn=gtes_checks.list_checks,
        status=(gtes_checks.set_check_status, gtes_checks.CHECK_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "gtescap",
        "capacity test",
        "gtes_test",
        ["code", "unit", "tested_on", "status", "tested_capacity_bp"],
        add=(
            gtes_tests.add_test,
            (
                _F("code"),
                _UNIT_REQ,
                _F("--tested-on", **REQ),
                _F("--charged-kwh", kw="charged_wh", conv=_cf.energy("charged"), **REQ),
                _F(
                    "--discharged-kwh",
                    kw="discharged_wh",
                    conv=_cf.energy("discharged"),
                    **REQ,
                ),
                _F("--hold-hours", kw="hold_hours_milli", conv=_cf.milli("hold_hours"), **REQ),
                _F("--peak-temp-c", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _UNIT_FILTER,
            _F("--status", choices=gtes_tests.TEST_STATUSES),
        ),
        get_one=gtes_tests.get_test,
        list_fn=gtes_tests.list_tests,
        status=(gtes_tests.set_test_status, gtes_tests.TEST_STATUSES, (_ON,)),
    )
