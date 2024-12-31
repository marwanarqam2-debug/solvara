"""CLI for grid-forming inverter and synthetic-inertia operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import gridforming
from solvara import gridforming_delivery as delivery
from solvara import gridforming_reports as reports
from solvara import gridforming_services as services
from solvara.cli_common import SubParsers
from solvara.cli_fields import FieldSpec

_F = _cf.field
REQ = _cf.REQ
_NOTE, _ON = _cf.NOTE_FIELD, _cf.ON_FIELD
_UNIT_REQ, _UNIT_FILTER = _cf.ref_fields("unit")
_CONTRACT_REQ, _CONTRACT_FILTER = _cf.ref_fields("contract")

_fleet_lines = _cf.report_lines(
    "{unit_count} units as of {as_of}: {active_count} active, "
    "{committed_w} W committed of {active_headroom_w} W headroom, "
    "{kinetic_energy_ws} Ws kinetic equivalent, {unproven_count} unproven, "
    "{unsold_count} unsold",
    ("units", ["unit", "site", "control_mode", "status", "committed_w", "tuning_proven"]),
)
_contract_lines = _cf.report_lines(
    "{contract_count} contracts as of {as_of}: {active_count} active, "
    "{active_committed_w} W committed, {verified_events} verified events "
    "({noncompliant_events} non-compliant), {draft_settlement_count} draft settlements",
    ("contracts", ["contract", "unit", "service", "status", "committed_w", "silent"]),
)


def _power(flag: str, kw: str) -> FieldSpec:
    return _F(flag, kw=kw, conv=_cf.power(kw), **REQ)


def _milli(flag: str, kw: str) -> FieldSpec:
    return _F(flag, kw=kw, conv=_cf.milli(kw), **REQ)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "gfunit",
        "grid-forming unit",
        "gf_unit",
        ["code", "site", "control_mode", "rated_kw", "headroom_w", "inertia_s", "status"],
        add=(
            gridforming.add_unit,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F("--control-mode", choices=gridforming.CONTROL_MODES, **REQ),
                _power("--rated-kw", "rated_w"),
                _power("--operating-kw", "operating_w"),
                _milli("--inertia-s", "inertia_milli_s"),
                _F("--droop-percent", kw="droop_bp", conv=_cf.percent("droop"), **REQ),
                _milli("--nominal-freq-hz", "nominal_freq_milli_hz"),
                _milli("--fault-current-pu", "fault_current_milli_pu"),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=gridforming.UNIT_STATUSES),
            _F("--control-mode", choices=gridforming.CONTROL_MODES),
        ),
        get_one=gridforming.get_unit,
        list_fn=gridforming.list_units,
        status=(gridforming.set_unit_status, gridforming.UNIT_STATUSES, ()),
        extra=(
            _cf.lines_report_command(
                "report",
                "fleet synthetic-inertia position",
                "gf_fleet_report",
                reports.fleet_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _fleet_lines,
                negative="has_fleet_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "gftest",
        "tuning test",
        "gf_test",
        ["code", "unit", "kind", "tested_on", "measured_inertia_s", "within_tolerance", "status"],
        add=(
            gridforming.add_test,
            (
                _F("code"),
                _UNIT_REQ,
                _F("--kind", choices=gridforming.TEST_KINDS, **REQ),
                _F("--tested-on", **REQ),
                _milli("--measured-inertia-s", "measured_inertia_milli_s"),
                _F(
                    "--measured-droop-percent",
                    kw="measured_droop_bp",
                    conv=_cf.percent("measured_droop"),
                    **REQ,
                ),
                _F("--response-ms", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _UNIT_FILTER,
            _F("--status", choices=gridforming.TEST_STATUSES),
            _F("--kind", choices=gridforming.TEST_KINDS),
        ),
        get_one=gridforming.get_test,
        list_fn=gridforming.list_tests,
        status=(gridforming.set_test_status, gridforming.TEST_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "gfcontract",
        "grid-forming contract",
        "gf_contract",
        ["code", "unit", "buyer", "service", "committed_kw", "ends_on", "status"],
        add=(
            services.add_contract,
            (
                _F("code"),
                _UNIT_REQ,
                _F("--buyer", **REQ),
                _F("--service", choices=services.SERVICES, **REQ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _power("--committed-kw", "committed_w"),
                _milli("--min-inertia-s", "min_inertia_milli_s"),
                _F(
                    "--rate-usd-per-kw-month",
                    kw="rate_cents_per_kw_month",
                    conv=_cf.money("rate"),
                    **REQ,
                ),
                _F("--response-deadline-ms", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _UNIT_FILTER,
            _F("--status", choices=services.CONTRACT_STATUSES),
            _F("--service", choices=services.SERVICES),
        ),
        get_one=services.get_contract,
        list_fn=services.list_contracts,
        status=(services.set_contract_status, services.CONTRACT_STATUSES, ()),
        extra=(
            _cf.lines_report_command(
                "report",
                "contract delivery and settlement position",
                "gf_contract_report",
                reports.contract_report,
                (_UNIT_FILTER, _F("--as-of")),
                _contract_lines,
                negative="has_contract_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "gfevent",
        "response event",
        "gf_event",
        ["code", "unit", "contract", "kind", "occurred_on", "response_kw", "compliant", "status"],
        add=(
            delivery.add_event,
            (
                _F("code"),
                _UNIT_REQ,
                _CONTRACT_FILTER,
                _F("--kind", choices=delivery.EVENT_KINDS, **REQ),
                _F("--occurred-on", **REQ),
                _milli("--rocof-hz-per-s", "rocof_milli_hz_per_s"),
                _milli("--freq-deviation-hz", "freq_deviation_milli_hz"),
                _power("--response-kw", "response_w"),
                _F("--response-ms", type=int, **REQ),
                _F("--duration-s", type=int, **REQ),
                _F("--energy-kwh", kw="energy_wh", conv=_cf.energy("energy"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _UNIT_FILTER,
            _CONTRACT_FILTER,
            _F("--status", choices=delivery.EVENT_STATUSES),
            _F("--kind", choices=delivery.EVENT_KINDS),
        ),
        get_one=delivery.get_event,
        list_fn=delivery.list_events,
        status=(delivery.set_event_status, delivery.EVENT_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "gfsettle",
        "grid-forming settlement",
        "gf_settlement",
        ["code", "contract", "unit", "period_start", "period_end", "amount_usd", "status"],
        add=(
            delivery.add_settlement,
            (
                _F("code"),
                _CONTRACT_REQ,
                _F("--period-start", **REQ),
                _F("--period-end", **REQ),
                _F("--available-minutes", type=int, **REQ),
                _F("--delivered-kwh", kw="delivered_wh", conv=_cf.energy("delivered"), **REQ),
                _F("--due-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CONTRACT_FILTER,
            _F("--status", choices=delivery.SETTLEMENT_STATUSES),
        ),
        get_one=delivery.get_settlement,
        list_fn=delivery.list_settlements,
        status=(delivery.set_settlement_status, delivery.SETTLEMENT_STATUSES, (_ON,)),
    )
