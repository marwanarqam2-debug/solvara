"""CLI for CSP plants, heliostat fields, receivers and storage."""

from __future__ import annotations  # noqa: I001

from solvara import cli_fields as _cf
from solvara import csp_fields, csp_reports, csp_storage_units, csp_thermal
from solvara.cli_common import SubParsers, command_group

from solvara.cli_csp_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    energy as energy,
    milli as milli,
    opt as opt,
    or_empty as or_empty,
    percent as percent,
    power as power,
    tenths as tenths,
    headline_lines as headline_lines,
    lines_report_command as lines_report_command,
    _PLANT as _PLANT,
    _FIELD as _FIELD,
    _RECEIVER as _RECEIVER,
    _STORAGE as _STORAGE,
    _NOTE as _NOTE,
    _ON as _ON,
    _CODE_ONLY as _CODE_ONLY,
    _SITE_FILTER as _SITE_FILTER,
    _PLANT_REQ as _PLANT_REQ,
    _PLANT_FILTER as _PLANT_FILTER,
    _storage_lines as _storage_lines,
    _plant_group as _plant_group,
)


def _field_group(sub: SubParsers) -> None:
    unit = ("heliostat_field", _FIELD)
    command_group(
        sub,
        "heliofield",
        "heliostat field register and mirror-due reporting",
        (
            _E(
                "add",
                "register a heliostat field at a CSP plant",
                *unit,
                csp_fields.add_field,
                (
                    _F("code"),
                    _PLANT_REQ,
                    _F("--mirror-count", type=int, **REQ),
                    _F(
                        "--mirror-area-m2",
                        kw="mirror_area_milli_m2",
                        conv=milli("mirror_area_m2"),
                        **REQ,
                    ),
                    _F(
                        "--reflectivity-target-percent",
                        kw="reflectivity_target_bp",
                        conv=percent("reflectivity_target"),
                        **REQ,
                    ),
                    _F("--wash-interval-days", type=int, **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list heliostat fields with latest reflectivity",
                "heliostat_fields",
                _FIELD,
                csp_fields.list_fields,
                (
                    _PLANT_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=csp_fields.FIELD_STATUSES),
                ),
            ),
            _R("show", "show one heliostat field", *unit, csp_fields.get_field, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/active/maintenance/retired",
                "heliostat_field",
                csp_fields.set_field_status,
                csp_fields.FIELD_STATUSES,
            ),
            lines_report_command(
                "mirror-report",
                "active fields vs reflectivity target and wash interval",
                "csp_mirrors",
                csp_reports.mirror_report,
                (
                    _F("--as-of", **REQ),
                    _SITE_FILTER,
                    _PLANT_FILTER,
                    _F("--field", kw="field_code"),
                ),
                lambda report: headline_lines(
                    f"{report['due_count']} of {report['field_count']} active fields"
                    f" due as of {report['as_of']};"
                    f" {report['below_target_count']} below target,"
                    f" {report['wash_overdue_count']} wash-overdue",
                    (
                        list(report["fields"]),
                        [
                            "field",
                            "plant",
                            "target_bp",
                            "latest_reflectivity_bp",
                            "days_since_wash",
                            "due",
                        ],
                    ),
                ),
                negative="has_due",
            ),
        ),
    )


def _receiver_group(sub: SubParsers) -> None:
    unit = ("csp_receiver", _RECEIVER)
    command_group(
        sub,
        "cspreceiver",
        "CSP receiver register",
        (
            _E(
                "add",
                "register a receiver at a CSP plant",
                *unit,
                csp_thermal.add_receiver,
                (
                    _F("code"),
                    _PLANT_REQ,
                    _F("--kind", choices=csp_thermal.RECEIVER_KINDS, **REQ),
                    _F(
                        "--rated-thermal-kw",
                        kw="rated_thermal_w",
                        conv=power("rated_thermal"),
                        **REQ,
                    ),
                    _F(
                        "--max-temp-c",
                        kw="max_temp_tenths_c",
                        conv=tenths("max_temp_c"),
                        **REQ,
                    ),
                    _F(
                        "--efficiency-percent",
                        kw="efficiency_bp",
                        conv=percent("efficiency"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list CSP receivers",
                "csp_receivers",
                _RECEIVER,
                csp_thermal.list_receivers,
                (
                    _PLANT_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=csp_thermal.RECEIVER_STATUSES),
                    _F("--kind", choices=csp_thermal.RECEIVER_KINDS),
                ),
            ),
            _R("show", "show one CSP receiver", *unit, csp_thermal.get_receiver, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/active/maintenance/retired",
                "csp_receiver",
                csp_thermal.set_receiver_status,
                csp_thermal.RECEIVER_STATUSES,
            ),
        ),
    )


def _storage_group(sub: SubParsers) -> None:
    unit = ("thermal_storage_unit", _STORAGE)
    command_group(
        sub,
        "thermalstorage",
        "molten-salt thermal storage register and fill reporting",
        (
            _E(
                "add",
                "register a thermal storage unit at a CSP plant",
                *unit,
                csp_storage_units.add_storage,
                (
                    _F("code"),
                    _PLANT_REQ,
                    _F("--medium", choices=csp_storage_units.STORAGE_MEDIA, **REQ),
                    _F(
                        "--capacity-kwh",
                        kw="capacity_thermal_wh",
                        conv=energy("capacity_kwh"),
                        **REQ,
                    ),
                    _F(
                        "--charge-rate-kw",
                        kw="charge_rate_w",
                        conv=power("charge_rate"),
                        **REQ,
                    ),
                    _F(
                        "--discharge-rate-kw",
                        kw="discharge_rate_w",
                        conv=power("discharge_rate"),
                        **REQ,
                    ),
                    _F(
                        "--hot-tank-kg",
                        kw="hot_tank_capacity_kg",
                        type=int,
                        conv=opt(lambda v: int(v), 0),
                    ),
                    _F(
                        "--cold-tank-kg",
                        kw="cold_tank_capacity_kg",
                        type=int,
                        conv=opt(lambda v: int(v), 0),
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list thermal storage units with fill",
                "thermal_storage_units",
                _STORAGE,
                csp_storage_units.list_storage,
                (
                    _PLANT_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=csp_storage_units.STORAGE_STATUSES),
                    _F("--medium", choices=csp_storage_units.STORAGE_MEDIA),
                ),
            ),
            _R(
                "show",
                "show one thermal storage unit",
                *unit,
                csp_storage_units.get_storage,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "draft/active/maintenance/retired (drained)",
                "thermal_storage_unit",
                csp_storage_units.set_storage_status,
                csp_storage_units.STORAGE_STATUSES,
            ),
            lines_report_command(
                "storage-report",
                "storage fill vs reserve and fluid below minimum",
                "csp_storage",
                csp_reports.storage_report,
                (
                    _SITE_FILTER,
                    _PLANT_FILTER,
                    _F(
                        "--reserve-percent",
                        kw="reserve_bp",
                        conv=opt(percent("reserve"), csp_reports.DEFAULT_RESERVE_BP),
                    ),
                ),
                _storage_lines,
                negative="has_concern",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    from solvara import cli_csp_ops

    _plant_group(sub)
    _field_group(sub)
    _receiver_group(sub)
    _storage_group(sub)
    cli_csp_ops.register(sub)
