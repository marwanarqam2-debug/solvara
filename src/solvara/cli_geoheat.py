"""CLI for geothermal direct-use heat operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import geoheat_contracts as contracts
from solvara import geoheat_exchangers as exchangers
from solvara import geoheat_loads as loads
from solvara import geoheat_ops as ops
from solvara import geoheat_reports as reports
from solvara import geoheat_wells as wells
from solvara.cli_common import SubParsers
from solvara.cli_fields import FieldSpec

_F = _cf.field
REQ = _cf.REQ
energy, milli, percent = _cf.energy, _cf.milli, _cf.percent
power, price, tenths = _cf.power, _cf.price, _cf.tenths
lines_report_command = _cf.lines_report_command

_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_SITE_REQ, _SITE_FILTER = _cf.SITE_FIELD, _cf.SITE_FILTER_FIELD
_WELL_REQ, _WELL_FILTER = _cf.ref_fields("well")
_EXCHANGER_REQ, _EXCHANGER_FILTER = _cf.ref_fields("exchanger")
_LOAD_REQ, _LOAD_FILTER = _cf.ref_fields("load")
_CONTRACT_REQ, _CONTRACT_FILTER = _cf.ref_fields("contract")


def _temp(flag: str, kw: str) -> FieldSpec:
    return _F(flag, kw=kw, conv=tenths(kw), **REQ)


def _kw(flag: str, kw: str) -> FieldSpec:
    return _F(flag, kw=kw, conv=power(kw), **REQ)


def _milli(flag: str, kw: str) -> FieldSpec:
    return _F(flag, kw=kw, conv=milli(kw), **REQ)


_well_lines = _cf.report_lines(
    "{well_count} wells as of {as_of}: {active_count} active, "
    "{production_capacity_w} W production capacity, "
    "{serious_scaling_count} serious scaling, {stranded_count} stranded",
    ("wells", ["well", "site", "kind", "status", "thermal_capacity_w", "serious_scaling"]),
)
_cascade_lines = _cf.report_lines(
    "{load_count} loads as of {as_of}: {active_count} active, "
    "{active_link_count} active links, {broken_chain_count} broken chains, "
    "{confirmed_heat_wh} Wh confirmed",
    ("loads", ["load", "exchanger", "kind", "cascade_order", "status", "broken_chain"]),
)
_contract_lines = _cf.report_lines(
    "{contract_count} contracts as of {as_of}: {active_count} active, "
    "{confirmed_heat_wh} Wh confirmed, {confirmed_value_cents} cents, "
    "{draft_deliveries} draft deliveries",
    ("contracts", ["contract", "load", "customer", "status", "min_take_fulfilment_bp"]),
)
_compliance_lines = _cf.report_lines(
    "{well_count} wells as of {as_of}: {serious_scaling_count} serious scaling, "
    "{stale_scaling_count} stale samples, "
    "{verified_reinjected_milli_m3} milli-m3 reinjected verified",
    ("wells", ["well", "site", "kind", "status", "scaling_risk", "stale_scaling"]),
)


def register(sub: SubParsers) -> None:
    planned = wells.WELL_STATUSES
    _cf.register_group(
        sub,
        "ghwell",
        "direct-use well",
        "gh_well",
        ["code", "site", "name", "kind", "wellhead_temp_c", "thermal_capacity_w", "status"],
        add=(
            wells.add_well,
            (
                _F("code"),
                _SITE_REQ,
                _F("--name", **REQ),
                _F("--kind", choices=wells.WELL_KINDS, **REQ),
                _milli("--depth-m", "depth_milli_m"),
                _temp("--wellhead-temp-c", "wellhead_temp_tenths_c"),
                _temp("--design-return-c", "design_return_tenths_c"),
                _milli("--max-flow-kg-s", "max_flow_milli_kg_s"),
                _NOTE,
            ),
        ),
        list_filters=(
            _SITE_FILTER,
            _F("--status", choices=planned),
            _F("--kind", choices=wells.WELL_KINDS),
        ),
        get_one=wells.get_well,
        list_fn=wells.list_wells,
        status=(wells.set_well_status, planned, ()),
        extra=(
            lines_report_command(
                "report",
                "capacity, exchanger cover and scaling position",
                "gh_well_report",
                reports.well_report,
                (_SITE_FILTER, _F("--as-of")),
                _well_lines,
                negative="has_well_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "ghexchanger",
        "heat exchanger",
        "gh_exchanger",
        ["code", "well", "name", "kind", "rated_thermal_kw", "active_loads", "status"],
        add=(
            exchangers.add_exchanger,
            (
                _F("code"),
                _WELL_REQ,
                _F("--name", **REQ),
                _F("--kind", choices=exchangers.EXCHANGER_KINDS, **REQ),
                _kw("--rated-thermal-kw", "rated_thermal_w"),
                _temp("--primary-in-c", "primary_in_tenths_c"),
                _temp("--primary-out-c", "primary_out_tenths_c"),
                _temp("--secondary-in-c", "secondary_in_tenths_c"),
                _temp("--secondary-out-c", "secondary_out_tenths_c"),
                _temp("--approach-c", "approach_tenths_c"),
                _F(
                    "--efficiency-percent",
                    kw="efficiency_bp",
                    conv=percent("efficiency"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _WELL_FILTER,
            _SITE_FILTER,
            _F("--status", choices=planned),
            _F("--kind", choices=exchangers.EXCHANGER_KINDS),
        ),
        get_one=exchangers.get_exchanger,
        list_fn=exchangers.list_exchangers,
        status=(exchangers.set_exchanger_status, planned, ()),
    )
    _cf.register_group(
        sub,
        "ghload",
        "heat load",
        "gh_load",
        ["code", "exchanger", "name", "kind", "cascade_order", "peak_thermal_kw", "status"],
        add=(
            loads.add_load,
            (
                _F("code"),
                _EXCHANGER_REQ,
                _F("--name", **REQ),
                _F("--kind", choices=loads.LOAD_KINDS, **REQ),
                _F("--cascade-order", type=int, **REQ),
                _temp("--design-supply-c", "design_supply_tenths_c"),
                _temp("--design-return-c", "design_return_tenths_c"),
                _temp("--min-supply-c", "min_supply_tenths_c"),
                _kw("--peak-thermal-kw", "peak_thermal_w"),
                _NOTE,
            ),
        ),
        list_filters=(
            _EXCHANGER_FILTER,
            _WELL_FILTER,
            _SITE_FILTER,
            _F("--status", choices=loads.LOAD_STATUSES),
            _F("--kind", choices=loads.LOAD_KINDS),
        ),
        get_one=loads.get_load,
        list_fn=loads.list_loads,
        status=(loads.set_load_status, loads.LOAD_STATUSES, ()),
        extra=(
            lines_report_command(
                "report",
                "cascade chain, peaks and confirmed heat by load kind",
                "gh_cascade_report",
                reports.cascade_report,
                (_EXCHANGER_FILTER, _F("--as-of")),
                _cascade_lines,
                negative="has_cascade_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "ghcascade",
        "cascade link",
        "gh_cascade_link",
        ["code", "upstream", "downstream", "exchanger", "transfer_temp_c", "status"],
        add=(
            loads.add_link,
            (
                _F("code"),
                _F("--upstream", kw="upstream_code", **REQ),
                _F("--downstream", kw="downstream_code", **REQ),
                _temp("--transfer-temp-c", "transfer_temp_tenths_c"),
                _milli("--max-flow-kg-s", "max_flow_milli_kg_s"),
                _NOTE,
            ),
        ),
        list_filters=(
            _F("--upstream", kw="upstream_code"),
            _F("--downstream", kw="downstream_code"),
            _EXCHANGER_FILTER,
            _F("--status", choices=planned),
        ),
        get_one=loads.get_link,
        list_fn=loads.list_links,
        status=(loads.set_link_status, planned, ()),
    )
    _cf.register_group(
        sub,
        "ghcontract",
        "heat contract",
        "gh_contract",
        ["code", "load", "customer", "contracted_thermal_kw", "min_take_percent", "status"],
        add=(
            contracts.add_contract,
            (
                _F("code"),
                _LOAD_REQ,
                _F("--customer", **REQ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _kw("--contracted-thermal-kw", "contracted_thermal_w"),
                _F(
                    "--price-usd-per-kwh",
                    kw="price_micro_cents_per_kwh",
                    conv=price("price"),
                    **REQ,
                ),
                _F("--min-take-percent", kw="min_take_bp", conv=percent("min_take"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _LOAD_FILTER,
            _EXCHANGER_FILTER,
            _F("--status", choices=contracts.CONTRACT_STATUSES),
            _F("--customer"),
        ),
        get_one=contracts.get_contract,
        list_fn=contracts.list_contracts,
        status=(contracts.set_contract_status, contracts.CONTRACT_STATUSES, ()),
        extra=(
            lines_report_command(
                "report",
                "confirmed heat, value and minimum-take position",
                "gh_contract_report",
                reports.contract_report,
                (_LOAD_FILTER, _F("--as-of")),
                _contract_lines,
                negative="has_contract_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "ghdelivery",
        "heat delivery",
        "gh_delivery",
        ["code", "contract", "period_on", "heat_kwh", "supply_c", "meets_min_supply", "status"],
        add=(
            contracts.add_delivery,
            (
                _F("code"),
                _CONTRACT_REQ,
                _F("--period-on", **REQ),
                _F("--heat-kwh", kw="heat_wh", conv=energy("heat"), **REQ),
                _temp("--supply-c", "supply_tenths_c"),
                _temp("--return-c", "return_tenths_c"),
                _milli("--flow-kg-s", "flow_milli_kg_s"),
                _NOTE,
            ),
        ),
        list_filters=(
            _CONTRACT_FILTER,
            _LOAD_FILTER,
            _F("--status", choices=contracts.DELIVERY_STATUSES),
        ),
        get_one=contracts.get_delivery,
        list_fn=contracts.list_deliveries,
        status=(contracts.set_delivery_status, contracts.DELIVERY_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "ghreinject",
        "reinjection record",
        "gh_reinjection",
        ["code", "well", "source_well", "recorded_on", "volume_m3", "temp_c", "status"],
        add=(
            ops.add_reinjection,
            (
                _F("code"),
                _WELL_REQ,
                _F("--source-well", kw="source_well_code", **REQ),
                _F("--recorded-on", **REQ),
                _milli("--volume-m3", "volume_milli_m3"),
                _temp("--temp-c", "temp_tenths_c"),
                _milli("--pressure-bar", "pressure_milli_bar"),
                _NOTE,
            ),
        ),
        list_filters=(
            _WELL_FILTER,
            _F("--source-well", kw="source_code"),
            _SITE_FILTER,
            _F("--status", choices=ops.REINJECTION_STATUSES),
        ),
        get_one=ops.get_reinjection,
        list_fn=ops.list_reinjections,
        status=(ops.set_reinjection_status, ops.REINJECTION_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "ghscaling",
        "scaling sample",
        "gh_scaling_sample",
        ["code", "well", "sampled_on", "scaling_index", "scaling_risk", "status"],
        add=(
            ops.add_scaling,
            (
                _F("code"),
                _WELL_REQ,
                _EXCHANGER_FILTER,
                _F("--sampled-on", **REQ),
                _milli("--silica-mg-l", "silica_milli_mg_l"),
                _milli("--calcium-mg-l", "calcium_milli_mg_l"),
                _milli("--alkalinity-mg-l", "alkalinity_milli_mg_l"),
                _F("--ph", kw="ph_tenths", conv=tenths("ph"), **REQ),
                _milli("--scaling-index", "scaling_index_milli"),
                _milli("--inhibitor-dose-mg-l", "inhibitor_dose_milli_mg_l"),
                _NOTE,
            ),
        ),
        list_filters=(
            _WELL_FILTER,
            _EXCHANGER_FILTER,
            _SITE_FILTER,
            _F("--status", choices=ops.SCALING_STATUSES),
        ),
        get_one=ops.get_scaling,
        list_fn=ops.list_scaling,
        status=(ops.set_scaling_status, ops.SCALING_STATUSES, (_ON,)),
        extra=(
            lines_report_command(
                "report",
                "scaling surveillance and verified reinjection position",
                "gh_compliance_report",
                reports.compliance_report,
                (_SITE_FILTER, _F("--as-of")),
                _compliance_lines,
                negative="has_compliance_concern",
            ),
        ),
    )
