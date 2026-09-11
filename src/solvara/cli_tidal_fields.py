"""CLI for wave/tidal devices, cables, windows and output.

Split from ``cli_tidal`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_tidal``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import tidal, tidal_reports, tidal_summary, tidal_windows
from solvara.cli_common import Columns, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, milli, opt, percent, power = _cf.energy, _cf.milli, _cf.opt, _cf.percent, _cf.power
lines_report_command = _cf.lines_report_command

_DEVICE: Columns = [
    "code",
    "site",
    "asset",
    "kind",
    ("rated_kw", "rated kW"),
    ("depth_m", "depth m"),
    ("min_resource", "cut-in"),
    ("rated_resource", "rated res"),
    ("max_resource", "cut-out"),
    "status",
    "open_windows",
    "faulted_cables",
    ("verified_net_kwh", "net kWh"),
]
_CABLE: Columns = [
    "code",
    "device",
    "site",
    "kind",
    ("length_m", "length m"),
    ("voltage_kv", "kV"),
    ("burial_m", "burial m"),
    "status",
    "scheduled_inspections",
    "failed_inspections",
]
_WINDOW: Columns = [
    "code",
    "device",
    "site",
    "phase",
    "regime",
    "starts_at",
    "ends_at",
    ("predicted_resource", "pred res"),
    ("predicted_energy_kwh", "pred kWh"),
    "predicted_band",
    "status",
    ("actual_energy_kwh", "actual kWh"),
    "forecast_ratio_bp",
]
_OUTPUT: Columns = [
    "code",
    "device",
    "site",
    "window",
    "period_start",
    "period_end",
    ("net_energy_kwh", "net kWh"),
    "time_availability_bp",
    "resource_share_bp",
    "capture_bp",
    "status",
    "verified_by",
]
_DEVICE_REQ, _DEVICE_FILTER = _cf.ref_fields("device")

_availability_lines = _cf.report_lines(
    "{verified_records} verified records, net {net_energy_kwh} kWh, availability "
    "{time_availability_bp} bp over {period_minutes} minutes; "
    "below target: {below_target_devices}",
    (
        "by_device",
        [
            "device",
            "site",
            "kind",
            "records",
            "net_energy_wh",
            "time_availability_bp",
            "availability_target_bp",
            "capture_bp",
            "meets_target",
        ],
    ),
)
_resource_lines = _cf.report_lines(
    "{closed_count} closed windows, actual {actual_energy_kwh} kWh against forecast "
    "({forecast_ratio_bp} bp); {open_count} open, shortfall: {shortfall_windows}",
    (
        "by_phase",
        ["phase", "windows", "predicted_energy_wh", "actual_energy_wh", "forecast_ratio_bp"],
    ),
    (
        "by_regime",
        ["regime", "windows", "predicted_energy_wh", "actual_energy_wh", "forecast_ratio_bp"],
    ),
)
_summary_lines = _cf.report_lines(
    "{active_count} of {device_count} devices active ({active_rated_kw} kW) as of {as_of}; "
    "{faulted_cables} faulted cables, {overdue_inspections} overdue inspections, "
    "{due_cleanings} due cleanings, net {verified_net_kwh} kWh",
    ("by_kind", ["kind", "devices", "active", "rated_power_w", "verified_net_wh"]),
)


def _device_group(sub: SubParsers) -> None:
    unit = ("tidal_device", _DEVICE)
    command_group(
        sub,
        "tidaldevice",
        "wave and tidal device register and fleet reporting",
        (
            _E(
                "add",
                "register a tidal turbine or wave device with its envelope",
                *unit,
                tidal.add_device,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _F("--kind", choices=tidal.DEVICE_KINDS, **REQ),
                    _F("--rated-kw", kw="rated_power_w", conv=power("rated_power"), **REQ),
                    _F("--dimension-m", kw="dimension_milli_m", conv=milli("dimension_m"), **REQ),
                    _F("--depth-m", kw="depth_milli_m", conv=milli("depth_m"), **REQ),
                    _F(
                        "--min-resource", kw="min_resource_milli", conv=milli("min_resource"), **REQ
                    ),
                    _F(
                        "--rated-resource",
                        kw="rated_resource_milli",
                        conv=milli("rated_resource"),
                        **REQ,
                    ),
                    _F(
                        "--max-resource", kw="max_resource_milli", conv=milli("max_resource"), **REQ
                    ),
                    _F(
                        "--availability-target-percent",
                        kw="availability_target_bp",
                        conv=percent("availability_target"),
                        **REQ,
                    ),
                    _F(
                        "--cleaning-trigger-percent",
                        kw="cleaning_trigger_bp",
                        conv=percent("cleaning_trigger"),
                        **REQ,
                    ),
                    _F("--asset", kw="asset_code"),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list wave and tidal devices",
                "tidal_devices",
                _DEVICE,
                tidal.list_devices,
                (
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=tidal.DEVICE_STATUSES),
                    _F("--kind", choices=tidal.DEVICE_KINDS),
                ),
            ),
            _R("show", "show one tidal device", *unit, tidal.get_device, _cf.CODE_ONLY_FIELDS),
            _cf.status_leaf(
                "status",
                "planned/active/maintenance/retired",
                "tidal_device",
                tidal.set_device_status,
                tidal.DEVICE_STATUSES,
            ),
            lines_report_command(
                "availability",
                "verified availability against target and capture by device",
                "tidal_availability",
                tidal_reports.availability_report,
                (_cf.SITE_FILTER_FIELD, _DEVICE_FILTER, *_cf.FROM_TO_FIELDS),
                _availability_lines,
                negative="has_below_target",
            ),
            lines_report_command(
                "resource",
                "closed-window forecast accuracy by phase and regime",
                "tidal_resource",
                tidal_reports.resource_report,
                (
                    _cf.SITE_FILTER_FIELD,
                    _DEVICE_FILTER,
                    _F("--phase", choices=tidal_windows.WINDOW_PHASES),
                    _F("--regime", choices=tidal_windows.WINDOW_REGIMES),
                ),
                _resource_lines,
                negative="has_shortfall",
            ),
            lines_report_command(
                "summary",
                "fleet capacity, subsea health and verified energy",
                "tidal_summary",
                tidal_summary.summary_report,
                (_F("--as-of", **REQ), _cf.SITE_FILTER_FIELD),
                _summary_lines,
                negative="has_attention",
            ),
        ),
    )
