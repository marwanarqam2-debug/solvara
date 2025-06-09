"""CLI for agrivoltaic water-energy nexus operations."""

from __future__ import annotations

from solvara import avnx_allocations, avnx_balances, avnx_reports, avnx_runs, avnx_systems
from solvara import cli_fields as _cf
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_SYSTEM_REQ, _SYSTEM_FILTER = _cf.ref_fields("system")

_report_lines = _cf.report_lines(
    "{system_count} nexus systems ({active_count} active) as of "
    "{as_of}: {concern_count} with concerns, window water "
    "{window_water_litres}L energy {window_energy_wh}Wh",
    (
        "systems",
        [
            "system",
            "site",
            "status",
            "water_source",
            "storage_litres",
            "window_water_litres",
            "window_solar_share_bp",
            "allocation",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "avnxsystem",
        "nexus system",
        "avnx_system",
        ["code", "site", "water_source", "status", "daily_budget_litres"],
        add=(
            avnx_systems.add_system,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F("--water-source", choices=avnx_systems.WATER_SOURCES, **REQ),
                _F(
                    "--irrigation-method",
                    choices=avnx_systems.IRRIGATION_METHODS,
                    **REQ,
                ),
                _F(
                    "--irrigated-area-ha",
                    kw="irrigated_area_milli_ha",
                    conv=_cf.milli("irrigated_area"),
                    **REQ,
                ),
                _F("--pump-power-kw", kw="pump_power_w", conv=_cf.power("pump_power"), **REQ),
                _F("--storage-capacity-litres", type=int, **REQ),
                _F("--daily-budget-litres", type=int, **REQ),
                _F(
                    "--target-solar-share-percent",
                    kw="target_solar_share_bp",
                    conv=_cf.percent("target_solar_share"),
                    **REQ,
                ),
                _F("--max-energy-wh-per-m3", type=int, **REQ),
                _F("--commissioned-on"),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=avnx_systems.SYSTEM_STATUSES),
            _F("--water-source", choices=avnx_systems.WATER_SOURCES),
        ),
        get_one=avnx_systems.get_system,
        list_fn=avnx_systems.list_systems,
        status=(avnx_systems.set_system_status, avnx_systems.SYSTEM_STATUSES, ()),
        extra=(
            _cf.lines_report_command(
                "report",
                "water, energy and solar-share concerns",
                "avnx_nexus_report",
                avnx_reports.nexus_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_avnx_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "avnxrun",
        "pumping run",
        "avnx_run",
        ["code", "system", "run_on", "status", "water_litres", "solar_share_bp"],
        add=(
            avnx_runs.add_run,
            (
                _F("code"),
                _SYSTEM_REQ,
                _F("--run-on", **REQ),
                _F("--energy-source", choices=avnx_runs.ENERGY_SOURCES, **REQ),
                _F("--duration-minutes", type=int, **REQ),
                _F("--water-litres", type=int, **REQ),
                _F("--energy-kwh", kw="energy_wh", conv=_cf.energy("energy"), **REQ),
                _F("--solar-kwh", kw="solar_wh", conv=_cf.energy("solar_energy"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SYSTEM_FILTER,
            _F("--status", choices=avnx_runs.RUN_STATUSES),
            _F("--energy-source", choices=avnx_runs.ENERGY_SOURCES),
        ),
        get_one=avnx_runs.get_run,
        list_fn=avnx_runs.list_runs,
        list_key="avnx_runs",
        status=(avnx_runs.set_run_status, avnx_runs.RUN_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "avnxbalance",
        "nexus balance",
        "avnx_balance",
        ["code", "system", "recorded_on", "status", "irrigation_litres"],
        add=(
            avnx_balances.add_balance,
            (
                _F("code"),
                _SYSTEM_REQ,
                _F("--recorded-on", **REQ),
                _F("--storage-litres", type=int, **REQ),
                _F("--inflow-litres", type=int, **REQ),
                _F("--irrigation-litres", type=int, **REQ),
                _F("--rainfall-litres", type=int, **REQ),
                _F("--evaporation-litres", type=int, **REQ),
                _F("--energy-kwh", kw="energy_wh", conv=_cf.energy("energy"), **REQ),
                _F("--solar-kwh", kw="solar_wh", conv=_cf.energy("solar_energy"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SYSTEM_FILTER,
            _F("--status", choices=avnx_balances.BALANCE_STATUSES),
        ),
        get_one=avnx_balances.get_balance,
        list_fn=avnx_balances.list_balances,
        status=(avnx_balances.set_balance_status, avnx_balances.BALANCE_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "avnxalloc",
        "seasonal allocation",
        "avnx_allocation",
        ["code", "system", "kind", "status", "starts_on", "ends_on"],
        add=(
            avnx_allocations.add_allocation,
            (
                _F("code"),
                _SYSTEM_REQ,
                _F("--kind", choices=avnx_allocations.ALLOCATION_KINDS, **REQ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _F("--water-budget-litres", type=int, **REQ),
                _F(
                    "--energy-budget-kwh",
                    kw="energy_budget_wh",
                    conv=_cf.energy("energy_budget"),
                    **REQ,
                ),
                _F(
                    "--min-solar-share-percent",
                    kw="min_solar_share_bp",
                    conv=_cf.percent("min_solar_share"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SYSTEM_FILTER,
            _F("--status", choices=avnx_allocations.ALLOCATION_STATUSES),
            _F("--kind", choices=avnx_allocations.ALLOCATION_KINDS),
        ),
        get_one=avnx_allocations.get_allocation,
        list_fn=avnx_allocations.list_allocations,
        status=(
            avnx_allocations.set_allocation_status,
            avnx_allocations.ALLOCATION_STATUSES,
            (_ON,),
        ),
    )
