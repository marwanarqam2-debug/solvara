"""Product purity assays: is the released gas fit to hand over?

A purity assay is one sample of the carbon dioxide product from
one contactor, optionally tied to the regeneration cycle that
produced it (a cycle yields one live assay; a standalone sample
is one per contactor per day). The sample is stated as carbon
dioxide, oxygen, nitrogen and moisture in basis points; the
remainder -- argon, hydrocarbons, everything unlisted -- is
derived so the composition always sums to the whole. The grade
is derived against fixed thresholds, never typed: storage grade
needs at least 99% carbon dioxide with oxygen and moisture each
tightly capped, industrial grade a looser band, anything else
reject. The pass/fail result is derived separately against the
contactor's own registered purity floor plus the oxygen and
moisture caps, so a bed sold as meeting a stricter floor fails
on gas another bed would pass. Verification is second-person;
a recorded assay may be voided, a verified one is the record.

Distinct from CCUS monitoring readings (``ccus_monitoring``:
subsurface pressure and plume surveillance at a storage site)
and from hydrogen purity (``h2net``: pipeline gas quality):
this is the product stream leaving a DAC contactor, before any
transport or storage exists to monitor.
"""

from __future__ import annotations

from solvara import dac_contactors as contactors
from solvara import dac_regenerations as regenerations
from solvara import entity, errors, validate
from solvara.dac_contactors import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

PURITY_STATUSES = ("recorded", "verified", "void")
PURITY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
GRADES = ("storage", "industrial", "reject")
RESULTS = ("pass", "fail")
# (grade, min CO2 bp, max oxygen bp, max moisture bp), best first.
GRADE_THRESHOLDS: tuple[tuple[str, int, int, int], ...] = (
    ("storage", 9_900, 50, 25),
    ("industrial", 9_500, 200, 100),
)
# Result caps beside the contactor's own CO2 floor.
MAX_OXYGEN_BP = 100
MAX_MOISTURE_BP = 50

_SELECT = (
    "SELECT dac_purity_assays.*, dac_contactors.code AS contactor_code,"
    " dac_contactors.min_purity_bp AS min_purity_bp,"
    " dac_regenerations.code AS regeneration_code,"
    " sites.code AS site_code"
    " FROM dac_purity_assays"
    " JOIN dac_contactors"
    "   ON dac_contactors.id = dac_purity_assays.contactor_id"
    " LEFT JOIN dac_regenerations"
    "   ON dac_regenerations.id = dac_purity_assays.regeneration_id"
    " JOIN sites ON sites.id = dac_contactors.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("contactor", "contactor_code"),
    ("regeneration", "regeneration_code"),
    ("site", "site_code"),
    "status",
    "sampled_on",
    "co2_bp",
    entity.bp_field("co2_percent", "co2_bp"),
    "oxygen_bp",
    "nitrogen_bp",
    "moisture_bp",
    "other_bp",
    "min_purity_bp",
    "grade",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
purity_row = entity.row_lookup(_SELECT, "dac_purity_assays", "purity assay", "dac_purity_not_found")


def other_bp(co2_bp: int, oxygen_bp: int, nitrogen_bp: int, moisture_bp: int) -> int:
    """Unlisted remainder of the composition, in bp."""
    return 10_000 - co2_bp - oxygen_bp - nitrogen_bp - moisture_bp


def derive_grade(co2_bp: int, oxygen_bp: int, moisture_bp: int) -> str:
    """Storage / industrial / reject from the measured gas.

    Every threshold of a grade must hold; gas strong on carbon
    dioxide but wet grades by its weakest figure.
    """
    for grade, min_co2, max_oxygen, max_moisture in GRADE_THRESHOLDS:
        if co2_bp >= min_co2 and oxygen_bp <= max_oxygen and moisture_bp <= max_moisture:
            return grade
    return "reject"


def derive_result(co2_bp: int, oxygen_bp: int, moisture_bp: int, min_purity_bp: int) -> str:
    """Pass/fail against the contactor floor and impurity caps."""
    if co2_bp < min_purity_bp:
        return "fail"
    if oxygen_bp > MAX_OXYGEN_BP or moisture_bp > MAX_MOISTURE_BP:
        return "fail"
    return "pass"


def grade_rank(grade: str) -> int:
    """Ordinal rank of a grade, storage best; for ordering."""
    return GRADES.index(validate.require_choice(grade, GRADES, "grade"))


def present_purity(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["impurity_bp"] = 10_000 - int(row["co2_bp"])
    presented["margin_bp"] = int(row["co2_bp"]) - int(row["min_purity_bp"])
    presented["passed"] = row["result"] == "pass"
    return presented


get_purity = entity.derived_presenter(purity_row, present_purity)
list_purity = entity.presenting_lister(
    "list_purity",
    _SELECT,
    _SPEC,
    "dac_purity_assays.sampled_on, dac_purity_assays.code",
    (
        ("contactor_code", "dac_contactors.code", validate.optional_code),
        ("regeneration_code", "dac_regenerations.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "grade",
            "dac_purity_assays.grade",
            validate.choice_filter(GRADES, "grade"),
        ),
        (
            "result",
            "dac_purity_assays.result",
            validate.choice_filter(RESULTS, "result"),
        ),
        (
            "status",
            "dac_purity_assays.status",
            validate.choice_filter(PURITY_STATUSES, "status"),
        ),
    ),
    get_purity,
)


def add_purity(
    store: Store,
    actor: str,
    *,
    code: str,
    contactor_code: str,
    regeneration_code: str | None = None,
    sampled_on: str,
    co2_bp: int,
    oxygen_bp: int,
    nitrogen_bp: int,
    moisture_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    sampled = parse_day(sampled_on, "sampled_on").isoformat()
    require_range("co2_bp", co2_bp, 0, 10_000)
    require_range("oxygen_bp", oxygen_bp, 0, 10_000)
    require_range("nitrogen_bp", nitrogen_bp, 0, 10_000)
    require_range("moisture_bp", moisture_bp, 0, 10_000)
    remainder = other_bp(co2_bp, oxygen_bp, nitrogen_bp, moisture_bp)
    if remainder < 0:
        raise errors.ValidationError(
            "composition exceeds 10000 bp before the remainder",
            code="dac_purity_composition_over",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        contactor = contactors.require_open_contactor(store, contactor_code)
        regeneration = None
        if regeneration_code is not None:
            regeneration = regenerations.regeneration_row(store, regeneration_code)
            if regeneration["status"] == "void":
                raise errors.ConflictError(
                    f"regeneration cycle {regeneration_code} is void",
                    code="dac_purity_regeneration_void",
                )
            if int(regeneration["contactor_id"]) != int(contactor["id"]):
                raise errors.ValidationError(
                    f"regeneration cycle {regeneration_code} belongs to"
                    f" contactor {regeneration['contactor_code']}, not"
                    f" {contactor_code}",
                    code="dac_purity_regeneration_mismatch",
                )
            if sampled < str(regeneration["regenerated_on"]):
                raise errors.ValidationError(
                    f"sampled_on {sampled} precedes regeneration"
                    f" {regeneration_code}'s regenerated_on"
                    f" {regeneration['regenerated_on']}",
                    code="dac_purity_before_regeneration",
                )
            clash = store.fetch_one(
                "SELECT code FROM dac_purity_assays"
                " WHERE regeneration_id = ? AND status <> 'void'",
                (regeneration["id"],),
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"regeneration cycle {regeneration_code} already has"
                    f" live purity assay {clash['code']}",
                    code="dac_purity_duplicate_regeneration",
                )
        else:
            clash = store.fetch_one(
                "SELECT code FROM dac_purity_assays"
                " WHERE contactor_id = ? AND sampled_on = ?"
                " AND regeneration_id IS NULL AND status <> 'void'",
                (contactor["id"], sampled),
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"contactor {contactor_code} already has live"
                    f" standalone purity assay {clash['code']} on {sampled}",
                    code="dac_purity_duplicate_day",
                )
        if sampled < str(contactor["commissioned_on"]):
            raise errors.ValidationError(
                f"sampled_on {sampled} precedes contactor"
                f" {contactor_code}'s commissioned_on"
                f" {contactor['commissioned_on']}",
                code="dac_purity_before_contactor",
            )
        grade = derive_grade(co2_bp, oxygen_bp, moisture_bp)
        result = derive_result(co2_bp, oxygen_bp, moisture_bp, int(contactor["min_purity_bp"]))
        return entity.create_row(
            store,
            actor,
            table="dac_purity_assays",
            label="purity assay",
            values={
                "code": code,
                "contactor_id": contactor["id"],
                "regeneration_id": regeneration["id"] if regeneration else None,
                "status": "recorded",
                "sampled_on": sampled,
                "co2_bp": co2_bp,
                "oxygen_bp": oxygen_bp,
                "nitrogen_bp": nitrogen_bp,
                "moisture_bp": moisture_bp,
                "other_bp": remainder,
                "grade": grade,
                "result": result,
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="dacpurity.add",
            entity="dac_purity_assay",
            detail=f"{contactor_code} {grade} {result}",
            present_row=lambda s, c: get_purity(s, c),
        )


def set_purity_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, PURITY_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = purity_row(store, code)
        entity.check_transition(
            "purity assay",
            code,
            str(row["status"]),
            target,
            PURITY_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "purity assay",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["sampled_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes sampled_on {row['sampled_on']}",
                    code="dac_purity_verified_before_sampled",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="dac_purity_assays",
            label="purity assay",
            row=row,
            target=target,
            transitions=PURITY_TRANSITIONS,
            audit_action="dacpurity.status",
            entity="dac_purity_assay",
            extra=extra,
        )
        return get_purity(store, code)


def pass_share_bp(assays: list[Payload]) -> int | None:
    """Share of listed assays that passed, in bp."""
    passed = sum(1 for row in assays if row["result"] == "pass")
    return ratio_bp(passed, len(assays))
