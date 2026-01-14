"""CLI for PV module end-of-life recycling operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import pvre_batches, pvre_certs, pvre_lines, pvre_plants, pvre_reports, pvre_runs
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_PLANT_REQ, _PLANT_FILTER = _cf.ref_fields("plant")
_BATCH_REQ, _BATCH_FILTER = _cf.ref_fields("batch")
_LINE_REQ, _LINE_FILTER = _cf.ref_fields("line")

_report_lines = _cf.report_lines(
    "{plant_count} PV recycling plants ({operating_count} operating) "
    "as of {as_of}: {concern_count} with concerns, intake {intake_g} g, "
    "recovered {recovered_g} g, certified {certified_g} g",
    (
        "plants",
        [
            "plant",
            "site",
            "status",
            "operating_lines",
            "recovery_bp",
            "hazardous_bp",
            "unverified_runs",
            "quarantined_batches",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "pvreplant",
        "PV recycling plant",
        "pvre_plant",
        ["code", "site", "status", "operating_lines", "recovery_bp"],
        add=(
            pvre_plants.add_plant,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F(
                    "--design-intake-tonnes-day",
                    kw="design_intake_g_day",
                    conv=_cf.tonnes("design_intake"),
                    **REQ,
                ),
                _F(
                    "--storage-capacity-tonnes",
                    kw="storage_capacity_g",
                    conv=_cf.tonnes("storage_capacity"),
                    **REQ,
                ),
                _F(
                    "--recovery-target-percent",
                    kw="recovery_target_bp",
                    conv=_cf.percent("recovery_target"),
                    **REQ,
                ),
                _F(
                    "--hazardous-cap-percent",
                    kw="hazardous_cap_bp",
                    conv=_cf.percent("hazardous_cap"),
                    **REQ,
                ),
                _F("--starts-on", **REQ),
                _F("--permit-ref", conv=_cf.or_empty),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=pvre_plants.PLANT_STATUSES),
        ),
        get_one=pvre_plants.get_plant,
        list_fn=pvre_plants.list_plants,
        status=(pvre_plants.set_plant_status, pvre_plants.PLANT_STATUSES, (_ON,)),
        extra=(
            _cf.lines_report_command(
                "report",
                "intake, yield and certificate concerns",
                "pvre_plant_report",
                pvre_reports.plant_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_pvre_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "pvreline",
        "dismantling line",
        "pvre_line",
        ["code", "plant", "kind", "status", "capacity_tonnes_day"],
        add=(
            pvre_lines.add_line,
            (
                _F("code"),
                _PLANT_REQ,
                _F("--kind", choices=pvre_lines.LINE_KINDS, **REQ),
                _F(
                    "--capacity-tonnes-day",
                    kw="capacity_g_day",
                    conv=_cf.tonnes("capacity"),
                    **REQ,
                ),
                _F("--max-module-kg", kw="max_module_g", conv=_cf.mass("max_module"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PLANT_FILTER,
            _F("--kind", choices=pvre_lines.LINE_KINDS),
            _F("--status", choices=pvre_lines.LINE_STATUSES),
        ),
        get_one=pvre_lines.get_line,
        list_fn=pvre_lines.list_lines,
        status=(pvre_lines.set_line_status, pvre_lines.LINE_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "pvrebatch",
        "intake batch",
        "pvre_batch",
        ["code", "plant", "module_kind", "received_on", "status", "intake_tonnes"],
        add=(
            pvre_batches.add_batch,
            (
                _F("code"),
                _PLANT_REQ,
                _F("--source-ref", **REQ),
                _F("--module-kind", choices=pvre_batches.MODULE_KINDS, **REQ),
                _F("--received-on", **REQ),
                _F("--module-count", conv=int, **REQ),
                _F("--intake-tonnes", kw="intake_g", conv=_cf.tonnes("intake"), **REQ),
                _F(
                    "--hazardous-declared-tonnes",
                    kw="hazardous_declared_g",
                    conv=_cf.tonnes("hazardous_declared"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PLANT_FILTER,
            _F("--module-kind", choices=pvre_batches.MODULE_KINDS),
            _F("--status", choices=pvre_batches.BATCH_STATUSES),
        ),
        get_one=pvre_batches.get_batch,
        list_fn=pvre_batches.list_batches,
        status=(pvre_batches.set_batch_status, pvre_batches.BATCH_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "pvrerun",
        "recovery run",
        "pvre_run",
        ["code", "batch", "line", "run_on", "status", "recovery_bp"],
        add=(
            pvre_runs.add_run,
            (
                _F("code"),
                _BATCH_REQ,
                _LINE_REQ,
                _F("--run-on", **REQ),
                _F("--input-tonnes", kw="input_g", conv=_cf.tonnes("input"), **REQ),
                _F("--glass-tonnes", kw="glass_g", conv=_cf.tonnes("glass"), **REQ),
                _F("--silicon-tonnes", kw="silicon_g", conv=_cf.tonnes("silicon"), **REQ),
                _F("--silver-kg", kw="silver_g", conv=_cf.mass("silver"), **REQ),
                _F("--copper-tonnes", kw="copper_g", conv=_cf.tonnes("copper"), **REQ),
                _F("--hazardous-tonnes", kw="hazardous_g", conv=_cf.tonnes("hazardous"), **REQ),
                _F("--residue-tonnes", kw="residue_g", conv=_cf.tonnes("residue"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _BATCH_FILTER,
            _LINE_FILTER,
            _F("--status", choices=pvre_runs.RUN_STATUSES),
        ),
        get_one=pvre_runs.get_run,
        list_fn=pvre_runs.list_runs,
        status=(pvre_runs.set_run_status, pvre_runs.RUN_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "pvrecert",
        "offtake certificate",
        "pvre_cert",
        ["code", "plant", "material", "buyer_ref", "status", "mass_kg"],
        add=(
            pvre_certs.add_cert,
            (
                _F("code"),
                _PLANT_REQ,
                _F("--material", choices=pvre_runs.MATERIALS, **REQ),
                _F("--buyer-ref", **REQ),
                _F("--issued-on", **REQ),
                _F("--mass-kg", kw="mass_g", conv=_cf.mass("mass"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PLANT_FILTER,
            _F("--material", choices=pvre_runs.MATERIALS),
            _F("--status", choices=pvre_certs.CERT_STATUSES),
        ),
        get_one=pvre_certs.get_cert,
        list_fn=pvre_certs.list_certs,
        status=(pvre_certs.set_cert_status, pvre_certs.CERT_STATUSES, (_ON,)),
    )
