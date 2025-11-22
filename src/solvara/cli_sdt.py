"""CLI for solar thermal district operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import sdt_checks, sdt_collectors, sdt_days, sdt_plants, sdt_reports
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_PLANT_REQ, _PLANT_FILTER = _cf.ref_fields("plant")
_COLLECTOR_FILTER = _cf.ref_fields("collector")[1]

_report_lines = _cf.report_lines(
    "{plant_count} solar thermal district plants ({operating_count} operating) "
    "as of {as_of}: {concern_count} with concerns, aperture "
    "{aperture_milli_m2} milli-m2 rating {collector_rated_w} W, "
    "verified solar {verified_solar_wh} Wh delivered "
    "{verified_delivered_wh} Wh",
    (
        "plants",
        [
            "plant",
            "site",
            "status",
            "operating_collectors",
            "achieved_solar_fraction_bp",
            "target_solar_fraction_bp",
            "unverified_days",
            "overdue_checks",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "sdtplant",
        "solar thermal district plant",
        "sdt_plant",
        ["code", "site", "status", "peak_demand_kw", "target_solar_fraction_percent"],
        add=(
            sdt_plants.add_plant,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F(
                    "--design-supply-c",
                    kw="design_supply_tenths_c",
                    conv=_cf.tenths("design_supply"),
                    **REQ,
                ),
                _F(
                    "--design-return-c",
                    kw="design_return_tenths_c",
                    conv=_cf.tenths("design_return"),
                    **REQ,
                ),
                _F("--peak-demand-kw", kw="peak_demand_w", conv=_cf.power("peak_demand"), **REQ),
                _F(
                    "--annual-demand-kwh",
                    kw="annual_demand_wh",
                    conv=_cf.energy("annual_demand"),
                    **REQ,
                ),
                _F(
                    "--target-solar-percent",
                    kw="target_solar_fraction_bp",
                    conv=_cf.percent("target_solar_fraction"),
                    **REQ,
                ),
                _F("--storage-medium", choices=sdt_plants.STORAGE_MEDIA, **REQ),
                _F(
                    "--storage-capacity-kwh",
                    kw="storage_capacity_wh",
                    conv=_cf.energy("storage_capacity"),
                    **REQ,
                ),
                _F(
                    "--backup-capacity-kw",
                    kw="backup_capacity_w",
                    conv=_cf.power("backup_capacity"),
                    **REQ,
                ),
                _F("--starts-on", **REQ),
                _F("--network-ref", conv=_cf.or_empty),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=sdt_plants.PLANT_STATUSES),
            _F("--storage-medium", choices=sdt_plants.STORAGE_MEDIA),
        ),
        get_one=sdt_plants.get_plant,
        list_fn=sdt_plants.list_plants,
        status=(sdt_plants.set_plant_status, sdt_plants.PLANT_STATUSES, (_ON,)),
        extra=(
            _cf.lines_report_command(
                "report",
                "solar fraction, field and check concerns",
                "sdt_plant_report",
                sdt_reports.plant_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_sdt_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "sdtcoll",
        "solar thermal collector",
        "sdt_collector",
        ["code", "plant", "kind", "status", "rated_kw", "specific_power_w_m2"],
        add=(
            sdt_collectors.add_collector,
            (
                _F("code"),
                _PLANT_REQ,
                _F("--kind", choices=sdt_collectors.COLLECTOR_KINDS, **REQ),
                _F("--aperture-m2", kw="aperture_milli_m2", conv=_cf.milli("aperture"), **REQ),
                _F("--rated-kw", kw="rated_w", conv=_cf.power("rated"), **REQ),
                _F("--tilt-deg", kw="tilt_milli_deg", conv=_cf.milli("tilt"), **REQ),
                _F("--azimuth-deg", kw="azimuth_milli_deg", conv=_cf.milli("azimuth"), **REQ),
                _F(
                    "--efficiency-percent",
                    kw="efficiency_bp",
                    conv=_cf.percent("efficiency"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PLANT_FILTER,
            _F("--kind", choices=sdt_collectors.COLLECTOR_KINDS),
            _F("--status", choices=sdt_collectors.COLLECTOR_STATUSES),
        ),
        get_one=sdt_collectors.get_collector,
        list_fn=sdt_collectors.list_collectors,
        status=(sdt_collectors.set_collector_status, sdt_collectors.COLLECTOR_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "sdtday",
        "solar thermal day record",
        "sdt_day",
        ["code", "plant", "recorded_on", "status", "solar_fraction_bp", "delivered_kwh"],
        add=(
            sdt_days.add_day,
            (
                _F("code"),
                _PLANT_REQ,
                _F("--recorded-on", **REQ),
                _F("--irradiation-wh-m2", kw="irradiation_wh_m2", conv=int, **REQ),
                _F("--solar-heat-kwh", kw="solar_heat_wh", conv=_cf.energy("solar_heat"), **REQ),
                _F("--backup-heat-kwh", kw="backup_heat_wh", conv=_cf.energy("backup_heat"), **REQ),
                _F("--delivered-kwh", kw="delivered_wh", conv=_cf.energy("delivered"), **REQ),
                _F(
                    "--storage-start-kwh",
                    kw="storage_start_wh",
                    conv=_cf.energy("storage_start"),
                    **REQ,
                ),
                _F("--storage-end-kwh", kw="storage_end_wh", conv=_cf.energy("storage_end"), **REQ),
                _F("--supply-c", kw="supply_tenths_c", conv=_cf.tenths("supply"), **REQ),
                _F("--return-c", kw="return_tenths_c", conv=_cf.tenths("return"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PLANT_FILTER,
            _F("--status", choices=sdt_days.DAY_STATUSES),
        ),
        get_one=sdt_days.get_day,
        list_fn=sdt_days.list_days,
        status=(sdt_days.set_day_status, sdt_days.DAY_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "sdtcheck",
        "solar thermal check",
        "sdt_check",
        ["code", "plant", "kind", "result", "status", "next_due_on"],
        add=(
            sdt_checks.add_check,
            (
                _F("code"),
                _PLANT_REQ,
                _COLLECTOR_FILTER,
                _F("--kind", choices=sdt_checks.CHECK_KINDS, **REQ),
                _F("--limit", kw="limit_milli", conv=_cf.milli("limit"), **REQ),
                _F("--measured", kw="measured_milli", conv=_cf.milli("measured"), **REQ),
                _F("--result", choices=sdt_checks.CHECK_RESULTS, **REQ),
                _F("--checked-on", **REQ),
                _F("--next-due-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PLANT_FILTER,
            _COLLECTOR_FILTER,
            _F("--kind", choices=sdt_checks.CHECK_KINDS),
            _F("--result", choices=sdt_checks.CHECK_RESULTS),
            _F("--status", choices=sdt_checks.CHECK_STATUSES),
        ),
        get_one=sdt_checks.get_check,
        list_fn=sdt_checks.list_checks,
        status=(sdt_checks.set_check_status, sdt_checks.CHECK_STATUSES, (_ON,)),
    )
