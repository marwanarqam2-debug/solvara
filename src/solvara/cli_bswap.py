"""CLI for EV battery-swap station network operations."""

from __future__ import annotations

from solvara import bswap_checks, bswap_lots, bswap_reports, bswap_stations, bswap_swaps
from solvara import cli_fields as _cf
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_STATION_REQ, _STATION_FILTER = _cf.ref_fields("station")
_LOT_REQ, _LOT_FILTER = _cf.ref_fields("lot")

_report_lines = _cf.report_lines(
    "{station_count} swap stations ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, "
    "{swap_count} swap transactions, "
    "{verified_energy_kwh_milli} verified milli-kWh handed over, "
    "{failed_swap_count} failed swaps, "
    "{failed_check_count} failed safety checks, "
    "{unverified_count} unverified records",
    (
        "stations",
        [
            "station",
            "site",
            "vehicle_kind",
            "swap_mode",
            "status",
            "swaps",
            "latest_turnaround_grade",
            "latest_health",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "bswapstation",
        "swap station",
        "bswap_station",
        ["code", "site", "vehicle_kind", "swap_mode", "status", "swaps"],
        add=(
            bswap_stations.add_station,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--network-ref", **REQ),
                _F("--station-ref", **REQ),
                _F("--vehicle-kind", choices=bswap_stations.VEHICLE_KINDS, **REQ),
                _F("--swap-mode", choices=bswap_stations.SWAP_MODES, **REQ),
                _F("--commissioned-on", **REQ),
                _F("--bay-count", conv=int, **REQ),
                _F("--pack-slots", conv=int, **REQ),
                _F("--max-turnaround-seconds", conv=int, **REQ),
                _F("--min-ready-soc-bp", conv=int, **REQ),
                _F("--min-pack-health-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--vehicle-kind", choices=bswap_stations.VEHICLE_KINDS),
            _F("--swap-mode", choices=bswap_stations.SWAP_MODES),
            _F("--status", choices=bswap_stations.STATION_STATUSES),
            _F("--network-ref"),
        ),
        get_one=bswap_stations.get_station,
        list_fn=bswap_stations.list_stations,
        status=(
            bswap_stations.set_station_status,
            bswap_stations.STATION_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "lot swap turnaround and safety concerns",
                "bswap_station_report",
                bswap_reports.station_report,
                (
                    _F("--vehicle-kind", choices=bswap_stations.VEHICLE_KINDS),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_bswap_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "bswaplot",
        "pack inventory lot",
        "bswap_pack_lot",
        ["code", "station", "chemistry", "grade", "result", "status"],
        add=(
            bswap_lots.add_lot,
            (
                _F("code"),
                _STATION_REQ,
                _F("--lot-ref", **REQ),
                _F("--chemistry", choices=bswap_lots.CHEMISTRIES, **REQ),
                _F("--received-on", **REQ),
                _F("--pack-count", conv=int, **REQ),
                _F("--nominal-kwh-milli", conv=int, **REQ),
                _F("--soh-bp", conv=int, **REQ),
                _F("--resistance-mohm-milli", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _STATION_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--chemistry", choices=bswap_lots.CHEMISTRIES),
            _F("--grade", choices=bswap_lots.GRADES),
            _F("--result", choices=bswap_lots.RESULTS),
            _F("--status", choices=bswap_lots.LOT_STATUSES),
        ),
        get_one=bswap_lots.get_lot,
        list_fn=bswap_lots.list_lots,
        status=(
            bswap_lots.set_lot_status,
            bswap_lots.LOT_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "bswapswap",
        "swap transaction",
        "bswap_swap",
        ["code", "station", "swap_ref", "turnaround_grade", "result", "status"],
        add=(
            bswap_swaps.add_swap,
            (
                _F("code"),
                _STATION_REQ,
                _LOT_REQ,
                _F("--swap-ref", **REQ),
                _F("--swapped-on", **REQ),
                _F("--duration-seconds", conv=int, **REQ),
                _F("--incoming-soc-bp", conv=int, **REQ),
                _F("--outgoing-soc-bp", conv=int, **REQ),
                _F("--pack-soh-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _STATION_FILTER,
            _LOT_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--turnaround-grade", choices=bswap_swaps.TURNAROUND_GRADES),
            _F("--result", choices=bswap_swaps.RESULTS),
            _F("--status", choices=bswap_swaps.SWAP_STATUSES),
        ),
        get_one=bswap_swaps.get_swap,
        list_fn=bswap_swaps.list_swaps,
        list_key="bswap_swaps",
        status=(
            bswap_swaps.set_swap_status,
            bswap_swaps.SWAP_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "bswapcheck",
        "safety check",
        "bswap_check",
        ["code", "station", "health", "result", "status"],
        add=(
            bswap_checks.add_check,
            (
                _F("code"),
                _STATION_REQ,
                _F("--checked-on", **REQ),
                _F("--connector-wear-bp", conv=int, **REQ),
                _F("--thermal-coverage-bp", conv=int, **REQ),
                _F("--coolant-leak-bp", conv=int, **REQ),
                _F("--insulation-mohm", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _STATION_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--health", choices=bswap_checks.HEALTHS),
            _F("--result", choices=bswap_checks.RESULTS),
            _F("--status", choices=bswap_checks.CHECK_STATUSES),
        ),
        get_one=bswap_checks.get_check,
        list_fn=bswap_checks.list_checks,
        status=(
            bswap_checks.set_check_status,
            bswap_checks.CHECK_STATUSES,
            (_ON,),
        ),
    )
