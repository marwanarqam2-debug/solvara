"""CLI for CSP plants, heliostat fields, receivers and storage."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import csp, csp_fields, csp_reports, csp_thermal
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, milli, opt, or_empty, percent, power, tenths = (
    _cf.energy,
    _cf.milli,
    _cf.opt,
    _cf.or_empty,
    _cf.percent,
    _cf.power,
    _cf.tenths,
)
headline_lines = _cf.headline_lines
lines_report_command = _cf.lines_report_command

_PLANT: Columns = [
    "code",
    "site",
    "name",
    "technology",
    ("rated_kw", "rated kW"),
    ("thermal_capacity_kw", "thermal kW"),
    "status",
    "field_count",
    "aperture_used_bp",
    "storage_fill_bp",
    "open_dispatches",
]
_FIELD: Columns = [
    "code",
    "plant",
    "site",
    "mirror_count",
    ("mirror_area_m2", "mirror m2"),
    "reflectivity_target_bp",
    "wash_interval_days",
    "status",
    "latest_reflectivity_bp",
    "below_target",
    "last_washed_on",
]
_RECEIVER: Columns = [
    "code",
    "plant",
    "site",
    "kind",
    ("rated_thermal_kw", "thermal kW"),
    ("max_temp_c", "max C"),
    "efficiency_bp",
    "status",
    "open_dispatches",
]
_STORAGE: Columns = [
    "code",
    "plant",
    "site",
    "medium",
    ("capacity_thermal_kwh", "capacity kWh"),
    ("stored_thermal_kwh", "stored kWh"),
    "fill_bp",
    "status",
    "open_dispatches",
]
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_SITE_FILTER = _F("--site", kw="site_code")
_PLANT_REQ = _F("--plant", kw="plant_code", **REQ)
_PLANT_FILTER = _F("--plant", kw="plant_code")


def _storage_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['storage_count']} storage units, fill {report['fill_bp']} bp,"
        f" {report['below_reserve_count']} below reserve;"
        f" {report['below_min_level_count']} fluid stocks below minimum",
        (
            list(report["storage_units"]),
            [
                "storage",
                "plant",
                "medium",
                "status",
                "stored_thermal_kwh",
                "fill_bp",
                "below_reserve",
            ],
        ),
        (
            list(report["fluid_stocks"]),
            ["stock", "plant", "fluid_kind", "inventory_kg", "min_level_kg", "below_min_level"],
        ),
    )


def _plant_group(sub: SubParsers) -> None:
    unit = ("csp_plant", _PLANT)
    command_group(
        sub,
        "cspplant",
        "concentrated solar thermal plant register",
        (
            _E(
                "add",
                "register a CSP plant at a site",
                *unit,
                csp.add_plant,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _F("--name", **REQ),
                    _F("--technology", choices=csp.PLANT_TECHNOLOGIES, **REQ),
                    _F("--rated-kw", kw="rated_power_w", conv=power("rated_power"), **REQ),
                    _F(
                        "--thermal-capacity-kw",
                        kw="thermal_capacity_w",
                        conv=power("thermal_capacity"),
                        **REQ,
                    ),
                    _F(
                        "--aperture-m2",
                        kw="aperture_area_milli_m2",
                        conv=milli("aperture_m2"),
                        **REQ,
                    ),
                    _F("--design-dni-w-m2", type=int, **REQ),
                    _F(
                        "--cold-temp-c",
                        kw="cold_temp_tenths_c",
                        conv=tenths("cold_temp_c"),
                        **REQ,
                    ),
                    _F(
                        "--hot-temp-c",
                        kw="hot_temp_tenths_c",
                        conv=tenths("hot_temp_c"),
                        **REQ,
                    ),
                    _F(
                        "--min-load-percent",
                        kw="min_load_bp",
                        conv=percent("min_load"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list CSP plants with field/storage totals",
                "csp_plants",
                _PLANT,
                csp.list_plants,
                (
                    _SITE_FILTER,
                    _F("--status", choices=csp.PLANT_STATUSES),
                    _F("--technology", choices=csp.PLANT_TECHNOLOGIES),
                ),
            ),
            _R("show", "show one CSP plant", *unit, csp.get_plant, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/commissioning/operating/maintenance/decommissioned",
                "csp_plant",
                csp.set_plant_status,
                csp.PLANT_STATUSES,
            ),
        ),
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
                csp_thermal.add_storage,
                (
                    _F("code"),
                    _PLANT_REQ,
                    _F("--medium", choices=csp_thermal.STORAGE_MEDIA, **REQ),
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
                csp_thermal.list_storage,
                (
                    _PLANT_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=csp_thermal.STORAGE_STATUSES),
                    _F("--medium", choices=csp_thermal.STORAGE_MEDIA),
                ),
            ),
            _R(
                "show",
                "show one thermal storage unit",
                *unit,
                csp_thermal.get_storage,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "draft/active/maintenance/retired (drained)",
                "thermal_storage_unit",
                csp_thermal.set_storage_status,
                csp_thermal.STORAGE_STATUSES,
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
