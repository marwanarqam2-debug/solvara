"""CLI for wave/tidal devices, cables, windows and output."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import tidal, tidal_output, tidal_reports, tidal_summary, tidal_windows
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
_DEVICE_REQ = _F("--device", kw="device_code", **REQ)
_DEVICE_FILTER = _F("--device", kw="device_code")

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


def _cable_group(sub: SubParsers) -> None:
    unit = ("tidal_cable", _CABLE)
    command_group(
        sub,
        "tidalcable",
        "subsea cables and mooring lines",
        (
            _E(
                "add",
                "register a subsea cable or mooring line on a device",
                *unit,
                tidal.add_cable,
                (
                    _F("code"),
                    _DEVICE_REQ,
                    _F("--kind", choices=tidal.CABLE_KINDS, **REQ),
                    _F("--length-m", kw="length_milli_m", conv=milli("length_m"), **REQ),
                    _F("--voltage-kv", kw="voltage_milli_kv", conv=milli("voltage_kv"), **REQ),
                    _F("--burial-m", kw="burial_milli_m", conv=milli("burial_m"), **REQ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list subsea cables and mooring lines",
                "tidal_cables",
                _CABLE,
                tidal.list_cables,
                (
                    _DEVICE_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=tidal.CABLE_STATUSES),
                    _F("--kind", choices=tidal.CABLE_KINDS),
                ),
            ),
            _R("show", "show one tidal cable", *unit, tidal.get_cable, _cf.CODE_ONLY_FIELDS),
            _cf.status_leaf(
                "status",
                "planned/active/faulted/retired",
                "tidal_cable",
                tidal.set_cable_status,
                tidal.CABLE_STATUSES,
            ),
        ),
    )


def _window_group(sub: SubParsers) -> None:
    unit = ("tidal_window", _WINDOW)
    command_group(
        sub,
        "tidalwindow",
        "tidal-cycle generation windows, forecast against actual",
        (
            _E(
                "add",
                "open a generation window with predicted resource and energy",
                *unit,
                tidal_windows.add_window,
                (
                    _F("code"),
                    _DEVICE_REQ,
                    _F("--phase", choices=tidal_windows.WINDOW_PHASES, **REQ),
                    _F("--regime", choices=tidal_windows.WINDOW_REGIMES, **REQ),
                    _F("--starts-at", **REQ),
                    _F("--ends-at", **REQ),
                    _F(
                        "--predicted-resource",
                        kw="predicted_resource_milli",
                        conv=milli("predicted_resource"),
                        **REQ,
                    ),
                    _F(
                        "--predicted-energy-kwh",
                        kw="predicted_energy_wh",
                        conv=energy("predicted_energy_kwh"),
                        **REQ,
                    ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list generation windows",
                "tidal_windows",
                _WINDOW,
                tidal_windows.list_windows,
                (
                    _DEVICE_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=tidal_windows.WINDOW_STATUSES),
                    _F("--phase", choices=tidal_windows.WINDOW_PHASES),
                    _F("--regime", choices=tidal_windows.WINDOW_REGIMES),
                ),
            ),
            _R(
                "show",
                "show one tidal window",
                *unit,
                tidal_windows.get_window,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "open/closed (second person, actuals)/cancelled",
                "tidal_window",
                tidal_windows.set_window_status,
                tidal_windows.WINDOW_STATUSES,
                (
                    _cf.ON_FIELD,
                    _F(
                        "--actual-resource",
                        kw="actual_resource_milli",
                        conv=opt(milli("actual_resource"), None),
                    ),
                    _F(
                        "--actual-energy-kwh",
                        kw="actual_energy_wh",
                        conv=opt(energy("actual_energy_kwh"), None),
                    ),
                ),
            ),
        ),
    )


def _output_group(sub: SubParsers) -> None:
    unit = ("tidal_output", _OUTPUT)
    command_group(
        sub,
        "tidaloutput",
        "metered output and availability against the resource",
        (
            _E(
                "add",
                "record gross/parasitic energy and available/resource minutes",
                *unit,
                tidal_output.add_output,
                (
                    _F("code"),
                    _DEVICE_REQ,
                    _F("--period-start", **REQ),
                    _F("--period-end", **REQ),
                    _F(
                        "--gross-energy-kwh",
                        kw="gross_energy_wh",
                        conv=energy("gross_energy_kwh"),
                        **REQ,
                    ),
                    _F(
                        "--parasitic-energy-kwh",
                        kw="parasitic_energy_wh",
                        conv=energy("parasitic_energy_kwh"),
                        **REQ,
                    ),
                    _F("--available-minutes", type=int, **REQ),
                    _F("--resource-minutes", type=int, **REQ),
                    _F("--window", kw="window_code"),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list metered output records",
                "tidal_output",
                _OUTPUT,
                tidal_output.list_output,
                (
                    _DEVICE_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--window", kw="window_code"),
                    _F("--status", choices=tidal_output.OUTPUT_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one output record",
                *unit,
                tidal_output.get_output,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "recorded/verified (second person)/void",
                "tidal_output",
                tidal_output.set_output_status,
                tidal_output.OUTPUT_STATUSES,
                (_cf.ON_FIELD,),
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    from solvara import cli_tidal_ops

    _device_group(sub)
    _cable_group(sub)
    _window_group(sub)
    _output_group(sub)
    cli_tidal_ops.register(sub)
