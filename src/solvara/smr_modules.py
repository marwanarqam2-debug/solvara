"""SMR reactor modules and their operating licences.

A module carries the promises later records are judged against:
thermal and electric power (electric may not exceed thermal, so
efficiency is derived, never stated), design life and the refuelling
interval. It may enter operation only while an active operating
licence covers the day, and it may retire only when no live core,
fuel, outage or licence remains. A licence is approved second-person
inside its own validity window, and two active licences of one kind
may not overlap on a module. Powers are integer watts behind kW
flags; nothing is clamped.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import date_or_today, day_or_today, parse_day, today_iso
from solvara.units import ratio_bp, require_positive

TECHNOLOGIES = ("pwr", "bwr", "msr", "htgr", "sfr", "lfr")
MODULE_STATUSES = ("planned", "commissioning", "operating", "shutdown", "retired")
MODULE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("commissioning", "retired"),
    "commissioning": ("operating", "shutdown", "retired"),
    "operating": ("shutdown",),
    "shutdown": ("operating", "retired"),
    "retired": (),
}
LICENCE_KINDS = ("operating", "fuel_handling", "waste_storage", "decommissioning")
LICENCE_STATUSES = ("draft", "active", "suspended", "expired", "revoked")
LICENCE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "revoked"),
    "active": ("suspended", "expired", "revoked"),
    "suspended": ("active", "expired", "revoked"),
    "expired": (),
    "revoked": (),
}

_MODULE_SELECT = (
    "SELECT smr_modules.*, sites.code AS site_code,"
    " sites.status AS site_status FROM smr_modules"
    " JOIN sites ON sites.id = smr_modules.site_id"
)
_MODULE_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "technology",
    "thermal_power_w",
    entity.kw_field("thermal_power_kw", "thermal_power_w"),
    "electric_power_w",
    entity.kw_field("electric_power_kw", "electric_power_w"),
    "design_life_years",
    "refuel_interval_days",
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
module_row = entity.row_lookup(_MODULE_SELECT, "smr_modules", "reactor module")
require_live_module = entity.status_guard(
    module_row,
    "reactor module",
    forbidden={"retired": ("module_retired", "is retired")},
)


def present_module(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _MODULE_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM smr_cores WHERE module_id = ?"
            "   AND status != 'discharged') AS live_cores,"
            " (SELECT COUNT(*) FROM smr_fuel_assemblies WHERE module_id = ?"
            "   AND status = 'in_core') AS in_core,"
            " (SELECT COUNT(*) FROM smr_fuel_assemblies WHERE module_id = ?"
            "   AND status = 'fresh') AS fresh,"
            " (SELECT COUNT(*) FROM smr_licences WHERE module_id = ?"
            "   AND status = 'active') AS active_licences,"
            " (SELECT COUNT(*) FROM smr_outages WHERE module_id = ?"
            "   AND status IN ('planned','approved','in_progress'))"
            "   AS open_outages,"
            " (SELECT COUNT(*) FROM smr_safety_tests WHERE module_id = ?"
            "   AND status = 'scheduled' AND due_on < ?) AS overdue_tests,"
            " (SELECT COALESCE(SUM(generated_wh), 0)"
            "   FROM smr_generation_records WHERE module_id = ?"
            "   AND status IN ('confirmed','locked')) AS generated,"
            " (SELECT COUNT(*) FROM smr_generation_records"
            "   WHERE module_id = ? AND status IN ('confirmed','locked'))"
            "   AS generation_days",
            (*([row["id"]] * 6), today_iso(), row["id"], row["id"]),
        )
    )
    presented["efficiency_bp"] = ratio_bp(int(row["electric_power_w"]), int(row["thermal_power_w"]))
    presented["live_core_count"] = int(totals["live_cores"])
    presented["in_core_assemblies"] = int(totals["in_core"])
    presented["fresh_assemblies"] = int(totals["fresh"])
    presented["active_licence_count"] = int(totals["active_licences"])
    presented["open_outage_count"] = int(totals["open_outages"])
    presented["overdue_safety_tests"] = int(totals["overdue_tests"])
    presented["generated_wh"] = int(totals["generated"])
    presented["generation_days"] = int(totals["generation_days"])
    capacity_wh = int(row["electric_power_w"]) * 24 * int(totals["generation_days"])
    presented["capacity_factor_bp"] = ratio_bp(int(totals["generated"]), capacity_wh)
    return presented


get_module = entity.derived_presenter(module_row, present_module)
list_modules = entity.presenting_lister(
    "list_modules",
    _MODULE_SELECT,
    _MODULE_SPEC,
    "smr_modules.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "smr_modules.status", validate.choice_filter(MODULE_STATUSES, "status")),
        (
            "technology",
            "smr_modules.technology",
            validate.choice_filter(TECHNOLOGIES, "technology"),
        ),
    ),
    get_module,
)


def add_module(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    technology: str,
    thermal_power_w: int,
    electric_power_w: int,
    design_life_years: int,
    refuel_interval_days: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    technology = validate.require_choice(technology, TECHNOLOGIES, "technology")
    require_positive(thermal_power_w, "thermal_power")
    require_positive(electric_power_w, "electric_power")
    if electric_power_w > thermal_power_w:
        raise errors.ValidationError(
            f"electric power {electric_power_w} W exceeds thermal power" f" {thermal_power_w} W",
            code="electric_exceeds_thermal",
        )
    if not 1 <= design_life_years <= 100:
        raise errors.ValidationError(
            "design_life_years must be between 1 and 100", code="design_life_out_of_range"
        )
    require_positive(refuel_interval_days, "refuel_interval")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="smr_modules",
            label="reactor module",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "technology": technology,
                "thermal_power_w": thermal_power_w,
                "electric_power_w": electric_power_w,
                "design_life_years": design_life_years,
                "refuel_interval_days": refuel_interval_days,
                "status": "planned",
                "commissioned_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="smrmodule.add",
            entity="smr_module",
            detail=f"{technology} module at {site_code}",
            present_row=lambda s, c: get_module(s, c),
        )


def _operating_licence(store: Store, module_id: object, day: str) -> Row | None:
    return store.fetch_one(
        "SELECT code FROM smr_licences WHERE module_id = ? AND kind = 'operating'"
        " AND status = 'active' AND issued_on <= ? AND expires_on >= ?"
        " ORDER BY code LIMIT 1",
        (module_id, day, day),
    )


def set_module_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, MODULE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = module_row(store, code)
        entity.check_transition(
            "reactor module", code, str(row["status"]), target, MODULE_TRANSITIONS
        )
        if target in ("commissioning", "operating") and row["site_status"] == "decommissioned":
            raise errors.ConflictError(
                f"site {row['site_code']} is decommissioned", code="site_closed"
            )
        if target == "operating" and _operating_licence(store, row["id"], day) is None:
            raise errors.ConflictError(
                f"reactor module {code} has no active operating licence covering {day}",
                code="operating_licence_missing",
            )
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM smr_cores WHERE module_id = ?"
                    " AND status != 'discharged' ORDER BY code LIMIT 1",
                    "live core",
                    "module_cores_live",
                ),
                (
                    "SELECT code FROM smr_fuel_assemblies WHERE module_id = ?"
                    " AND status IN ('fresh','in_core') ORDER BY code LIMIT 1",
                    "fresh or in-core fuel assembly",
                    "module_fuel_live",
                ),
                (
                    "SELECT code FROM smr_outages WHERE module_id = ?"
                    " AND status IN ('planned','approved','in_progress')"
                    " ORDER BY code LIMIT 1",
                    "open outage",
                    "module_outages_open",
                ),
                (
                    "SELECT code FROM smr_licences WHERE module_id = ?"
                    " AND status IN ('draft','active','suspended')"
                    " ORDER BY code LIMIT 1",
                    "live licence",
                    "module_licences_live",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"reactor module {code} still has {label} {found['code']}",
                        code=error,
                    )
        extra: dict[str, object] = {}
        if target == "operating" and row["commissioned_on"] is None:
            extra = {"commissioned_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="smr_modules",
            label="reactor module",
            row=row,
            target=target,
            transitions=MODULE_TRANSITIONS,
            audit_action="smrmodule.status",
            entity="smr_module",
            extra=extra,
        )
        return get_module(store, code)


_LICENCE_SELECT = (
    "SELECT smr_licences.*, smr_modules.code AS module_code,"
    " smr_modules.status AS module_status FROM smr_licences"
    " JOIN smr_modules ON smr_modules.id = smr_licences.module_id"
)
_LICENCE_SPEC: entity.Spec = (
    "code",
    ("module", "module_code"),
    "kind",
    "regulator",
    "issued_on",
    "expires_on",
    "status",
    "approved_by",
    "approved_on",
    "created_by",
    *entity.SPEC_TAIL,
)
licence_row = entity.row_lookup(_LICENCE_SELECT, "smr_licences", "licence")


def present_licence(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LICENCE_SPEC)
    issued = parse_day(str(row["issued_on"]))
    expires = parse_day(str(row["expires_on"]))
    presented["validity_days"] = (expires - issued).days
    presented["days_to_expiry"] = (expires - date_or_today(None)).days
    presented["lapsed"] = str(row["status"]) == "active" and expires < date_or_today(None)
    return presented


get_licence = entity.derived_presenter(licence_row, present_licence)
list_licences = entity.presenting_lister(
    "list_licences",
    _LICENCE_SELECT,
    _LICENCE_SPEC,
    "smr_licences.expires_on, smr_licences.code",
    (
        ("module_code", "smr_modules.code", validate.optional_code),
        ("status", "smr_licences.status", validate.choice_filter(LICENCE_STATUSES, "status")),
        ("kind", "smr_licences.kind", validate.choice_filter(LICENCE_KINDS, "kind")),
    ),
    get_licence,
)


def add_licence(
    store: Store,
    actor: str,
    *,
    code: str,
    module_code: str,
    kind: str,
    regulator: str,
    issued_on: str,
    expires_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, LICENCE_KINDS, "kind")
    regulator = validate.require_name(regulator, "regulator")
    issued = parse_day(issued_on, "issued_on").isoformat()
    expires = parse_day(expires_on, "expires_on").isoformat()
    if expires <= issued:
        raise errors.ValidationError(
            f"expires_on {expires} must be after issued_on {issued}",
            code="licence_window_invalid",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        module = require_live_module(store, module_code)
        return entity.create_row(
            store,
            actor,
            table="smr_licences",
            label="licence",
            values={
                "code": code,
                "module_id": module["id"],
                "kind": kind,
                "regulator": regulator,
                "issued_on": issued,
                "expires_on": expires,
                "status": "draft",
                "approved_by": None,
                "approved_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="smrlicence.add",
            entity="smr_licence",
            detail=f"{kind} licence for {module_code}",
            present_row=lambda s, c: get_licence(s, c),
        )


def set_licence_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> active (second person, inside window) / suspended /
    expired (only once the window has run out) / revoked."""
    target = validate.require_choice(status, LICENCE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = licence_row(store, code)
        entity.check_transition("licence", code, str(row["status"]), target, LICENCE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "active":
            if row["approved_by"] is None:
                entity.require_second_person(
                    row["created_by"],
                    actor,
                    f"licence {code} was recorded by {actor};" " a second person must approve it",
                )
                extra = {"approved_by": actor, "approved_on": day}
            if not str(row["issued_on"]) <= day <= str(row["expires_on"]):
                raise errors.ConflictError(
                    f"licence {code} runs {row['issued_on']} to {row['expires_on']};"
                    f" it cannot activate on {day}",
                    code="licence_outside_window",
                )
            overlap = store.fetch_one(
                "SELECT code FROM smr_licences WHERE module_id = ? AND kind = ?"
                " AND status = 'active' AND id != ?"
                " AND issued_on <= ? AND ? <= expires_on ORDER BY code LIMIT 1",
                (row["module_id"], row["kind"], row["id"], row["expires_on"], row["issued_on"]),
            )
            if overlap is not None:
                raise errors.ConflictError(
                    f"licence {code} overlaps active {row['kind']} licence"
                    f" {overlap['code']} on module {row['module_code']}",
                    code="licence_overlap",
                )
        if target == "expired" and day <= str(row["expires_on"]):
            raise errors.ConflictError(
                f"licence {code} runs until {row['expires_on']} and cannot expire on {day}",
                code="licence_not_ended",
            )
        entity.apply_status_change(
            store,
            actor,
            table="smr_licences",
            label="licence",
            row=row,
            target=target,
            transitions=LICENCE_TRANSITIONS,
            audit_action="smrlicence.status",
            entity="smr_licence",
            extra=extra,
        )
        return get_licence(store, code)

