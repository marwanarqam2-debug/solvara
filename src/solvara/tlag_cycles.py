"""Lagoon generation cycles: one ebb or flood, priced by physics.

A cycle is the controlled emptying (ebb, level falling) or
filling (flood, level rising) of the basin through the
commissioned turbines. Levels must sit inside the operating
band and move the way the mode says; the window may not
overlap another live cycle on the same lagoon and may not run
longer than half a tidal cycle. Predicted energy, and the
actual recorded when a second person closes the cycle, are
both capped twice: by the basin physics between the two
levels at a stated maximum conversion efficiency, and by the
commissioned nameplate over the window -- a cycle can claim
neither more energy than the water held nor more than the
machines could carry. Forecast error and realised efficiency
are derived, never typed.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import tlag_lagoons as lagoons
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, format_instant, parse_instant, period_seconds
from solvara.units import ratio_bp, require_non_negative

CYCLE_MODES = ("ebb", "flood")
CYCLE_STATUSES = ("open", "closed", "void")
CYCLE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("closed", "void"),
    "closed": (),
    "void": (),
}
MAX_EFFICIENCY_BP = 8500
MAX_WINDOW_SECONDS = 22_500

_SELECT = (
    "SELECT tlag_cycles.*, tlag_lagoons.code AS lagoon_code,"
    " tlag_lagoons.status AS lagoon_status,"
    " tlag_lagoons.basin_area_milli_km2 AS basin_area_milli_km2,"
    " tlag_lagoons.min_level_milli_m AS lagoon_min_level_milli_m,"
    " tlag_lagoons.max_level_milli_m AS lagoon_max_level_milli_m,"
    " sites.code AS site_code FROM tlag_cycles"
    " JOIN tlag_lagoons ON tlag_lagoons.id = tlag_cycles.lagoon_id"
    " JOIN sites ON sites.id = tlag_lagoons.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("lagoon", "lagoon_code"),
    ("site", "site_code"),
    "mode",
    "starts_at",
    "ends_at",
    "start_level_milli_m",
    entity.milli_field("start_level_m", "start_level_milli_m"),
    "end_level_milli_m",
    entity.milli_field("end_level_m", "end_level_milli_m"),
    "predicted_wh",
    entity.kwh_field("predicted_kwh", "predicted_wh"),
    "actual_wh",
    entity.kwh_field("actual_kwh", "actual_wh", optional=True),
    "status",
    "created_by",
    "closed_by",
    "closed_on",
    *entity.SPEC_TAIL,
)
cycle_row = entity.row_lookup(_SELECT, "tlag_cycles", "lagoon cycle", "tlag_cycle_not_found")


def _levels(row: Row) -> tuple[int, int]:
    """High and low level above the lagoon minimum, in milli-m."""
    floor = int(row["lagoon_min_level_milli_m"])
    start = int(row["start_level_milli_m"]) - floor
    end = int(row["end_level_milli_m"]) - floor
    return max(start, end), min(start, end)


def theoretical_cycle_wh(row: Row) -> int:
    high, low = _levels(row)
    return lagoons.theoretical_wh(int(row["basin_area_milli_km2"]), high, low)


def present_cycle(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    seconds = period_seconds(
        parse_instant(str(row["starts_at"])), parse_instant(str(row["ends_at"]))
    )
    theoretical = theoretical_cycle_wh(row)
    presented["duration_seconds"] = seconds
    presented["level_drop_milli_m"] = abs(
        int(row["start_level_milli_m"]) - int(row["end_level_milli_m"])
    )
    presented["theoretical_wh"] = theoretical
    presented["efficiency_cap_wh"] = theoretical * MAX_EFFICIENCY_BP // 10_000
    presented["predicted_share_bp"] = ratio_bp(int(row["predicted_wh"]), theoretical)
    actual = row["actual_wh"]
    presented["actual_share_bp"] = (
        ratio_bp(int(actual), theoretical) if actual is not None else None
    )
    presented["forecast_error_bp"] = (
        ratio_bp(int(actual) - int(row["predicted_wh"]), int(row["predicted_wh"]))
        if actual is not None and int(row["predicted_wh"])
        else None
    )
    presented["lagoon_status"] = row["lagoon_status"]
    return presented


get_cycle = entity.derived_presenter(cycle_row, present_cycle)
list_cycles = entity.presenting_lister(
    "list_cycles",
    _SELECT,
    _SPEC,
    "tlag_cycles.starts_at, tlag_cycles.code",
    (
        ("lagoon_code", "tlag_lagoons.code", validate.optional_code),
        ("mode", "tlag_cycles.mode", validate.choice_filter(CYCLE_MODES, "mode")),
        ("status", "tlag_cycles.status", validate.choice_filter(CYCLE_STATUSES, "status")),
    ),
    get_cycle,
)


def _energy_guard(
    store: Store, lagoon: Row, energy_wh: int, theoretical: int, seconds: int, label: str
) -> None:
    cap = theoretical * MAX_EFFICIENCY_BP // 10_000
    if energy_wh > cap:
        raise errors.ValidationError(
            f"{label} energy {energy_wh} Wh exceeds {MAX_EFFICIENCY_BP // 100}%"
            f" of the basin physics {theoretical} Wh for this cycle",
            code="tlag_energy_above_physics",
        )
    totals = lagoons.fleet_totals(store, lagoon["id"])
    nameplate_cap = int(totals["commissioned_capacity_w"]) * seconds // 3600
    if energy_wh > nameplate_cap:
        raise errors.ValidationError(
            f"{label} energy {energy_wh} Wh exceeds the commissioned"
            f" nameplate over the window ({nameplate_cap} Wh)",
            code="tlag_energy_above_nameplate",
        )


def add_cycle(
    store: Store,
    actor: str,
    *,
    code: str,
    lagoon_code: str,
    mode: str,
    starts_at: str,
    ends_at: str,
    start_level_milli_m: int,
    end_level_milli_m: int,
    predicted_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    mode = validate.require_choice(mode, CYCLE_MODES, "mode")
    require_non_negative(start_level_milli_m, "start_level")
    require_non_negative(end_level_milli_m, "end_level")
    require_non_negative(predicted_wh, "predicted")
    start = parse_instant(starts_at, "starts_at")
    end = parse_instant(ends_at, "ends_at")
    seconds = period_seconds(start, end)
    if seconds <= 0:
        raise errors.ValidationError("ends_at must fall after starts_at", code="bad_period")
    if seconds > MAX_WINDOW_SECONDS:
        raise errors.ValidationError(
            "a generation cycle may not run longer than half a tidal cycle",
            code="tlag_cycle_too_long",
        )
    if mode == "ebb" and start_level_milli_m <= end_level_milli_m:
        raise errors.ValidationError(
            "an ebb cycle empties the lagoon: start level must exceed end level",
            code="tlag_ebb_levels",
        )
    if mode == "flood" and end_level_milli_m <= start_level_milli_m:
        raise errors.ValidationError(
            "a flood cycle fills the lagoon: end level must exceed start level",
            code="tlag_flood_levels",
        )
    note = validate.optional_text(note, "note")
    starts_text, ends_text = format_instant(start), format_instant(end)
    with store.transaction():
        lagoon = lagoons.require_open_lagoon(store, lagoon_code)
        if lagoon["status"] != "operating":
            raise errors.ConflictError(
                f"tidal lagoon {lagoon_code} is {lagoon['status']};"
                " generation cycles need it operating",
                code="tlag_lagoon_not_operating",
            )
        for label, level in (
            ("start_level", start_level_milli_m),
            ("end_level", end_level_milli_m),
        ):
            if not (
                int(lagoon["min_level_milli_m"]) <= level <= int(lagoon["max_level_milli_m"])
            ):
                raise errors.ValidationError(
                    f"{label} {level} milli-m outside the lagoon level band"
                    f" {lagoon['min_level_milli_m']}..{lagoon['max_level_milli_m']}",
                    code="tlag_level_outside_band",
                )
        clash = store.fetch_one(
            "SELECT code FROM tlag_cycles WHERE lagoon_id = ?"
            " AND status <> 'void' AND starts_at < ? AND ends_at > ?"
            " ORDER BY code LIMIT 1",
            (lagoon["id"], ends_text, starts_text),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"cycle {clash['code']} already covers part of this window"
                f" on lagoon {lagoon_code}",
                code="tlag_cycle_overlap",
            )
        floor = int(lagoon["min_level_milli_m"])
        theoretical = lagoons.theoretical_wh(
            int(lagoon["basin_area_milli_km2"]),
            max(start_level_milli_m, end_level_milli_m) - floor,
            min(start_level_milli_m, end_level_milli_m) - floor,
        )
        _energy_guard(store, lagoon, predicted_wh, theoretical, seconds, "predicted")
        return entity.create_row(
            store,
            actor,
            table="tlag_cycles",
            label="lagoon cycle",
            values={
                "code": code,
                "lagoon_id": lagoon["id"],
                "mode": mode,
                "starts_at": starts_text,
                "ends_at": ends_text,
                "start_level_milli_m": start_level_milli_m,
                "end_level_milli_m": end_level_milli_m,
                "predicted_wh": predicted_wh,
                "actual_wh": None,
                "status": "open",
                "created_by": actor,
                "closed_by": None,
                "closed_on": None,
                "note": note,
            },
            audit_action="tlagcycle.add",
            entity="tlag_cycle",
            detail=f"{mode} cycle on {lagoon_code} predicted {predicted_wh} Wh",
            present_row=lambda s, c: get_cycle(s, c),
        )


def set_cycle_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    actual_wh: int | None = None,
) -> Payload:
    target = validate.require_choice(status, CYCLE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = cycle_row(store, code)
        entity.check_transition("lagoon cycle", code, str(row["status"]), target, CYCLE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "closed":
            entity.second_person(
                row, "created_by", actor, "lagoon cycle", code, "opened", "close it"
            )
            if actual_wh is None:
                raise errors.ValidationError(
                    "closing a cycle needs its actual energy", code="tlag_actual_required"
                )
            require_non_negative(actual_wh, "actual")
            if day < str(row["starts_at"])[:10]:
                raise errors.ValidationError(
                    f"closed_on {day} precedes the cycle start {row['starts_at']}",
                    code="tlag_closed_before_start",
                )
            lagoon = lagoons.lagoon_row(store, str(row["lagoon_code"]))
            seconds = period_seconds(
                parse_instant(str(row["starts_at"])), parse_instant(str(row["ends_at"]))
            )
            _energy_guard(
                store, lagoon, actual_wh, theoretical_cycle_wh(row), seconds, "actual"
            )
            extra = {"actual_wh": actual_wh, "closed_by": actor, "closed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="tlag_cycles",
            label="lagoon cycle",
            row=row,
            target=target,
            transitions=CYCLE_TRANSITIONS,
            audit_action="tlagcycle.status",
            entity="tlag_cycle",
            extra=extra,
        )
        return get_cycle(store, code)
