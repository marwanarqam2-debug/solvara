"""Sorbent ageing assays: how much working capacity is left.

An ageing assay is one sorbent sample drawn from one contactor
after a stated number of completed cycles: its working capacity
against the fresh sorbent's, how much of the bed has attrited to
fines, how much has oxidised, and the pressure drop across the
bed. Retention is derived from the two capacities, never typed,
and the health grade is derived with it -- healthy, watch or
replace -- from retention, attrition and oxidation together, so
a sorbent holding capacity but shedding fines still grades by
its weakest figure. A sample taken past the contactor's design
cycle life grades replace whatever it measures: the bed has
outlived the life it was registered for. One live assay per
contactor per day. Verification is second-person; a recorded
assay may be voided, a verified one is the record.

Distinct from CCUS solvent stocks (``ccus_solvent_stocks``:
liquid solvent inventory and make-up moves at a point-source
absorber) and from second-life battery grading: this sorbent
never leaves its bed, and the question is when the bed itself
must be re-sorbented.
"""

from __future__ import annotations

from solvara import dac_contactors as contactors
from solvara import entity, errors, validate
from solvara.dac_contactors import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

AGEING_STATUSES = ("recorded", "verified", "void")
AGEING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
HEALTHS = ("healthy", "watch", "replace")
# (health, min retention bp, max attrition bp, max oxidation bp).
HEALTH_THRESHOLDS: tuple[tuple[str, int, int, int], ...] = (
    ("healthy", 9_000, 500, 500),
    ("watch", 7_500, 1_500, 1_500),
)

_SELECT = (
    "SELECT dac_ageing_assays.*, dac_contactors.code AS contactor_code,"
    " dac_contactors.sorbent_kind AS sorbent_kind,"
    " dac_contactors.design_cycles AS design_cycles,"
    " sites.code AS site_code"
    " FROM dac_ageing_assays"
    " JOIN dac_contactors"
    "   ON dac_contactors.id = dac_ageing_assays.contactor_id"
    " JOIN sites ON sites.id = dac_contactors.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("contactor", "contactor_code"),
    ("site", "site_code"),
    "sorbent_kind",
    "status",
    "sampled_on",
    "cycles_completed",
    "design_cycles",
    "fresh_capacity_milli_mmol_g",
    "capacity_milli_mmol_g",
    "attrition_bp",
    "oxidation_bp",
    "pressure_drop_milli_bar",
    "retention_bp",
    entity.bp_field("retention_percent", "retention_bp"),
    "health",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
ageing_row = entity.row_lookup(_SELECT, "dac_ageing_assays", "ageing assay", "dac_ageing_not_found")


def retention_bp(capacity_milli_mmol_g: int, fresh_capacity_milli_mmol_g: int) -> int | None:
    """Working capacity as bp of fresh capacity."""
    return ratio_bp(capacity_milli_mmol_g, fresh_capacity_milli_mmol_g)


def derive_health(
    retention: int,
    attrition_bp: int,
    oxidation_bp: int,
    *,
    cycles_completed: int = 0,
    design_cycles: int | None = None,
) -> str:
    """Healthy / watch / replace from the measured sample.

    Every threshold of a grade must hold, and a sample past the
    design cycle life is replace regardless of measurement.
    """
    if design_cycles is not None and cycles_completed > design_cycles:
        return "replace"
    for health, min_retention, max_attrition, max_oxidation in HEALTH_THRESHOLDS:
        if (
            retention >= min_retention
            and attrition_bp <= max_attrition
            and oxidation_bp <= max_oxidation
        ):
            return health
    return "replace"


def health_rank(health: str) -> int:
    """Ordinal rank of a health grade, healthy best."""
    return HEALTHS.index(validate.require_choice(health, HEALTHS, "health"))


def present_ageing(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    cycles = int(row["cycles_completed"])
    design = int(row["design_cycles"])
    presented["life_used_bp"] = ratio_bp(cycles, design)
    presented["remaining_cycles"] = max(design - cycles, 0)
    presented["capacity_loss_bp"] = 10_000 - int(row["retention_bp"])
    return presented


get_ageing = entity.derived_presenter(ageing_row, present_ageing)
list_ageing = entity.presenting_lister(
    "list_ageing",
    _SELECT,
    _SPEC,
    "dac_ageing_assays.sampled_on, dac_ageing_assays.code",
    (
        ("contactor_code", "dac_contactors.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "health",
            "dac_ageing_assays.health",
            validate.choice_filter(HEALTHS, "health"),
        ),
        (
            "status",
            "dac_ageing_assays.status",
            validate.choice_filter(AGEING_STATUSES, "status"),
        ),
    ),
    get_ageing,
)


def add_ageing(
    store: Store,
    actor: str,
    *,
    code: str,
    contactor_code: str,
    sampled_on: str,
    cycles_completed: int,
    fresh_capacity_milli_mmol_g: int,
    capacity_milli_mmol_g: int,
    attrition_bp: int,
    oxidation_bp: int,
    pressure_drop_milli_bar: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    sampled = parse_day(sampled_on, "sampled_on").isoformat()
    require_range("cycles_completed", cycles_completed, 0, 2_000_000)
    require_range("fresh_capacity_milli_mmol_g", fresh_capacity_milli_mmol_g, 100, 10_000)
    require_range("capacity_milli_mmol_g", capacity_milli_mmol_g, 0, 10_000)
    require_range("attrition_bp", attrition_bp, 0, 10_000)
    require_range("oxidation_bp", oxidation_bp, 0, 10_000)
    require_range("pressure_drop_milli_bar", pressure_drop_milli_bar, 0, 1_000)
    if capacity_milli_mmol_g > fresh_capacity_milli_mmol_g:
        raise errors.ValidationError(
            "capacity_milli_mmol_g exceeds fresh capacity; aged"
            " sorbent does not gain working capacity",
            code="dac_capacity_above_fresh",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        contactor = contactors.require_open_contactor(store, contactor_code)
        if sampled < str(contactor["commissioned_on"]):
            raise errors.ValidationError(
                f"sampled_on {sampled} precedes contactor"
                f" {contactor_code}'s commissioned_on"
                f" {contactor['commissioned_on']}",
                code="dac_ageing_before_contactor",
            )
        clash = store.fetch_one(
            "SELECT code FROM dac_ageing_assays WHERE contactor_id = ?"
            " AND sampled_on = ? AND status <> 'void'",
            (contactor["id"], sampled),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"contactor {contactor_code} already has live ageing"
                f" assay {clash['code']} on {sampled}",
                code="dac_ageing_duplicate_day",
            )
        retention = retention_bp(capacity_milli_mmol_g, fresh_capacity_milli_mmol_g)
        if retention is None:  # fresh capacity is positive by range
            raise errors.ValidationError(
                "fresh capacity must be positive", code="dac_fresh_capacity_invalid"
            )
        health = derive_health(
            retention,
            attrition_bp,
            oxidation_bp,
            cycles_completed=cycles_completed,
            design_cycles=int(contactor["design_cycles"]),
        )
        return entity.create_row(
            store,
            actor,
            table="dac_ageing_assays",
            label="ageing assay",
            values={
                "code": code,
                "contactor_id": contactor["id"],
                "status": "recorded",
                "sampled_on": sampled,
                "cycles_completed": cycles_completed,
                "fresh_capacity_milli_mmol_g": fresh_capacity_milli_mmol_g,
                "capacity_milli_mmol_g": capacity_milli_mmol_g,
                "attrition_bp": attrition_bp,
                "oxidation_bp": oxidation_bp,
                "pressure_drop_milli_bar": pressure_drop_milli_bar,
                "retention_bp": retention,
                "health": health,
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="dacageing.add",
            entity="dac_ageing_assay",
            detail=f"{contactor_code} {health} retention {retention}bp",
            present_row=lambda s, c: get_ageing(s, c),
        )


def set_ageing_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, AGEING_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = ageing_row(store, code)
        entity.check_transition(
            "ageing assay",
            code,
            str(row["status"]),
            target,
            AGEING_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "ageing assay",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["sampled_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes sampled_on {row['sampled_on']}",
                    code="dac_ageing_verified_before_sampled",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="dac_ageing_assays",
            label="ageing assay",
            row=row,
            target=target,
            transitions=AGEING_TRANSITIONS,
            audit_action="dacageing.status",
            entity="dac_ageing_assay",
            extra=extra,
        )
        return get_ageing(store, code)


def healthy_share_bp(assays: list[Payload]) -> int | None:
    """Share of listed assays grading healthy, in bp."""
    healthy = sum(1 for row in assays if row["health"] == "healthy")
    return ratio_bp(healthy, len(assays))
