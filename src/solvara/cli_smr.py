"""CLI for small modular reactor fleet operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import smr_fuel as fuel
from solvara import smr_modules as modules
from solvara import smr_ops as ops
from solvara import smr_readings as readings
from solvara import smr_reports as reports
from solvara import smr_safety as safety
from solvara import smr_waste as waste
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
energy, mass, opt, percent, power = _cf.energy, _cf.mass, _cf.opt, _cf.percent, _cf.power
or_empty = _cf.or_empty
lines_report_command = _cf.lines_report_command
_group = _cf.register_group

_NOTE, _ON = _cf.NOTE_FIELD, _cf.ON_FIELD
_SITE_REQ, _SITE_FILTER = _cf.ref_fields("site")
_MODULE_REQ, _MODULE_FILTER = _cf.ref_fields("module")
_CORE_REQ, _CORE_FILTER = _cf.ref_fields("core")
_CASK_REQ, _CASK_FILTER = _cf.ref_fields("cask")
_MONITOR_REQ, _MONITOR_FILTER = _cf.ref_fields("monitor")

_fleet_lines = _cf.report_lines(
    "{module_count} reactor modules as of {as_of}: generated {generated_wh} Wh, "
    "{open_outage_count} open outages, {overdue_safety_tests} overdue safety tests",
    (
        "modules",
        ["module", "site", "technology", "status", "capacity_factor_bp", "operating_licence"],
    ),
)
_safety_lines = _cf.report_lines(
    "{test_count} safety tests as of {as_of}: {overdue_test_count} overdue, "
    "{failed_test_count} failed, {exceedance_count} radiation exceedances, "
    "{expiring_licence_count} licences expiring or lapsed",
    ("tests", ["test", "module", "system", "due_on", "status", "days_overdue"]),
    ("monitors", ["monitor", "module", "kind", "exceedance_count", "overdue"]),
    ("licences", ["licence", "module", "kind", "expires_on", "days_to_expiry", "lapsed"]),
)
_fuel_lines = _cf.report_lines(
    "{assembly_count} fuel assemblies as of {as_of}: {fresh_count} fresh, "
    "{in_core_count} in core, {spent_count} spent, {in_cask_count} in casks; "
    "{live_core_count} live cores, {cask_count} casks",
    ("assemblies_by_status", ["status", "count", "heavy_metal_grams"]),
    ("casks", ["cask", "module", "status", "loaded_assemblies", "fill_bp", "heat_bp"]),
)


def register(sub: SubParsers) -> None:
    _group(
        sub,
        "smrmodule",
        "reactor module",
        "smr_module",
        ["code", "site", "name", "technology", "electric_power_kw", "efficiency_bp", "status"],
        add=(
            modules.add_module,
            (
                _F("code"),
                _SITE_REQ,
                _F("--name", **REQ),
                _F("--technology", choices=modules.TECHNOLOGIES, **REQ),
                _F("--thermal-kw", kw="thermal_power_w", conv=power("thermal_power"), **REQ),
                _F("--electric-kw", kw="electric_power_w", conv=power("electric_power"), **REQ),
                _F("--design-life-years", type=int, **REQ),
                _F("--refuel-interval-days", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SITE_FILTER,
            _F("--status", choices=modules.MODULE_STATUSES),
            _F("--technology", choices=modules.TECHNOLOGIES),
        ),
        get_one=modules.get_module,
        list_fn=modules.list_modules,
        status=(modules.set_module_status, modules.MODULE_STATUSES, (_ON,)),
        extra=(
            lines_report_command(
                "report",
                "generation, capacity factor and licence position by module",
                "smr_fleet_report",
                reports.fleet_report,
                (_SITE_FILTER, _F("--as-of")),
                _fleet_lines,
                negative="has_fleet_concern",
            ),
        ),
    )
    _group(
        sub,
        "smrlicence",
        "licence",
        "smr_licence",
        ["code", "module", "kind", "regulator", "expires_on", "days_to_expiry", "status"],
        add=(
            modules.add_licence,
            (
                _F("code"),
                _MODULE_REQ,
                _F("--kind", choices=modules.LICENCE_KINDS, **REQ),
                _F("--regulator", **REQ),
                _F("--issued-on", **REQ),
                _F("--expires-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _MODULE_FILTER,
            _F("--status", choices=modules.LICENCE_STATUSES),
            _F("--kind", choices=modules.LICENCE_KINDS),
        ),
        get_one=modules.get_licence,
        list_fn=modules.list_licences,
        status=(modules.set_licence_status, modules.LICENCE_STATUSES, (_ON,)),
    )
    _group(
        sub,
        "smrcore",
        "core",
        "smr_core",
        ["code", "module", "cycle_number", "in_core_assemblies", "burnup_bp_of_target", "status"],
        add=(
            fuel.add_core,
            (
                _F("code"),
                _MODULE_REQ,
                _F("--cycle-number", type=int, **REQ),
                _F("--target-burnup-mwd-per-tonne", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(_MODULE_FILTER, _F("--status", choices=fuel.CORE_STATUSES)),
        get_one=fuel.get_core,
        list_fn=fuel.list_cores,
        status=(fuel.set_core_status, fuel.CORE_STATUSES, (_ON,)),
    )
    _group(
        sub,
        "smrfuel",
        "fuel assembly",
        "smr_fuel_assembly",
        ["code", "module", "core", "cask", "enrichment_percent", "burnup_mwd_per_tonne", "status"],
        add=(
            fuel.add_assembly,
            (
                _F("code"),
                _MODULE_REQ,
                _F("--enrichment-percent", kw="enrichment_bp", conv=percent("enrichment"), **REQ),
                _F("--heavy-metal-kg", kw="heavy_metal_grams", conv=mass("heavy_metal"), **REQ),
                _F("--decay-heat-kw", kw="decay_heat_w", conv=opt(power("decay_heat"), 0)),
                _NOTE,
            ),
        ),
        list_filters=(
            _MODULE_FILTER,
            _CORE_FILTER,
            _CASK_FILTER,
            _F("--status", choices=fuel.ASSEMBLY_STATUSES),
        ),
        get_one=fuel.get_assembly,
        list_fn=fuel.list_assemblies,
        status=(
            fuel.set_assembly_status,
            fuel.ASSEMBLY_STATUSES,
            (
                _CORE_FILTER,
                _CASK_FILTER,
                _F("--position", conv=or_empty),
                _F("--burnup-mwd-per-tonne", type=int),
            ),
        ),
        extra=(
            lines_report_command(
                "report",
                "assemblies by state, live cores and cask fill",
                "smr_fuel_report",
                reports.fuel_report,
                (_F("--as-of"),),
                _fuel_lines,
                negative="has_fuel_concern",
            ),
        ),
    )
    _group(
        sub,
        "smroutage",
        "outage",
        "smr_outage",
        ["code", "module", "kind", "starts_on", "ends_on", "planned_days", "overdue", "status"],
        add=(
            fuel.add_outage,
            (
                _F("code"),
                _MODULE_REQ,
                _F("--kind", choices=fuel.OUTAGE_KINDS, **REQ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _MODULE_FILTER,
            _F("--status", choices=fuel.OUTAGE_STATUSES),
            _F("--kind", choices=fuel.OUTAGE_KINDS),
        ),
        get_one=fuel.get_outage,
        list_fn=fuel.list_outages,
        status=(fuel.set_outage_status, fuel.OUTAGE_STATUSES, (_ON,)),
    )
    _group(
        sub,
        "smrsafety",
        "safety test",
        "smr_safety_test",
        ["code", "module", "system", "due_on", "overdue", "days_overdue", "status"],
        add=(
            safety.add_test,
            (
                _F("code"),
                _MODULE_REQ,
                _F("--system", choices=safety.SAFETY_SYSTEMS, **REQ),
                _F("--criterion", **REQ),
                _F("--interval-days", type=int, **REQ),
                _F("--due-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _MODULE_FILTER,
            _F("--status", choices=safety.TEST_STATUSES),
            _F("--system", choices=safety.SAFETY_SYSTEMS),
        ),
        get_one=safety.get_test,
        list_fn=safety.list_tests,
        status=(safety.set_test_status, safety.TEST_STATUSES, (_ON,)),
        extra=(
            lines_report_command(
                "report",
                "overdue and failed tests, radiation exceedances, licence expiry",
                "smr_safety_report",
                reports.safety_report,
                (_F("--as-of"),),
                _safety_lines,
                negative="has_safety_concern",
            ),
        ),
    )
    _group(
        sub,
        "smrradmon",
        "radiation monitor",
        "smr_radiation_monitor",
        [
            "code",
            "module",
            "name",
            "kind",
            "last_reading_on",
            "exceedance_count",
            "overdue",
            "status",
        ],
        add=(
            safety.add_monitor,
            (
                _F("code"),
                _MODULE_REQ,
                _F("--name", **REQ),
                _F("--kind", choices=safety.MONITOR_KINDS, **REQ),
                _F("--limit-micro-sv-per-hour", type=int, **REQ),
                _F("--sampling-interval-days", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _MODULE_FILTER,
            _F("--status", choices=safety.MONITOR_STATUSES),
            _F("--kind", choices=safety.MONITOR_KINDS),
        ),
        get_one=safety.get_monitor,
        list_fn=safety.list_monitors,
        status=(safety.set_monitor_status, safety.MONITOR_STATUSES, ()),
    )
    _group(
        sub,
        "smrrad",
        "radiation reading",
        "smr_radiation_reading",
        [
            "code",
            "monitor",
            "module",
            "read_on",
            "dose_rate_micro_sv_per_hour",
            "exceeds_limit",
            "status",
        ],
        add=(
            readings.add_reading,
            (
                _F("code"),
                _MONITOR_REQ,
                _F("--read-on", **REQ),
                _F("--dose-rate-micro-sv-per-hour", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _MONITOR_FILTER,
            _MODULE_FILTER,
            _F("--status", choices=safety.READING_STATUSES),
        ),
        get_one=readings.get_reading,
        list_fn=readings.list_readings,
        status=(readings.set_reading_status, safety.READING_STATUSES, (_ON,)),
    )
    _group(
        sub,
        "smrcask",
        "waste cask",
        "smr_waste_cask",
        ["code", "module", "name", "kind", "loaded_assemblies", "fill_bp", "heat_bp", "status"],
        add=(
            waste.add_cask,
            (
                _F("code"),
                _MODULE_REQ,
                _F("--name", **REQ),
                _F("--kind", choices=waste.CASK_KINDS, **REQ),
                _F("--capacity-assemblies", type=int, **REQ),
                _F("--heat-limit-kw", kw="heat_limit_w", conv=power("heat_limit"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _MODULE_FILTER,
            _F("--status", choices=waste.CASK_STATUSES),
            _F("--kind", choices=waste.CASK_KINDS),
        ),
        get_one=waste.get_cask,
        list_fn=waste.list_casks,
        status=(
            waste.set_cask_status,
            waste.CASK_STATUSES,
            (_ON, _F("--destination", conv=or_empty)),
        ),
    )
    _group(
        sub,
        "smrshift",
        "operator shift",
        "smr_operator_shift",
        [
            "code",
            "module",
            "operator",
            "role",
            "starts_at",
            "ends_at",
            "duration_minutes",
            "status",
        ],
        add=(
            ops.add_shift,
            (
                _F("code"),
                _MODULE_REQ,
                _F("--operator", **REQ),
                _F("--role", choices=ops.SHIFT_ROLES, **REQ),
                _F("--starts-at", **REQ),
                _F("--ends-at", **REQ),
                _F("--licence-expires-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _MODULE_FILTER,
            _F("--operator"),
            _F("--status", choices=ops.SHIFT_STATUSES),
            _F("--role", choices=ops.SHIFT_ROLES),
        ),
        get_one=ops.get_shift,
        list_fn=ops.list_shifts,
        status=(ops.set_shift_status, ops.SHIFT_STATUSES, (_ON,)),
    )
    _group(
        sub,
        "smrgen",
        "generation record",
        "smr_generation_record",
        ["code", "module", "period_on", "generated_kwh", "capacity_factor_bp", "status"],
        add=(
            ops.add_generation,
            (
                _F("code"),
                _MODULE_REQ,
                _F("--period-on", **REQ),
                _F("--generated-kwh", kw="generated_wh", conv=energy("generated"), **REQ),
                _F("--exported-kwh", kw="exported_wh", conv=energy("exported"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(_MODULE_FILTER, _F("--status", choices=ops.GENERATION_STATUSES)),
        get_one=ops.get_generation,
        list_fn=ops.list_generation,
        status=(ops.set_generation_status, ops.GENERATION_STATUSES, (_ON,)),
    )
