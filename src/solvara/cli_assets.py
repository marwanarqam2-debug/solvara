"""Asset commands."""

from __future__ import annotations

from typing import Any

from solvara import asset_age, assets, degradation, degradation_report
from solvara.cli_asset_age_views import asset_age_lines
from solvara.cli_common import Columns, command_group
from solvara.cli_degradation_views import degradation_lines
from solvara.cli_fields import (
    REQ,
    energy,
    entity_command,
    field,
    lines_report_command,
    list_command,
    opt,
    power,
    read_command,
    status_command,
)

_KEYS: Columns = [
    "code",
    "site",
    "kind",
    "name",
    "status",
    ("rated_kw", "rated kW"),
    ("capacity_kwh", "capacity kWh"),
    ("installed_on", "installed"),
]
_LIST_KEYS: Columns = [
    "code",
    "site",
    "kind",
    "status",
    ("rated_kw", "rated kW"),
    ("capacity_kwh", "capacity kWh"),
]
_E, _L, _R, _F = entity_command, list_command, read_command, field


def register(sub: Any) -> None:
    command_group(
        sub,
        "asset",
        "generation and storage assets",
        (
            _E(
                "add",
                "add an asset",
                "asset",
                _KEYS,
                assets.add_asset,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _F("--kind", choices=assets.ASSET_KINDS, **REQ),
                    _F("--name", **REQ),
                    _F("--rated-kw", kw="rated_power_w", conv=power("rated_kw"), **REQ),
                    _F("--capacity-kwh", kw="capacity_wh", conv=opt(energy("capacity_kwh"), 0)),
                    _F("--installed-on"),
                ),
            ),
            _L(
                "list",
                "list assets",
                "assets",
                _LIST_KEYS,
                assets.list_assets,
                (
                    _F("--site", kw="site_code"),
                    _F("--kind", choices=assets.ASSET_KINDS),
                    _F("--status", choices=assets.ASSET_STATUSES),
                ),
            ),
            _R("show", "show one asset", "asset", _KEYS, assets.get_asset, (_F("code"),)),
            status_command(
                "status",
                "move an asset through its lifecycle",
                "asset",
                assets.set_asset_status,
                (_F("code"), _F("status", choices=assets.ASSET_STATUSES)),
            ),
            lines_report_command(
                "age",
                "asset age bands, rated capacity and stale transitions",
                "asset_age",
                asset_age.age_report,
                (
                    _F("--as-of", **REQ),
                    _F("--site", kw="site_code"),
                    _F(
                        "--stale-days",
                        type=int,
                        default=asset_age.DEFAULT_STALE_DAYS,
                    ),
                ),
                asset_age_lines,
                # Exit 1 only on a planned/installed asset stuck in
                # status beyond --stale-days; unknown/future install
                # dates warn at 0.
                lambda report: bool(report["attention_required"]),
            ),
            lines_report_command(
                "degradation",
                "monthly capacity-factor trend and worst decliners",
                "asset_degradation",
                degradation_report.degradation_report,
                (
                    _F("--from", dest="from_on", kw="from_on", **REQ),
                    _F("--to", dest="to_on", kw="to_on", **REQ),
                    _F("--site", kw="site_code"),
                    _F("--kind", choices=degradation.GENERATION_KINDS),
                    _F(
                        "--max-decline-bp-per-month",
                        type=int,
                        default=degradation.DEFAULT_MAX_DECLINE_BP_PER_MONTH,
                    ),
                    _F(
                        "--min-months",
                        type=int,
                        default=degradation.DEFAULT_MIN_MONTHS,
                    ),
                    _F("--worst", type=int, default=degradation.DEFAULT_WORST),
                ),
                degradation_lines,
                # Exit 1 only on a judged exact slope declining
                # beyond the threshold; partial/insufficient data
                # warns in the report at 0.
                lambda report: bool(report["attention_required"]),
            ),
        ),
    )
