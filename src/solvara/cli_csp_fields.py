"""CLI for CSP plants, heliostat fields, receivers and storage.

Split from ``cli_csp`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_csp``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import csp
from solvara.cli_common import Columns, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, milli, opt, or_empty, percent, power, tenths = (
    _cf.energy,
    _cf.milli,
    _cf.opt,
    _cf.or_empty,
    _cf.percent,
    _cf.power,
    _cf.tenths,
)
headline_lines = _cf.headline_lines
lines_report_command = _cf.lines_report_command

_PLANT: Columns = [
    "code",
    "site",
    "name",
    "technology",
    ("rated_kw", "rated kW"),
    ("thermal_capacity_kw", "thermal kW"),
    "status",
    "field_count",
    "aperture_used_bp",
    "storage_fill_bp",
    "open_dispatches",
]
_FIELD: Columns = [
    "code",
    "plant",
    "site",
    "mirror_count",
    ("mirror_area_m2", "mirror m2"),
    "reflectivity_target_bp",
    "wash_interval_days",
    "status",
    "latest_reflectivity_bp",
    "below_target",
    "last_washed_on",
]
_RECEIVER: Columns = [
    "code",
    "plant",
    "site",
    "kind",
    ("rated_thermal_kw", "thermal kW"),
    ("max_temp_c", "max C"),
    "efficiency_bp",
    "status",
    "open_dispatches",
]
_STORAGE: Columns = [
    "code",
    "plant",
    "site",
    "medium",
    ("capacity_thermal_kwh", "capacity kWh"),
    ("stored_thermal_kwh", "stored kWh"),
    "fill_bp",
    "status",
    "open_dispatches",
]
_NOTE, _ON, _CODE_ONLY = _cf.NOTE_FIELD, _cf.ON_FIELD, _cf.CODE_ONLY_FIELDS
_SITE_FILTER = _F("--site", kw="site_code")
_PLANT_REQ = _F("--plant", kw="plant_code", **REQ)
_PLANT_FILTER = _F("--plant", kw="plant_code")


_storage_lines = _cf.report_lines(
    "{storage_count} storage units, fill {fill_bp} bp, {below_reserve_count} "
    "below reserve; {below_min_level_count} fluid stocks below minimum",
    (
        "storage_units",
        [
            "storage",
            "plant",
            "medium",
            "status",
            "stored_thermal_kwh",
            "fill_bp",
            "below_reserve",
        ],
    ),
    (
        "fluid_stocks",
        ["stock", "plant", "fluid_kind", "inventory_kg", "min_level_kg", "below_min_level"],
    ),
)


def _plant_group(sub: SubParsers) -> None:
    unit = ("csp_plant", _PLANT)
    command_group(
        sub,
        "cspplant",
        "concentrated solar thermal plant register",
        (
            _E(
                "add",
                "register a CSP plant at a site",
                *unit,
                csp.add_plant,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _F("--name", **REQ),
                    _F("--technology", choices=csp.PLANT_TECHNOLOGIES, **REQ),
                    _F("--rated-kw", kw="rated_power_w", conv=power("rated_power"), **REQ),
                    _F(
                        "--thermal-capacity-kw",
                        kw="thermal_capacity_w",
                        conv=power("thermal_capacity"),
                        **REQ,
                    ),
                    _F(
                        "--aperture-m2",
                        kw="aperture_area_milli_m2",
                        conv=milli("aperture_m2"),
                        **REQ,
                    ),
                    _F("--design-dni-w-m2", type=int, **REQ),
                    _F(
                        "--cold-temp-c",
                        kw="cold_temp_tenths_c",
                        conv=tenths("cold_temp_c"),
                        **REQ,
                    ),
                    _F(
                        "--hot-temp-c",
                        kw="hot_temp_tenths_c",
                        conv=tenths("hot_temp_c"),
                        **REQ,
                    ),
                    _F(
                        "--min-load-percent",
                        kw="min_load_bp",
                        conv=percent("min_load"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list CSP plants with field/storage totals",
                "csp_plants",
                _PLANT,
                csp.list_plants,
                (
                    _SITE_FILTER,
                    _F("--status", choices=csp.PLANT_STATUSES),
                    _F("--technology", choices=csp.PLANT_TECHNOLOGIES),
                ),
            ),
            _R("show", "show one CSP plant", *unit, csp.get_plant, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/commissioning/operating/maintenance/decommissioned",
                "csp_plant",
                csp.set_plant_status,
                csp.PLANT_STATUSES,
            ),
        ),
    )
