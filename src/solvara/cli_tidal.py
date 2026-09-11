"""CLI for wave/tidal devices, cables, windows and output."""

from __future__ import annotations  # noqa: I001

from solvara import cli_fields as _cf
from solvara import tidal, tidal_output, tidal_windows
from solvara.cli_common import SubParsers, command_group

from solvara.cli_tidal_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    energy as energy,
    milli as milli,
    opt as opt,
    percent as percent,
    power as power,
    lines_report_command as lines_report_command,
    _DEVICE as _DEVICE,
    _CABLE as _CABLE,
    _WINDOW as _WINDOW,
    _OUTPUT as _OUTPUT,
    _DEVICE_REQ as _DEVICE_REQ,
    _DEVICE_FILTER as _DEVICE_FILTER,
    _availability_lines as _availability_lines,
    _resource_lines as _resource_lines,
    _summary_lines as _summary_lines,
    _device_group as _device_group,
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
