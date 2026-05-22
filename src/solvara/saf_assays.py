"""SAF quality assays: does the stored fuel still meet spec?

An assay is one laboratory sample of one fuel batch -- one live
assay per batch, so retesting means voiding the old sample
first. It restates the measured specification (aromatics,
sulphur, freeze point, flash point, density, water, carbon
intensity) and derives the same certified / blend-only /
off-spec grade and blend eligibility the batch was graded with,
against the producing train's route cap, so fuel that has
picked up water or lost its freeze margin in storage grades
down on evidence, not on the production-day figures. The
result passes only on blend-eligible fuel. Verification is
second-person; a recorded assay may be voided, a verified one
is the record.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import saf_batches as batches
from solvara.render import Payload
from solvara.saf_trains import require_range
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

ASSAY_STATUSES = ("recorded", "verified", "void")
ASSAY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}

_SELECT = (
    "SELECT saf_assays.*, saf_batches.code AS batch_code,"
    " saf_batches.grade AS batch_grade,"
    " saf_trains.code AS train_code,"
    " saf_trains.route AS route,"
    " sites.code AS site_code"
    " FROM saf_assays"
    " JOIN saf_batches ON saf_batches.id = saf_assays.batch_id"
    " JOIN saf_trains ON saf_trains.id = saf_batches.train_id"
    " JOIN sites ON sites.id = saf_trains.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("batch", "batch_code"),
    ("train", "train_code"),
    ("site", "site_code"),
    "route",
    "batch_grade",
    "status",
    "sampled_on",
    "aromatics_bp",
    entity.bp_field("aromatics_percent", "aromatics_bp"),
    "sulphur_milli_ppm",
    "freeze_milli_c",
    entity.milli_field("freeze_c", "freeze_milli_c"),
    "flash_milli_c",
    entity.milli_field("flash_c", "flash_milli_c"),
    "density_milli_kg_m3",
    "water_bp",
    "carbon_intensity_milli_g_mj",
    "grade",
    "blend_bp",
    entity.bp_field("blend_percent", "blend_bp"),
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
assay_row = entity.row_lookup(_SELECT, "saf_assays", "SAF assay", "saf_assay_not_found")


def derive_assay_result(grade: str) -> str:
    """Pass only on blend-eligible fuel."""
    if validate.require_choice(grade, batches.GRADES, "grade") == "off_spec":
        return "fail"
    return "pass"


def grade_drift(batch_grade: str, assay_grade: str) -> int:
    """Grade steps the assay moved from production; + is worse."""
    return batches.grade_rank(assay_grade) - batches.grade_rank(batch_grade)


def present_assay(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["grade_drift"] = grade_drift(str(row["batch_grade"]), str(row["grade"]))
    presented["passed"] = row["result"] == "pass"
    presented["blend_eligible"] = int(row["blend_bp"]) > 0
    return presented


get_assay = entity.derived_presenter(assay_row, present_assay)
list_assays = entity.presenting_lister(
    "list_assays",
    _SELECT,
    _SPEC,
    "saf_assays.sampled_on, saf_assays.code",
    (
        ("batch_code", "saf_batches.code", validate.optional_code),
        ("train_code", "saf_trains.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("grade", "saf_assays.grade", validate.choice_filter(batches.GRADES, "grade")),
        ("result", "saf_assays.result", validate.choice_filter(batches.RESULTS, "result")),
        (
            "status",
            "saf_assays.status",
            validate.choice_filter(ASSAY_STATUSES, "status"),
        ),
    ),
    get_assay,
)


def add_assay(
    store: Store,
    actor: str,
    *,
    code: str,
    batch_code: str,
    sampled_on: str,
    aromatics_bp: int,
    sulphur_milli_ppm: int,
    freeze_milli_c: int,
    flash_milli_c: int,
    density_milli_kg_m3: int,
    water_bp: int,
    carbon_intensity_milli_g_mj: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    sampled = parse_day(sampled_on, "sampled_on").isoformat()
    require_range("aromatics_bp", aromatics_bp, 0, 10_000)
    require_range("sulphur_milli_ppm", sulphur_milli_ppm, 0, 10_000_000)
    require_range("freeze_milli_c", freeze_milli_c, -100_000, 0)
    require_range("flash_milli_c", flash_milli_c, 0, 200_000)
    require_range("density_milli_kg_m3", density_milli_kg_m3, 500_000, 1_000_000)
    require_range("water_bp", water_bp, 0, 10_000)
    require_range("carbon_intensity_milli_g_mj", carbon_intensity_milli_g_mj, 0, 200_000)
    note = validate.optional_text(note, "note")
    with store.transaction():
        batch = batches.batch_row(store, batch_code)
        if batch["status"] == "void":
            raise errors.ConflictError(
                f"SAF batch {batch_code} is void",
                code="saf_assay_batch_void",
            )
        if sampled < str(batch["produced_on"]):
            raise errors.ValidationError(
                f"sampled_on {sampled} precedes batch {batch_code}'s"
                f" produced_on {batch['produced_on']}",
                code="saf_assay_before_batch",
            )
        clash = store.fetch_one(
            "SELECT code FROM saf_assays WHERE batch_id = ? AND status <> 'void'",
            (batch["id"],),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"batch {batch_code} already has live assay {clash['code']}",
                code="saf_assay_duplicate_batch",
            )
        grade = batches.derive_grade(
            aromatics_bp,
            sulphur_milli_ppm,
            freeze_milli_c,
            flash_milli_c,
            density_milli_kg_m3,
            water_bp,
            carbon_intensity_milli_g_mj,
        )
        return entity.create_row(
            store,
            actor,
            table="saf_assays",
            label="SAF assay",
            values={
                "code": code,
                "batch_id": batch["id"],
                "status": "recorded",
                "sampled_on": sampled,
                "aromatics_bp": aromatics_bp,
                "sulphur_milli_ppm": sulphur_milli_ppm,
                "freeze_milli_c": freeze_milli_c,
                "flash_milli_c": flash_milli_c,
                "density_milli_kg_m3": density_milli_kg_m3,
                "water_bp": water_bp,
                "carbon_intensity_milli_g_mj": carbon_intensity_milli_g_mj,
                "grade": grade,
                "blend_bp": batches.blend_eligible_bp(grade, str(batch["route"])),
                "result": derive_assay_result(grade),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="safassay.add",
            entity="saf_assay",
            detail=f"{batch_code} {grade}",
            present_row=lambda s, c: get_assay(s, c),
        )


def set_assay_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, ASSAY_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = assay_row(store, code)
        entity.check_transition("SAF assay", code, str(row["status"]), target, ASSAY_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "SAF assay", code, "recorded", "verify it"
            )
            if day < str(row["sampled_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes sampled_on {row['sampled_on']}",
                    code="saf_assay_verified_before_sampled",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="saf_assays",
            label="SAF assay",
            row=row,
            target=target,
            transitions=ASSAY_TRANSITIONS,
            audit_action="safassay.status",
            entity="saf_assay",
            extra=extra,
        )
        return get_assay(store, code)


def pass_share_bp(assays: list[Payload]) -> int | None:
    """Share of listed assays that passed, in bp."""
    passed = sum(1 for row in assays if row["result"] == "pass")
    return ratio_bp(passed, len(assays))
