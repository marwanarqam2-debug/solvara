"""Regeneration cycles: releasing what the sorbent adsorbed.

A regeneration record is one completed cycle on one active
contactor: the mode (which must agree with the mode the bed was
built for), duration, peak temperature, absolute pressure,
steam and energy consumed, and the carbon dioxide adsorbed in
the preceding adsorption step against the amount actually
released. Recovery is derived from those two masses, never
typed, and the pass/fail result is derived with it: a cycle
passes when it releases at least nine tenths of what it
adsorbed without spending more than the mode's specific-energy
ceiling per kilogram released. The mode also fixes the physical
envelope -- vacuum modes (VSA, TVSA) run below atmospheric
pressure, thermal and steam modes at or above it; steam is
consumed exactly by steam mode and no other; each mode has a
peak-temperature band, and no cycle may exceed the contactor's
own sorbent ceiling. Adsorbed mass is capped by working
capacity: a bed cannot adsorb more per cycle than a fixed
fraction of its sorbent mass. One live cycle reference per
contactor. Verification is second-person; a recorded cycle may
be voided, a verified one is the record.

Distinct from CCUS capture records (``ccus_capture_records``:
period capture totals from a point-source absorber): this is
one sorbent cycle, judged on recovery and specific energy.
"""

from __future__ import annotations

from solvara import dac_contactors as contactors
from solvara import entity, errors, validate
from solvara.dac_contactors import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp

REGEN_STATUSES = ("recorded", "verified", "void")
REGEN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
RESULTS = ("pass", "fail")
# Peak-temperature band per mode, milli-C, inclusive. VSA barely
# warms the bed; TVSA and steam sit near the boiling point of
# water; TSA may run hotter on a tolerant sorbent.
MODE_TEMP_BAND_MILLI_C = {
    "vsa": (0, 60_000),
    "tvsa": (60_000, 140_000),
    "tsa": (80_000, 300_000),
    "steam": (90_000, 180_000),
}
# Specific-energy ceiling per mode, milli-kWh per kg released.
MODE_MAX_SPECIFIC_MILLI_KWH_KG = {
    "vsa": 1_500,
    "tvsa": 2_500,
    "tsa": 3_000,
    "steam": 3_500,
}
MIN_RECOVERY_BP = 9_000
# Working-capacity cap: at most 0.3 kg adsorbed per kg sorbent
# in one cycle, in milli-kg per kg.
MAX_WORKING_MILLI_KG_PER_KG = 300

_SELECT = (
    "SELECT dac_regenerations.*, dac_contactors.code AS contactor_code,"
    " dac_contactors.sorbent_kind AS sorbent_kind,"
    " dac_contactors.sorbent_mass_kg AS sorbent_mass_kg,"
    " sites.code AS site_code"
    " FROM dac_regenerations"
    " JOIN dac_contactors"
    "   ON dac_contactors.id = dac_regenerations.contactor_id"
    " JOIN sites ON sites.id = dac_contactors.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("contactor", "contactor_code"),
    ("site", "site_code"),
    "sorbent_kind",
    "cycle_ref",
    "status",
    "regenerated_on",
    "mode",
    "duration_minutes",
    "peak_temp_milli_c",
    entity.milli_field("peak_temp_c", "peak_temp_milli_c"),
    "pressure_milli_bar",
    "steam_kg_milli",
    "energy_kwh_milli",
    "adsorbed_co2_kg_milli",
    "released_co2_kg_milli",
    "recovery_bp",
    entity.bp_field("recovery_percent", "recovery_bp"),
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
regeneration_row = entity.row_lookup(
    _SELECT, "dac_regenerations", "regeneration cycle", "dac_regeneration_not_found"
)


def recovery_bp(released_co2_kg_milli: int, adsorbed_co2_kg_milli: int) -> int | None:
    """Released share of adsorbed carbon dioxide, in bp."""
    return ratio_bp(released_co2_kg_milli, adsorbed_co2_kg_milli)


def specific_energy_milli_kwh_kg(energy_kwh_milli: int, released_co2_kg_milli: int) -> int | None:
    """Energy per kilogram released, milli-kWh/kg; None if none."""
    if released_co2_kg_milli == 0:
        return None
    return half_up_div(energy_kwh_milli * 1_000, released_co2_kg_milli)


def mode_temp_band_milli_c(mode: str) -> tuple[int, int]:
    """Inclusive peak-temperature band a mode may run in."""
    return MODE_TEMP_BAND_MILLI_C[validate.require_choice(mode, contactors.REGEN_MODES, "mode")]


def derive_result(mode: str, recovery: int, specific_milli_kwh_kg: int | None) -> str:
    """Pass/fail from recovery and specific energy for the mode.

    Exactly at either boundary passes: the ceiling is the edge
    of the efficient envelope, not beyond it. A cycle that
    released nothing has no specific energy and cannot pass.
    """
    ceiling = MODE_MAX_SPECIFIC_MILLI_KWH_KG[
        validate.require_choice(mode, contactors.REGEN_MODES, "mode")
    ]
    if recovery < MIN_RECOVERY_BP:
        return "fail"
    if specific_milli_kwh_kg is None or specific_milli_kwh_kg > ceiling:
        return "fail"
    return "pass"


def present_regeneration(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    specific = specific_energy_milli_kwh_kg(
        int(row["energy_kwh_milli"]), int(row["released_co2_kg_milli"])
    )
    presented["specific_energy_milli_kwh_kg"] = specific
    presented["working_milli_kg_per_kg"] = half_up_div(
        int(row["adsorbed_co2_kg_milli"]), int(row["sorbent_mass_kg"])
    )
    presented["passed"] = row["result"] == "pass"
    presented["retained_co2_kg_milli"] = int(row["adsorbed_co2_kg_milli"]) - int(
        row["released_co2_kg_milli"]
    )
    return presented


get_regeneration = entity.derived_presenter(regeneration_row, present_regeneration)
list_regenerations = entity.presenting_lister(
    "list_regenerations",
    _SELECT,
    _SPEC,
    "dac_regenerations.regenerated_on, dac_regenerations.code",
    (
        ("contactor_code", "dac_contactors.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "mode",
            "dac_regenerations.mode",
            validate.choice_filter(contactors.REGEN_MODES, "mode"),
        ),
        (
            "result",
            "dac_regenerations.result",
            validate.choice_filter(RESULTS, "result"),
        ),
        (
            "status",
            "dac_regenerations.status",
            validate.choice_filter(REGEN_STATUSES, "status"),
        ),
    ),
    get_regeneration,
)


def add_regeneration(
    store: Store,
    actor: str,
    *,
    code: str,
    contactor_code: str,
    cycle_ref: str,
    regenerated_on: str,
    mode: str,
    duration_minutes: int,
    peak_temp_milli_c: int,
    pressure_milli_bar: int,
    steam_kg_milli: int,
    energy_kwh_milli: int,
    adsorbed_co2_kg_milli: int,
    released_co2_kg_milli: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    mode = validate.require_choice(mode, contactors.REGEN_MODES, "mode")
    cycle_ref = validate.require_code(cycle_ref, "cycle_ref")
    regenerated = parse_day(regenerated_on, "regenerated_on").isoformat()
    require_range("duration_minutes", duration_minutes, 1, 1_440)
    require_range("peak_temp_milli_c", peak_temp_milli_c, 0, 300_000)
    require_range("pressure_milli_bar", pressure_milli_bar, 10, 2_000)
    require_range("steam_kg_milli", steam_kg_milli, 0, 100_000_000)
    require_range("energy_kwh_milli", energy_kwh_milli, 0, 1_000_000_000)
    require_range("adsorbed_co2_kg_milli", adsorbed_co2_kg_milli, 1, 1_000_000_000)
    require_range("released_co2_kg_milli", released_co2_kg_milli, 0, 1_000_000_000)
    if released_co2_kg_milli > adsorbed_co2_kg_milli:
        raise errors.ValidationError(
            "released_co2_kg_milli exceeds adsorbed_co2_kg_milli",
            code="dac_released_above_adsorbed",
        )
    if (mode == "steam") != (steam_kg_milli > 0):
        raise errors.ValidationError(
            "steam is consumed exactly by steam mode",
            code="dac_steam_mode_mismatch",
        )
    if mode in ("vsa", "tvsa") and pressure_milli_bar >= 1_000:
        raise errors.ValidationError(
            f"{mode} regeneration runs under vacuum, below 1000 milli-bar",
            code="dac_pressure_mode_mismatch",
        )
    if mode in ("tsa", "steam") and pressure_milli_bar < 1_000:
        raise errors.ValidationError(
            f"{mode} regeneration runs at or above 1000 milli-bar",
            code="dac_pressure_mode_mismatch",
        )
    low, high = MODE_TEMP_BAND_MILLI_C[mode]
    if not low <= peak_temp_milli_c <= high:
        raise errors.ValidationError(
            f"peak_temp_milli_c {peak_temp_milli_c} is outside the" f" {mode} band {low} to {high}",
            code="dac_temp_mode_mismatch",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        contactor = contactors.require_active_contactor(store, contactor_code)
        if mode != str(contactor["regen_mode"]):
            raise errors.ValidationError(
                f"contactor {contactor_code} was built for"
                f" {contactor['regen_mode']} regeneration, not {mode}",
                code="dac_mode_contactor_mismatch",
            )
        if regenerated < str(contactor["commissioned_on"]):
            raise errors.ValidationError(
                f"regenerated_on {regenerated} precedes contactor"
                f" {contactor_code}'s commissioned_on"
                f" {contactor['commissioned_on']}",
                code="dac_regeneration_before_contactor",
            )
        if peak_temp_milli_c > int(contactor["max_regen_temp_milli_c"]):
            raise errors.ValidationError(
                f"peak_temp_milli_c {peak_temp_milli_c} exceeds contactor"
                f" {contactor_code}'s ceiling"
                f" {contactor['max_regen_temp_milli_c']}",
                code="dac_temp_above_contactor",
            )
        working = half_up_div(adsorbed_co2_kg_milli, int(contactor["sorbent_mass_kg"]))
        if adsorbed_co2_kg_milli > MAX_WORKING_MILLI_KG_PER_KG * int(contactor["sorbent_mass_kg"]):
            raise errors.ValidationError(
                f"adsorbed mass is {working} milli-kg per kg sorbent,"
                f" above the {MAX_WORKING_MILLI_KG_PER_KG} working cap",
                code="dac_adsorbed_above_working_capacity",
            )
        clash = store.fetch_one(
            "SELECT code FROM dac_regenerations WHERE contactor_id = ?"
            " AND cycle_ref = ? AND status <> 'void'",
            (contactor["id"], cycle_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"contactor {contactor_code} already has live cycle"
                f" {clash['code']} for {cycle_ref}",
                code="dac_regeneration_duplicate_cycle",
            )
        recovery = recovery_bp(released_co2_kg_milli, adsorbed_co2_kg_milli)
        if recovery is None:  # adsorbed is positive by range
            raise errors.ValidationError(
                "adsorbed mass must be positive", code="dac_adsorbed_invalid"
            )
        result = derive_result(
            mode,
            recovery,
            specific_energy_milli_kwh_kg(energy_kwh_milli, released_co2_kg_milli),
        )
        return entity.create_row(
            store,
            actor,
            table="dac_regenerations",
            label="regeneration cycle",
            values={
                "code": code,
                "contactor_id": contactor["id"],
                "cycle_ref": cycle_ref,
                "status": "recorded",
                "regenerated_on": regenerated,
                "mode": mode,
                "duration_minutes": duration_minutes,
                "peak_temp_milli_c": peak_temp_milli_c,
                "pressure_milli_bar": pressure_milli_bar,
                "steam_kg_milli": steam_kg_milli,
                "energy_kwh_milli": energy_kwh_milli,
                "adsorbed_co2_kg_milli": adsorbed_co2_kg_milli,
                "released_co2_kg_milli": released_co2_kg_milli,
                "recovery_bp": recovery,
                "result": result,
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="dacregen.add",
            entity="dac_regeneration",
            detail=f"{contactor_code} {cycle_ref} {mode} {result}",
            present_row=lambda s, c: get_regeneration(s, c),
        )


def set_regeneration_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, REGEN_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = regeneration_row(store, code)
        entity.check_transition(
            "regeneration cycle",
            code,
            str(row["status"]),
            target,
            REGEN_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "regeneration cycle",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["regenerated_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes regenerated_on" f" {row['regenerated_on']}",
                    code="dac_regeneration_verified_before_regenerated",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="dac_regenerations",
            label="regeneration cycle",
            row=row,
            target=target,
            transitions=REGEN_TRANSITIONS,
            audit_action="dacregen.status",
            entity="dac_regeneration",
            extra=extra,
        )
        return get_regeneration(store, code)


def pass_share_bp(cycles: list[Payload]) -> int | None:
    """Share of listed cycles that passed, in bp."""
    passed = sum(1 for row in cycles if row["result"] == "pass")
    return ratio_bp(passed, len(cycles))
