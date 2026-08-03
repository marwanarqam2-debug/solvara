"""CLI for SAF e-kerosene plant operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import saf_assays, saf_batches, saf_feedstock, saf_reports, saf_trains
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_TRAIN_REQ, _TRAIN_FILTER = _cf.ref_fields("train")
_LOT_REQ, _LOT_FILTER = _cf.ref_fields("lot")
_BATCH_REQ, _BATCH_FILTER = _cf.ref_fields("batch")

_report_lines = _cf.report_lines(
    "{train_count} SAF trains ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, "
    "{batch_count} fuel batches, "
    "{verified_output_kg} verified kg e-kerosene, "
    "{failed_batch_count} failed batches, "
    "{failed_assay_count} failed assays, "
    "{unverified_count} unverified records",
    (
        "trains",
        [
            "train",
            "site",
            "route",
            "status",
            "batches",
            "mean_yield_bp",
            "latest_grade",
            "latest_blend_bp",
            "concern",
        ],
    ),
)

_SPEC_FIELDS = (
    _F("--aromatics-bp", conv=int, **REQ),
    _F("--sulphur-milli-ppm", conv=int, **REQ),
    _F("--freeze-milli-c", conv=int, **REQ),
    _F("--flash-milli-c", conv=int, **REQ),
    _F("--density-milli-kg-m3", conv=int, **REQ),
    _F("--water-bp", conv=int, **REQ),
    _F("--carbon-intensity-milli-g-mj", conv=int, **REQ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "saftrain",
        "SAF synthesis train",
        "saf_train",
        ["code", "site", "route", "catalyst_kind", "status", "batches"],
        add=(
            saf_trains.add_train,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--train-ref", **REQ),
                _F("--route", choices=saf_trains.ROUTES, **REQ),
                _F("--catalyst-kind", choices=saf_trains.CATALYSTS, **REQ),
                _F("--commissioned-on", **REQ),
                _F("--capacity-kg-day", conv=int, **REQ),
                _F("--max-temp-milli-c", conv=int, **REQ),
                _F("--pressure-milli-bar", conv=int, **REQ),
                _F("--min-yield-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        # No argparse choices on the route filters: the
        # lister/report validate with typed bad_choice instead.
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--route"),
            _F("--catalyst-kind", choices=saf_trains.CATALYSTS),
            _F("--status", choices=saf_trains.TRAIN_STATUSES),
            _F("--train-ref"),
        ),
        get_one=saf_trains.get_train,
        list_fn=saf_trains.list_trains,
        status=(saf_trains.set_train_status, saf_trains.TRAIN_STATUSES, (_ON,)),
        extra=(
            _cf.lines_report_command(
                "report",
                "batch yield grade and assay concerns",
                "saf_train_report",
                saf_reports.train_report,
                (_F("--route"), _F("--as-of")),
                _report_lines,
                negative="has_saf_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "saflot",
        "SAF feedstock lot",
        "saf_feedstock_lot",
        ["code", "site", "kind", "status", "purity_bp"],
        add=(
            saf_feedstock.add_lot,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--lot-ref", **REQ),
                _F("--kind", choices=saf_feedstock.LOT_KINDS, **REQ),
                _F("--received-on", **REQ),
                _F("--quantity-kg-milli", conv=int, **REQ),
                _F("--purity-bp", conv=int, **REQ),
                _F("--carbon-intensity-milli-g-mj", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--kind", choices=saf_feedstock.LOT_KINDS),
            _F("--status", choices=saf_feedstock.LOT_STATUSES),
            _F("--lot-ref"),
        ),
        get_one=saf_feedstock.get_lot,
        list_fn=saf_feedstock.list_lots,
        status=(saf_feedstock.set_lot_status, saf_feedstock.LOT_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "safbatch",
        "SAF fuel batch",
        "saf_batch",
        ["code", "train", "grade", "blend_bp", "yield_bp", "result", "status"],
        add=(
            saf_batches.add_batch,
            (
                _F("code"),
                _TRAIN_REQ,
                _LOT_REQ,
                _F("--batch-ref", **REQ),
                _F("--produced-on", **REQ),
                _F("--input-kg-milli", conv=int, **REQ),
                _F("--output-kg-milli", conv=int, **REQ),
                _F("--energy-kwh-milli", conv=int, **REQ),
                *_SPEC_FIELDS,
                _NOTE,
            ),
        ),
        list_filters=(
            _TRAIN_FILTER,
            _LOT_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--grade", choices=saf_batches.GRADES),
            _F("--result", choices=saf_batches.RESULTS),
            _F("--status", choices=saf_batches.BATCH_STATUSES),
        ),
        get_one=saf_batches.get_batch,
        list_fn=saf_batches.list_batches,
        status=(saf_batches.set_batch_status, saf_batches.BATCH_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "safassay",
        "SAF quality assay",
        "saf_assay",
        ["code", "batch", "grade", "blend_bp", "result", "status"],
        add=(
            saf_assays.add_assay,
            (
                _F("code"),
                _BATCH_REQ,
                _F("--sampled-on", **REQ),
                *_SPEC_FIELDS,
                _NOTE,
            ),
        ),
        list_filters=(
            _BATCH_FILTER,
            _TRAIN_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--grade", choices=saf_batches.GRADES),
            _F("--result", choices=saf_batches.RESULTS),
            _F("--status", choices=saf_assays.ASSAY_STATUSES),
        ),
        get_one=saf_assays.get_assay,
        list_fn=saf_assays.list_assays,
        status=(saf_assays.set_assay_status, saf_assays.ASSAY_STATUSES, (_ON,)),
    )
