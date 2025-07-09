"""CLI for battery recycling traceability operations."""

from __future__ import annotations

from solvara import brec_assays, brec_lots, brec_passports, brec_reports, brec_transfers
from solvara import cli_fields as _cf
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_PASSPORT_REQ, _PASSPORT_FILTER = _cf.ref_fields("passport")
_LOT_REQ, _LOT_FILTER = _cf.ref_fields("lot")

_report_lines = _cf.report_lines(
    "{passport_count} battery passports ({closed_count} closed) as of "
    "{as_of}: {concern_count} with concerns, recovered "
    "{recovered_grams}g of {theoretical_grams}g theoretical",
    (
        "passports",
        [
            "passport",
            "serial",
            "site",
            "chemistry",
            "status",
            "mass_grams",
            "recovery_bp",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "brecpassport",
        "battery passport",
        "brec_passport",
        ["code", "site", "serial", "chemistry", "status", "mass_grams"],
        add=(
            brec_passports.add_passport,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--serial", **REQ),
                _F("--chemistry", choices=brec_passports.CHEMISTRIES, **REQ),
                _F("--manufacturer", **REQ),
                _F("--model", **REQ),
                _F("--manufactured-on", **REQ),
                _F(
                    "--nominal-kwh",
                    kw="nominal_wh",
                    conv=_cf.energy("nominal_energy"),
                    **REQ,
                ),
                _F("--mass-kg", kw="mass_grams", conv=_cf.mass("mass"), **REQ),
                _F(
                    "--soh-percent",
                    kw="soh_bp",
                    conv=_cf.percent("state_of_health"),
                    **REQ,
                ),
                _F("--retired-on"),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=brec_passports.PASSPORT_STATUSES),
            _F("--chemistry", choices=brec_passports.CHEMISTRIES),
        ),
        get_one=brec_passports.get_passport,
        list_fn=brec_passports.list_passports,
        status=(brec_passports.set_passport_status, brec_passports.PASSPORT_STATUSES, ()),
        extra=(
            _cf.lines_report_command(
                "report",
                "custody, mass and metal-recovery concerns",
                "brec_trace_report",
                brec_reports.trace_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_brec_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "brectransfer",
        "custody transfer",
        "brec_transfer",
        ["code", "passport", "from_party", "to_party", "status", "mass_grams"],
        add=(
            brec_transfers.add_transfer,
            (
                _F("code"),
                _PASSPORT_REQ,
                _F("--from-party", **REQ),
                _F("--to-party", **REQ),
                _F("--shipped-on", **REQ),
                _F("--mass-kg", kw="mass_grams", conv=_cf.mass("mass"), **REQ),
                _F("--document-ref", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PASSPORT_FILTER,
            _F("--status", choices=brec_transfers.TRANSFER_STATUSES),
        ),
        get_one=brec_transfers.get_transfer,
        list_fn=brec_transfers.list_transfers,
        status=(brec_transfers.set_transfer_status, brec_transfers.TRANSFER_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "breclot",
        "processing lot",
        "brec_lot",
        ["code", "passport", "process", "status", "input_grams", "output_grams"],
        add=(
            brec_lots.add_lot,
            (
                _F("code"),
                _PASSPORT_REQ,
                _F("--facility", **REQ),
                _F("--process", choices=brec_lots.PROCESSES, **REQ),
                _F("--processed-on", **REQ),
                _F(
                    "--input-kg",
                    kw="input_grams",
                    conv=_cf.mass("input_mass"),
                    **REQ,
                ),
                _F(
                    "--output-kg",
                    kw="output_grams",
                    conv=_cf.mass("output_mass"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PASSPORT_FILTER,
            _F("--status", choices=brec_lots.LOT_STATUSES),
            _F("--process", choices=brec_lots.PROCESSES),
        ),
        get_one=brec_lots.get_lot,
        list_fn=brec_lots.list_lots,
        status=(brec_lots.set_lot_status, brec_lots.LOT_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "brecassay",
        "element assay",
        "brec_assay",
        ["code", "lot", "element", "status", "recovered_grams", "recovery_bp"],
        add=(
            brec_assays.add_assay,
            (
                _F("code"),
                _LOT_REQ,
                _F("--element", choices=brec_assays.ELEMENTS, **REQ),
                _F(
                    "--theoretical-kg",
                    kw="theoretical_grams",
                    conv=_cf.mass("theoretical_mass"),
                    **REQ,
                ),
                _F(
                    "--recovered-kg",
                    kw="recovered_grams",
                    conv=_cf.mass("recovered_mass"),
                    **REQ,
                ),
                _F(
                    "--purity-percent",
                    kw="purity_bp",
                    conv=_cf.percent("purity"),
                    **REQ,
                ),
                _F("--method", choices=brec_assays.METHODS, **REQ),
                _F("--sampled-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _LOT_FILTER,
            _F("--status", choices=brec_assays.ASSAY_STATUSES),
            _F("--element", choices=brec_assays.ELEMENTS),
        ),
        get_one=brec_assays.get_assay,
        list_fn=brec_assays.list_assays,
        status=(brec_assays.set_assay_status, brec_assays.ASSAY_STATUSES, (_ON,)),
    )
