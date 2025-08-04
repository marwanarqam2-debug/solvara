"""CLI for geothermal brine lithium extraction operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import glith_assays, glith_batches, glith_fields, glith_products, glith_reports
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_FIELD_REQ, _FIELD_FILTER = _cf.ref_fields("field")
_BATCH_REQ, _BATCH_FILTER = _cf.ref_fields("batch")

_report_lines = _cf.report_lines(
    "{field_count} brine fields ({operating_count} operating) as of "
    "{as_of}: {concern_count} with concerns, recovered "
    "{recovered_grams}g of {theoretical_grams}g in feed",
    (
        "fields",
        [
            "field",
            "site",
            "technology",
            "status",
            "recovery_bp",
            "reinjection_bp",
            "mg_li_ratio_milli",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "glithfield",
        "brine field",
        "glith_field",
        ["code", "site", "reservoir", "technology", "status", "nameplate_grams_day"],
        add=(
            glith_fields.add_field,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--reservoir", **REQ),
                _F("--technology", choices=glith_fields.TECHNOLOGIES, **REQ),
                _F("--design-flow-litres-day", type=int, **REQ),
                _F("--feed-grade-mg-l", type=int, **REQ),
                _F(
                    "--recovery-target-percent",
                    kw="recovery_target_bp",
                    conv=_cf.percent("recovery_target"),
                    **REQ,
                ),
                _F("--commissioned-on"),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=glith_fields.FIELD_STATUSES),
            _F("--technology", choices=glith_fields.TECHNOLOGIES),
        ),
        get_one=glith_fields.get_field,
        list_fn=glith_fields.list_fields,
        status=(glith_fields.set_field_status, glith_fields.FIELD_STATUSES, ()),
        extra=(
            _cf.lines_report_command(
                "report",
                "yield, reinjection and chemistry concerns",
                "glith_brine_report",
                glith_reports.brine_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_glith_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "glithbatch",
        "extraction batch",
        "glith_batch",
        ["code", "field", "run_on", "status", "recovered_grams", "recovery_bp"],
        add=(
            glith_batches.add_batch,
            (
                _F("code"),
                _FIELD_REQ,
                _F("--run-on", **REQ),
                _F("--brine-litres", type=int, **REQ),
                _F("--feed-grade-mg-l", type=int, **REQ),
                _F(
                    "--recovered-kg",
                    kw="recovered_grams",
                    conv=_cf.mass("recovered_mass"),
                    **REQ,
                ),
                _F("--spent-litres", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _FIELD_FILTER,
            _F("--status", choices=glith_batches.BATCH_STATUSES),
        ),
        get_one=glith_batches.get_batch,
        list_fn=glith_batches.list_batches,
        status=(glith_batches.set_batch_status, glith_batches.BATCH_STATUSES, (_ON,)),
        list_key="glith_batches",
    )
    _cf.register_group(
        sub,
        "glithassay",
        "brine assay",
        "glith_assay",
        ["code", "field", "sampled_on", "status", "lithium_mg_l", "mg_li_ratio_milli"],
        add=(
            glith_assays.add_assay,
            (
                _F("code"),
                _FIELD_REQ,
                _F("--sampled-on", **REQ),
                _F("--lithium-mg-l", type=int, **REQ),
                _F("--magnesium-mg-l", type=int, **REQ),
                _F("--calcium-mg-l", type=int, **REQ),
                _F("--silica-mg-l", type=int, **REQ),
                _F("--boron-mg-l", type=int, **REQ),
                _F("--method", choices=glith_assays.METHODS, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _FIELD_FILTER,
            _F("--status", choices=glith_assays.ASSAY_STATUSES),
            _F("--method", choices=glith_assays.METHODS),
        ),
        get_one=glith_assays.get_assay,
        list_fn=glith_assays.list_assays,
        status=(glith_assays.set_assay_status, glith_assays.ASSAY_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "glithproduct",
        "product lot",
        "glith_product",
        ["code", "batch", "field", "compound", "status", "mass_grams", "lithium_grams"],
        add=(
            glith_products.add_product,
            (
                _F("code"),
                _BATCH_REQ,
                _F("--compound", choices=glith_products.COMPOUNDS, **REQ),
                _F("--mass-kg", kw="mass_grams", conv=_cf.mass("mass"), **REQ),
                _F(
                    "--purity-percent",
                    kw="purity_bp",
                    conv=_cf.percent("purity"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _BATCH_FILTER,
            _FIELD_FILTER,
            _F("--status", choices=glith_products.PRODUCT_STATUSES),
            _F("--compound", choices=glith_products.COMPOUNDS),
        ),
        get_one=glith_products.get_product,
        list_fn=glith_products.list_products,
        status=(
            glith_products.set_product_status,
            glith_products.PRODUCT_STATUSES,
            (_ON, _F("--buyer")),
        ),
    )
