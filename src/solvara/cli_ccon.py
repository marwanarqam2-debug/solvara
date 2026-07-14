"""CLI for CO2-cured concrete plant operations."""

from __future__ import annotations

from solvara import ccon_batches, ccon_chambers, ccon_checks, ccon_lots, ccon_reports
from solvara import cli_fields as _cf
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_CHAMBER_REQ, _CHAMBER_FILTER = _cf.ref_fields("chamber")
_LOT_REQ, _LOT_FILTER = _cf.ref_fields("lot")

_report_lines = _cf.report_lines(
    "{chamber_count} curing chambers ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, "
    "{batch_count} concrete batches, "
    "{verified_uptake_kg_milli} verified milli-kg CO2 mineralised, "
    "{failed_batch_count} failed batches, "
    "{failed_check_count} failed chamber checks, "
    "{unverified_count} unverified records",
    (
        "chambers",
        [
            "chamber",
            "site",
            "product_kind",
            "chamber_mode",
            "status",
            "batches",
            "latest_strength_grade",
            "latest_health",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "cconchamber",
        "curing chamber",
        "ccon_chamber",
        ["code", "site", "product_kind", "chamber_mode", "status", "batches"],
        add=(
            ccon_chambers.add_chamber,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--plant-ref", **REQ),
                _F("--chamber-ref", **REQ),
                _F("--product-kind", choices=ccon_chambers.PRODUCT_KINDS, **REQ),
                _F("--chamber-mode", choices=ccon_chambers.CHAMBER_MODES, **REQ),
                _F("--commissioned-on", **REQ),
                _F("--capacity-m3-milli", conv=int, **REQ),
                _F("--max-co2-conc-bp", conv=int, **REQ),
                _F("--min-purity-bp", conv=int, **REQ),
                _F("--min-uptake-kg-m3-milli", conv=int, **REQ),
                _F("--min-strength-mpa-milli", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--product-kind", choices=ccon_chambers.PRODUCT_KINDS),
            _F("--chamber-mode", choices=ccon_chambers.CHAMBER_MODES),
            _F("--status", choices=ccon_chambers.CHAMBER_STATUSES),
            _F("--plant-ref"),
        ),
        get_one=ccon_chambers.get_chamber,
        list_fn=ccon_chambers.list_chambers,
        status=(
            ccon_chambers.set_chamber_status,
            ccon_chambers.CHAMBER_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "lot batch uptake strength and check concerns",
                "ccon_chamber_report",
                ccon_reports.chamber_report,
                (
                    _F("--product-kind", choices=ccon_chambers.PRODUCT_KINDS),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_ccon_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "cconlot",
        "CO2 supply lot",
        "ccon_co2_lot",
        ["code", "chamber", "source_kind", "grade", "result", "status"],
        add=(
            ccon_lots.add_lot,
            (
                _F("code"),
                _CHAMBER_REQ,
                _F("--lot-ref", **REQ),
                _F("--source-kind", choices=ccon_lots.SOURCE_KINDS, **REQ),
                _F("--received-on", **REQ),
                _F("--quantity-kg-milli", conv=int, **REQ),
                _F("--purity-bp", conv=int, **REQ),
                _F("--moisture-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CHAMBER_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--source-kind", choices=ccon_lots.SOURCE_KINDS),
            _F("--grade", choices=ccon_lots.GRADES),
            _F("--result", choices=ccon_lots.RESULTS),
            _F("--status", choices=ccon_lots.LOT_STATUSES),
        ),
        get_one=ccon_lots.get_lot,
        list_fn=ccon_lots.list_lots,
        status=(
            ccon_lots.set_lot_status,
            ccon_lots.LOT_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "cconbatch",
        "concrete batch",
        "ccon_batch",
        ["code", "chamber", "batch_ref", "strength_grade", "result", "status"],
        add=(
            ccon_batches.add_batch,
            (
                _F("code"),
                _CHAMBER_REQ,
                _LOT_REQ,
                _F("--batch-ref", **REQ),
                _F("--cured-on", **REQ),
                _F("--concrete-m3-milli", conv=int, **REQ),
                _F("--cement-kg-milli", conv=int, **REQ),
                _F("--co2-injected-kg-milli", conv=int, **REQ),
                _F("--co2-vented-kg-milli", conv=int, **REQ),
                _F("--cure-hours", conv=int, **REQ),
                _F("--chamber-co2-conc-bp", conv=int, **REQ),
                _F("--strength-mpa-milli", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CHAMBER_FILTER,
            _LOT_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--strength-grade", choices=ccon_batches.STRENGTH_GRADES),
            _F("--result", choices=ccon_batches.RESULTS),
            _F("--status", choices=ccon_batches.BATCH_STATUSES),
        ),
        get_one=ccon_batches.get_batch,
        list_fn=ccon_batches.list_batches,
        list_key="ccon_batches",
        status=(
            ccon_batches.set_batch_status,
            ccon_batches.BATCH_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "cconcheck",
        "chamber check",
        "ccon_check",
        ["code", "chamber", "health", "result", "status"],
        add=(
            ccon_checks.add_check,
            (
                _F("code"),
                _CHAMBER_REQ,
                _F("--checked-on", **REQ),
                _F("--seal-leak-bp", conv=int, **REQ),
                _F("--sensor-coverage-bp", conv=int, **REQ),
                _F("--pressure-milli-bar", conv=int, **REQ),
                _F("--humidity-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CHAMBER_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--health", choices=ccon_checks.HEALTHS),
            _F("--result", choices=ccon_checks.RESULTS),
            _F("--status", choices=ccon_checks.CHECK_STATUSES),
        ),
        get_one=ccon_checks.get_check,
        list_fn=ccon_checks.list_checks,
        status=(
            ccon_checks.set_check_status,
            ccon_checks.CHECK_STATUSES,
            (_ON,),
        ),
    )
