"""CLI for green cement kiln electrification operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import gck_batches, gck_checks, gck_fuel, gck_lines, gck_reports
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_LINE_REQ, _LINE_FILTER = _cf.ref_fields("line")
_LOT_REQ, _LOT_FILTER = _cf.ref_fields("fuel-lot")

_report_lines = _cf.report_lines(
    "{line_count} kiln lines ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, "
    "{batch_count} clinker batches, "
    "{verified_clinker_kg_milli} verified milli-kg clinker, "
    "{failed_batch_count} failed batches, "
    "{failed_check_count} failed emissions checks, "
    "{unverified_count} unverified records",
    (
        "lines",
        [
            "line",
            "site",
            "heating_kind",
            "status",
            "batches",
            "mean_carbon_milli_kg_t",
            "mean_grade",
            "electric_share_bp",
            "latest_health",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "gckline",
        "kiln line",
        "gck_kiln_line",
        ["code", "site", "kiln_kind", "heating_kind", "status", "batches"],
        add=(
            gck_lines.add_line,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--plant-ref", **REQ),
                _F("--line-ref", **REQ),
                _F("--kiln-kind", choices=gck_lines.KILN_KINDS, **REQ),
                _F("--heating-kind", choices=gck_lines.HEATING_KINDS, **REQ),
                _F("--commissioned-on", **REQ),
                _F("--rated-clinker-tpd", conv=int, **REQ),
                _F("--rated-power-kw", conv=int, **REQ),
                _F("--max-burning-temp-milli-c", conv=int, **REQ),
                _F("--min-electric-share-bp", conv=int, **REQ),
                _F("--max-carbon-milli-kg-t", conv=int, **REQ),
                _F("--design-life-years", conv=int, **REQ),
                _NOTE,
            ),
        ),
        # No argparse choices on the heating-kind filters: the
        # lister/report validate with typed bad_choice instead.
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--kiln-kind", choices=gck_lines.KILN_KINDS),
            _F("--heating-kind"),
            _F("--status", choices=gck_lines.LINE_STATUSES),
            _F("--plant-ref"),
        ),
        get_one=gck_lines.get_line,
        list_fn=gck_lines.list_lines,
        status=(
            gck_lines.set_line_status,
            gck_lines.LINE_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "fuel batch carbon electric-share and emissions concerns",
                "gck_line_report",
                gck_reports.line_report,
                (
                    _F("--heating-kind"),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_gck_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "gckfuel",
        "alternative-fuel lot",
        "gck_fuel_lot",
        ["code", "line", "fuel_kind", "status", "usable_kg_milli"],
        add=(
            gck_fuel.add_lot,
            (
                _F("code"),
                _LINE_REQ,
                _F("--lot-ref", **REQ),
                _F("--fuel-kind", choices=gck_fuel.FUEL_KINDS, **REQ),
                _F("--received-on", **REQ),
                _F("--quantity-kg-milli", conv=int, **REQ),
                _F("--calorific-milli-mj-kg", conv=int, **REQ),
                _F("--moisture-bp", conv=int, **REQ),
                _F("--ash-bp", conv=int, **REQ),
                _F("--chlorine-milli-ppm", conv=int, **REQ),
                _F("--biogenic-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _LINE_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--fuel-kind", choices=gck_fuel.FUEL_KINDS),
            _F("--status", choices=gck_fuel.LOT_STATUSES),
        ),
        get_one=gck_fuel.get_lot,
        list_fn=gck_fuel.list_lots,
        status=(
            gck_fuel.set_lot_status,
            gck_fuel.LOT_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "gckbatch",
        "clinker batch",
        "gck_clinker_batch",
        ["code", "line", "carbon_intensity_milli_kg_t", "grade", "result", "status"],
        add=(
            gck_batches.add_batch,
            (
                _F("code"),
                _LINE_REQ,
                _LOT_REQ,
                _F("--batch-ref", **REQ),
                _F("--produced-on", **REQ),
                _F("--clinker-kg-milli", conv=int, **REQ),
                _F("--raw-meal-kg-milli", conv=int, **REQ),
                _F("--electricity-kwh-milli", conv=int, **REQ),
                _F("--thermal-kwh-milli", conv=int, **REQ),
                _F("--alt-fuel-kg-milli", conv=int, **REQ),
                _F("--process-co2-kg-milli", conv=int, **REQ),
                _F("--fuel-co2-kg-milli", conv=int, **REQ),
                _F("--electricity-co2-kg-milli", conv=int, **REQ),
                _F("--free-lime-bp", conv=int, **REQ),
                _F("--c3s-bp", conv=int, **REQ),
                _F("--burning-temp-milli-c", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _LINE_FILTER,
            _LOT_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--grade", choices=gck_batches.GRADES),
            _F("--result", choices=gck_batches.RESULTS),
            _F("--status", choices=gck_batches.BATCH_STATUSES),
        ),
        get_one=gck_batches.get_batch,
        list_fn=gck_batches.list_batches,
        status=(
            gck_batches.set_batch_status,
            gck_batches.BATCH_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "gckcheck",
        "emissions check",
        "gck_emissions_check",
        ["code", "line", "health", "result", "status"],
        add=(
            gck_checks.add_check,
            (
                _F("code"),
                _LINE_REQ,
                _F("--checked-on", **REQ),
                _F("--stack-temp-milli-c", conv=int, **REQ),
                _F("--oxygen-bp", conv=int, **REQ),
                _F("--flow-milli-m3-s", conv=int, **REQ),
                _F("--nox-milli-mg-m3", conv=int, **REQ),
                _F("--so2-milli-mg-m3", conv=int, **REQ),
                _F("--dust-milli-mg-m3", conv=int, **REQ),
                _F("--co-milli-mg-m3", conv=int, **REQ),
                _F("--mercury-milli-ug-m3", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _LINE_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--health", choices=gck_checks.HEALTHS),
            _F("--result", choices=gck_checks.RESULTS),
            _F("--status", choices=gck_checks.CHECK_STATUSES),
        ),
        get_one=gck_checks.get_check,
        list_fn=gck_checks.list_checks,
        status=(
            gck_checks.set_check_status,
            gck_checks.CHECK_STATUSES,
            (_ON,),
        ),
    )
