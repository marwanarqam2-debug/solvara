"""CLI for battery second-life and repurposing operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import secondlife_commercial as commercial
from solvara import secondlife_ops as ops
from solvara import secondlife_packs as packs
from solvara import secondlife_reports as reports
from solvara.cli_common import Columns, CommandSpec, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, mass, milli, money, opt = _cf.energy, _cf.mass, _cf.milli, _cf.money, _cf.opt
or_empty, percent = _cf.or_empty, _cf.percent
lines_report_command = _cf.lines_report_command

_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_SITE_REQ, _SITE_FILTER = _cf.ref_fields("site")
_PACK_REQ, _PACK_FILTER = _cf.ref_fields("pack")
_MODULE_REQ, _MODULE_FILTER = _cf.ref_fields("module")
_LINE_REQ, _LINE_FILTER = _cf.ref_fields("line")
_BATCH_REQ, _BATCH_FILTER = _cf.ref_fields("batch")
_DEPLOYMENT_REQ, _DEPLOYMENT_FILTER = _cf.ref_fields("deployment")
_WARRANTY_REQ, _WARRANTY_FILTER = _cf.ref_fields("warranty")


def _group(
    sub: SubParsers,
    name: str,
    help_text: str,
    key: str,
    columns: Columns,
    *,
    add: tuple[object, tuple[_cf.FieldSpec, ...]],
    list_filters: tuple[_cf.FieldSpec, ...],
    get_one: object,
    list_fn: object,
    status: tuple[object, tuple[str, ...], tuple[_cf.FieldSpec, ...]],
    plural: str | None = None,
    extra: tuple[CommandSpec, ...] = (),
) -> None:
    """One register group: add/list/show/status (+ extra leaves)."""
    unit = (key, columns)
    add_fn, add_fields = add
    status_fn, choices, status_extra = status
    command_group(
        sub,
        name,
        help_text,
        (
            _E("add", f"register a {help_text}", *unit, add_fn, add_fields),
            _L("list", f"list {name} records", plural or f"{key}s", columns, list_fn, list_filters),
            _R("show", f"show one {help_text}", *unit, get_one, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "/".join(choices),
                key,
                status_fn,  # type: ignore[arg-type]
                choices,
                status_extra,
            ),
            *extra,
        ),
    )


_intake_lines = _cf.report_lines(
    "{pack_count} retired packs as of {as_of}: {graded_count} graded, "
    "{rejected_count} rejected, usable {usable_capacity_wh} Wh, "
    "{open_critical_incidents} open critical incidents",
    ("packs", ["pack", "site", "chemistry", "status", "grade", "soh_bp"]),
)
_production_lines = _cf.report_lines(
    "{line_count} repurposing lines, {batch_count} batches as of {as_of}: "
    "{certified_count} certified, usable {usable_capacity_wh} Wh",
    ("lines", ["line", "site", "process", "status", "open_batch_count"]),
    ("batches", ["batch", "line", "application", "status", "target_met"]),
)
_commercial_lines = _cf.report_lines(
    "{deployment_count} deployments as of {as_of}: "
    "{active_deployment_count} active, contract value "
    "{contract_value_cents} cents, {open_claim_count} open claims, "
    "{open_critical_incidents} open critical incidents",
    ("deployments", ["deployment", "batch", "customer", "status"]),
    ("contracts", ["contract", "deployment", "kind", "status", "expired_live"]),
    ("warranties", ["warranty", "deployment", "status", "open_claim_count"]),
)


def register(sub: SubParsers) -> None:
    _group(
        sub,
        "slpack",
        "retired pack",
        "sl_pack",
        ["code", "site", "chemistry", "grade", "soh_bp", "status"],
        add=(
            packs.add_pack,
            (
                _F("code"),
                _SITE_REQ,
                _F("--source", choices=packs.SOURCES, **REQ),
                _F("--chemistry", choices=packs.CHEMISTRIES, **REQ),
                _F("--manufacturer", **REQ),
                _F(
                    "--original-capacity-kwh",
                    kw="original_capacity_wh",
                    conv=energy("original_capacity"),
                    **REQ,
                ),
                _F("--module-count", type=int, **REQ),
                _F("--received-on", **REQ),
                _F(
                    "--acquisition-cost-usd",
                    kw="acquisition_cost_cents",
                    conv=money("acquisition_cost"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SITE_FILTER,
            _F("--status", choices=packs.PACK_STATUSES),
            _F("--chemistry", choices=packs.CHEMISTRIES),
            _F("--source", choices=packs.SOURCES),
        ),
        get_one=packs.get_pack,
        list_fn=packs.list_packs,
        status=(packs.set_pack_status, packs.PACK_STATUSES, ()),
        extra=(
            lines_report_command(
                "report",
                "intake, grading and usable-module position",
                "sl_intake_report",
                reports.intake_report,
                (_SITE_FILTER, _F("--as-of")),
                _intake_lines,
                negative="has_intake_concern",
            ),
        ),
    )
    _group(
        sub,
        "slgrade",
        "grade assessment",
        "sl_grade",
        ["code", "pack", "assessed_on", "soh_percent", "grade", "status"],
        add=(
            packs.add_grade,
            (
                _F("code"),
                _PACK_REQ,
                _F("--assessed-on", **REQ),
                _F(
                    "--measured-capacity-kwh",
                    kw="measured_capacity_wh",
                    conv=energy("measured_capacity"),
                    **REQ,
                ),
                _F("--resistance-milliohm", type=int, **REQ),
                _F("--cycle-count", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PACK_FILTER,
            _F("--status", choices=packs.GRADE_STATUSES),
            _F("--grade", choices=packs.GRADES),
        ),
        get_one=packs.get_grade,
        list_fn=packs.list_grades,
        status=(packs.set_grade_status, packs.GRADE_STATUSES, (_ON,)),
    )
    _group(
        sub,
        "slmodule",
        "battery module",
        "sl_module",
        ["code", "pack", "position", "nominal_kwh", "usable_kwh", "soh_bp", "status"],
        add=(
            packs.add_module,
            (
                _F("code"),
                _PACK_REQ,
                _F("--position", type=int, **REQ),
                _F("--nominal-kwh", kw="nominal_wh", conv=energy("nominal"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(_PACK_FILTER, _F("--status", choices=packs.MODULE_STATUSES)),
        get_one=packs.get_module,
        list_fn=packs.list_modules,
        status=(packs.set_module_status, packs.MODULE_STATUSES, ()),
    )
    _group(
        sub,
        "sltest",
        "module test",
        "sl_module_test",
        ["code", "module", "kind", "tested_on", "measured", "limit", "result", "status"],
        add=(
            packs.add_test,
            (
                _F("code"),
                _MODULE_REQ,
                _F("--kind", choices=packs.TEST_KINDS, **REQ),
                _F("--tested-on", **REQ),
                _F("--measured", kw="measured_milli", conv=milli("measured"), **REQ),
                _F("--limit", kw="limit_milli", conv=milli("limit"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _MODULE_FILTER,
            _PACK_FILTER,
            _F("--status", choices=packs.TEST_STATUSES),
            _F("--kind", choices=packs.TEST_KINDS),
        ),
        get_one=packs.get_test,
        list_fn=packs.list_tests,
        status=(packs.set_test_status, packs.TEST_STATUSES, (_ON,)),
    )
    _group(
        sub,
        "slline",
        "repurposing line",
        "sl_line",
        ["code", "site", "name", "process", "min_grade", "status"],
        add=(
            ops.add_line,
            (
                _F("code"),
                _SITE_REQ,
                _F("--name", **REQ),
                _F("--process", choices=ops.PROCESSES, **REQ),
                _F("--daily-capacity-modules", type=int, **REQ),
                _F("--min-grade", choices=ops.MIN_GRADES, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SITE_FILTER,
            _F("--status", choices=ops.LINE_STATUSES),
            _F("--process", choices=ops.PROCESSES),
        ),
        get_one=ops.get_line,
        list_fn=ops.list_lines,
        status=(ops.set_line_status, ops.LINE_STATUSES, ()),
        extra=(
            lines_report_command(
                "report",
                "line and batch production position",
                "sl_production_report",
                reports.production_report,
                (_F("--as-of"),),
                _production_lines,
                negative="has_production_concern",
            ),
        ),
    )
    _group(
        sub,
        "slbatch",
        "second-life batch",
        "sl_batch",
        ["code", "line", "application", "usable_capacity_kwh", "target_met", "status"],
        plural="sl_batches",
        add=(
            ops.add_batch,
            (
                _F("code"),
                _LINE_REQ,
                _F("--name", **REQ),
                _F("--application", choices=ops.APPLICATIONS, **REQ),
                _F(
                    "--target-capacity-kwh",
                    kw="target_capacity_wh",
                    conv=energy("target_capacity"),
                    **REQ,
                ),
                _F("--min-soh-percent", kw="min_soh_bp", conv=percent("min_soh"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _LINE_FILTER,
            _F("--status", choices=ops.BATCH_STATUSES),
            _F("--application", choices=ops.APPLICATIONS),
        ),
        get_one=ops.get_batch,
        list_fn=ops.list_batches,
        status=(ops.set_batch_status, ops.BATCH_STATUSES, (_ON,)),
        extra=(
            _E(
                "module-add",
                "allocate a passed module to the batch",
                "sl_batch",
                ["code", "module_count", "usable_capacity_kwh", "target_met", "status"],
                ops.allocate_module,
                (_F("code"), _MODULE_REQ, _F("--allocated-on")),
            ),
            _E(
                "module-remove",
                "release a module from the batch",
                "sl_batch",
                ["code", "module_count", "usable_capacity_kwh", "target_met", "status"],
                ops.remove_module,
                (_F("code"), _MODULE_REQ),
            ),
        ),
    )
    _group(
        sub,
        "sldeployment",
        "second-life deployment",
        "sl_deployment",
        ["code", "batch", "site", "customer", "contracted_capacity_kwh", "status"],
        add=(
            commercial.add_deployment,
            (
                _F("code"),
                _BATCH_REQ,
                _SITE_REQ,
                _F("--customer", **REQ),
                _F(
                    "--contracted-capacity-kwh",
                    kw="contracted_capacity_wh",
                    conv=energy("contracted_capacity"),
                    **REQ,
                ),
                _F("--installed-on"),
                _NOTE,
            ),
        ),
        list_filters=(
            _BATCH_FILTER,
            _SITE_FILTER,
            _F("--status", choices=commercial.DEPLOYMENT_STATUSES),
        ),
        get_one=commercial.get_deployment,
        list_fn=commercial.list_deployments,
        status=(commercial.set_deployment_status, commercial.DEPLOYMENT_STATUSES, (_ON,)),
        extra=(
            lines_report_command(
                "report",
                "deployment, contract and warranty position",
                "sl_commercial_report",
                reports.commercial_report,
                (_F("--as-of"),),
                _commercial_lines,
                negative="has_commercial_concern",
            ),
        ),
    )
    _group(
        sub,
        "slcontract",
        "second-life contract",
        "sl_contract",
        ["code", "deployment", "kind", "counterparty", "ends_on", "status"],
        add=(
            commercial.add_contract,
            (
                _F("code"),
                _DEPLOYMENT_REQ,
                _F("--kind", choices=commercial.CONTRACT_KINDS, **REQ),
                _F("--counterparty", **REQ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _F("--price-usd", kw="price_cents", conv=money("price"), **REQ),
                _F(
                    "--deposit-usd",
                    kw="deposit_cents",
                    conv=opt(money("deposit"), 0),
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _DEPLOYMENT_FILTER,
            _F("--status", choices=commercial.CONTRACT_STATUSES),
            _F("--kind", choices=commercial.CONTRACT_KINDS),
        ),
        get_one=commercial.get_contract,
        list_fn=commercial.list_contracts,
        status=(commercial.set_contract_status, commercial.CONTRACT_STATUSES, ()),
    )
    _group(
        sub,
        "slwarranty",
        "second-life warranty",
        "sl_warranty",
        ["code", "deployment", "provider", "ends_on", "remaining_claim_cents", "status"],
        plural="sl_warranties",
        add=(
            commercial.add_warranty,
            (
                _F("code"),
                _DEPLOYMENT_REQ,
                _F("--provider", **REQ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _F("--coverage-percent", kw="coverage_bp", conv=percent("coverage"), **REQ),
                _F(
                    "--capacity-floor-percent",
                    kw="capacity_floor_bp",
                    conv=percent("capacity_floor"),
                    **REQ,
                ),
                _F(
                    "--claim-limit-usd",
                    kw="claim_limit_cents",
                    conv=money("claim_limit"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _DEPLOYMENT_FILTER,
            _F("--status", choices=commercial.WARRANTY_STATUSES),
        ),
        get_one=commercial.get_warranty,
        list_fn=commercial.list_warranties,
        status=(commercial.set_warranty_status, commercial.WARRANTY_STATUSES, ()),
    )
    _group(
        sub,
        "slclaim",
        "warranty claim",
        "sl_warranty_claim",
        ["code", "warranty", "kind", "claimed_on", "claimed_usd", "status"],
        add=(
            commercial.add_claim,
            (
                _F("code"),
                _WARRANTY_REQ,
                _F("--kind", choices=commercial.CLAIM_KINDS, **REQ),
                _F("--claimed-on", **REQ),
                _F(
                    "--measured-soh-percent",
                    kw="measured_soh_bp",
                    conv=percent("measured_soh"),
                    **REQ,
                ),
                _F("--claimed-usd", kw="claimed_cents", conv=money("claimed"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _WARRANTY_FILTER,
            _DEPLOYMENT_FILTER,
            _F("--status", choices=commercial.CLAIM_STATUSES),
            _F("--kind", choices=commercial.CLAIM_KINDS),
        ),
        get_one=commercial.get_claim,
        list_fn=commercial.list_claims,
        status=(commercial.set_claim_status, commercial.CLAIM_STATUSES, (_ON,)),
    )
    _group(
        sub,
        "slincident",
        "safety incident",
        "sl_incident",
        ["code", "pack", "deployment", "kind", "severity", "detected_on", "status"],
        add=(
            commercial.add_incident,
            (
                _F("code"),
                _PACK_FILTER,
                _DEPLOYMENT_FILTER,
                _F("--kind", choices=commercial.INCIDENT_KINDS, **REQ),
                _F("--severity", choices=commercial.INCIDENT_SEVERITIES, **REQ),
                _F("--detected-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PACK_FILTER,
            _DEPLOYMENT_FILTER,
            _F("--status", choices=commercial.INCIDENT_STATUSES),
            _F("--severity", choices=commercial.INCIDENT_SEVERITIES),
            _F("--kind", choices=commercial.INCIDENT_KINDS),
        ),
        get_one=commercial.get_incident,
        list_fn=commercial.list_incidents,
        status=(commercial.set_incident_status, commercial.INCIDENT_STATUSES, (_ON,)),
    )
    _group(
        sub,
        "sldisposition",
        "pack disposition",
        "sl_disposition",
        ["code", "pack", "method", "occurred_on", "mass_kg", "net_cents", "status"],
        add=(
            commercial.add_disposition,
            (
                _F("code"),
                _PACK_REQ,
                _F("--method", choices=commercial.DISPOSITION_METHODS, **REQ),
                _F("--occurred-on", **REQ),
                _F("--mass-kg", kw="mass_grams", conv=mass("mass"), **REQ),
                _F(
                    "--recovered-percent",
                    kw="recovered_bp",
                    conv=percent("recovered"),
                    **REQ,
                ),
                _F("--proceeds-usd", kw="proceeds_cents", conv=money("proceeds"), **REQ),
                _F("--cost-usd", kw="cost_cents", conv=money("cost"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PACK_FILTER,
            _F("--status", choices=commercial.DISPOSITION_STATUSES),
            _F("--method", choices=commercial.DISPOSITION_METHODS),
        ),
        get_one=commercial.get_disposition,
        list_fn=commercial.list_dispositions,
        status=(commercial.set_disposition_status, commercial.DISPOSITION_STATUSES, (_ON,)),
    )
