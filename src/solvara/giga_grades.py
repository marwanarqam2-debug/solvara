"""Batch grading: the factory's first verdict on new cells.

A grade record is one batch of cells formed on one channel and
aged on one rack of the same site, measured after ageing: how
many cells, how long they rested, mean capacity against the
channel's nominal, capacity spread across the batch,
self-discharge over the rest and internal resistance. The
A/B/C/reject grade is derived from those four figures against
fixed thresholds, never typed, so a batch cannot be talked into
a better grade than it measured. The batch must fit the channel
slots and the rack capacity, must have rested at least the
rack's minimum ageing hours, and its mean capacity must be
plausible against nominal -- a mean far above nominal is a
measurement or registration error, not a good batch. One live
batch reference per channel. Verification is second-person; a
recorded batch may be voided, a verified one is the record.

Distinct from second-life grading (``secondlife_*``: state of
health grading of packs that have already lived a first life,
for repurposing) and from PV module quality (``pvm_quality``:
flash-test bins for photovoltaic modules): this grade decides
whether new cells go to pack build, to a lower bin, or to scrap.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import giga_channels as channels
from solvara import giga_racks as racks
from solvara.giga_channels import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

GRADE_STATUSES = ("recorded", "verified", "void")
GRADE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
GRADES = ("A", "B", "C", "reject")
# (grade, min capacity bp of nominal, max spread bp,
#  max self-discharge bp, max internal resistance micro-ohm)
GRADE_THRESHOLDS: tuple[tuple[str, int, int, int, int], ...] = (
    ("A", 9_800, 200, 300, 30_000),
    ("B", 9_500, 400, 600, 60_000),
    ("C", 9_000, 800, 1_200, 120_000),
)
# Mean capacity outside this band of nominal is not a gradeable
# batch: it is a measurement or registration error.
MIN_CAPACITY_BP = 5_000
MAX_CAPACITY_BP = 12_000

_SELECT = (
    "SELECT giga_grades.*, giga_channels.code AS channel_code,"
    " giga_channels.chemistry AS chemistry,"
    " giga_channels.nominal_capacity_milli_ah"
    "   AS nominal_capacity_milli_ah,"
    " giga_channels.slot_count AS channel_slot_count,"
    " giga_racks.code AS rack_code,"
    " giga_racks.kind AS rack_kind,"
    " sites.code AS site_code"
    " FROM giga_grades"
    " JOIN giga_channels ON giga_channels.id = giga_grades.channel_id"
    " JOIN giga_racks ON giga_racks.id = giga_grades.rack_id"
    " JOIN sites ON sites.id = giga_channels.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("channel", "channel_code"),
    ("rack", "rack_code"),
    ("site", "site_code"),
    "chemistry",
    "rack_kind",
    "batch_ref",
    "status",
    "formed_on",
    "graded_on",
    "cells_count",
    "aged_hours",
    "mean_capacity_milli_ah",
    entity.milli_field("mean_capacity_ah", "mean_capacity_milli_ah"),
    "nominal_capacity_milli_ah",
    "capacity_spread_bp",
    "self_discharge_bp",
    "ir_micro_ohm",
    "grade",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
grade_row = entity.row_lookup(_SELECT, "giga_grades", "batch grade", "giga_grade_not_found")


def capacity_bp(mean_capacity_milli_ah: int, nominal_capacity_milli_ah: int) -> int | None:
    """Mean capacity as basis points of the channel nominal."""
    return ratio_bp(mean_capacity_milli_ah, nominal_capacity_milli_ah)


def derive_grade(
    capacity_ratio_bp: int,
    capacity_spread_bp: int,
    self_discharge_bp: int,
    ir_micro_ohm: int,
) -> str:
    """A/B/C/reject from the four measured figures, best first.

    Every threshold of a grade must hold; a batch strong on
    capacity but wide on spread grades by its weakest figure.
    """
    for grade, min_capacity, max_spread, max_discharge, max_ir in GRADE_THRESHOLDS:
        if (
            capacity_ratio_bp >= min_capacity
            and capacity_spread_bp <= max_spread
            and self_discharge_bp <= max_discharge
            and ir_micro_ohm <= max_ir
        ):
            return grade
    return "reject"


def grade_rank(grade: str) -> int:
    """Ordinal rank of a grade, A best; for ordering and means."""
    return GRADES.index(validate.require_choice(grade, GRADES, "grade"))


def present_grade(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    ratio = capacity_bp(
        int(row["mean_capacity_milli_ah"]),
        int(row["nominal_capacity_milli_ah"]),
    )
    presented["capacity_bp"] = ratio
    presented["prime"] = row["grade"] in ("A", "B")
    presented["slot_use_bp"] = ratio_bp(
        int(row["cells_count"]), int(row["channel_slot_count"])
    )
    presented["rest_days"] = int(row["aged_hours"]) // 24
    return presented


get_grade = entity.derived_presenter(grade_row, present_grade)
list_grades = entity.presenting_lister(
    "list_grades",
    _SELECT,
    _SPEC,
    "giga_grades.graded_on, giga_grades.code",
    (
        ("channel_code", "giga_channels.code", validate.optional_code),
        ("rack_code", "giga_racks.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "grade",
            "giga_grades.grade",
            validate.choice_filter(GRADES, "grade"),
        ),
        (
            "status",
            "giga_grades.status",
            validate.choice_filter(GRADE_STATUSES, "status"),
        ),
    ),
    get_grade,
)


def add_grade(
    store: Store,
    actor: str,
    *,
    code: str,
    channel_code: str,
    rack_code: str,
    batch_ref: str,
    formed_on: str,
    graded_on: str,
    cells_count: int,
    aged_hours: int,
    mean_capacity_milli_ah: int,
    capacity_spread_bp: int,
    self_discharge_bp: int,
    ir_micro_ohm: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    batch_ref = validate.require_code(batch_ref, "batch_ref")
    formed = parse_day(formed_on, "formed_on").isoformat()
    graded = parse_day(graded_on, "graded_on").isoformat()
    require_range("cells_count", cells_count, 1, 1_000_000)
    require_range("aged_hours", aged_hours, 0, 2_160)
    require_range("mean_capacity_milli_ah", mean_capacity_milli_ah, 50, 1_200_000)
    require_range("capacity_spread_bp", capacity_spread_bp, 0, 10_000)
    require_range("self_discharge_bp", self_discharge_bp, 0, 10_000)
    require_range("ir_micro_ohm", ir_micro_ohm, 1, 1_000_000)
    if graded < formed:
        raise errors.ValidationError(
            f"graded_on {graded} precedes formed_on {formed}",
            code="giga_grade_before_formed",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        channel = channels.require_active_channel(store, channel_code)
        rack = racks.require_active_rack(store, rack_code)
        if int(rack["site_id"]) != int(channel["site_id"]):
            raise errors.ValidationError(
                f"ageing rack {rack_code} is at site {rack['site_code']},"
                f" not channel {channel_code}'s site"
                f" {channel['site_code']}",
                code="giga_grade_rack_site_mismatch",
            )
        if formed < str(channel["commissioned_on"]):
            raise errors.ValidationError(
                f"formed_on {formed} precedes channel {channel_code}'s"
                f" commissioned_on {channel['commissioned_on']}",
                code="giga_grade_before_channel",
            )
        if cells_count > int(channel["slot_count"]):
            raise errors.ValidationError(
                f"cells_count {cells_count} exceeds channel"
                f" {channel_code}'s {channel['slot_count']} slots",
                code="giga_grade_above_slots",
            )
        if cells_count > int(rack["capacity_cells"]):
            raise errors.ValidationError(
                f"cells_count {cells_count} exceeds rack {rack_code}'s"
                f" capacity {rack['capacity_cells']} cells",
                code="giga_grade_above_rack_capacity",
            )
        if aged_hours < int(rack["min_ageing_hours"]):
            raise errors.ValidationError(
                f"aged_hours {aged_hours} is below rack {rack_code}'s"
                f" minimum {rack['min_ageing_hours']} hours",
                code="giga_grade_under_aged",
            )
        ratio = capacity_bp(
            mean_capacity_milli_ah,
            int(channel["nominal_capacity_milli_ah"]),
        )
        if ratio is None or not MIN_CAPACITY_BP <= ratio <= MAX_CAPACITY_BP:
            raise errors.ValidationError(
                f"mean capacity is {ratio} bp of nominal, outside the"
                f" plausible {MIN_CAPACITY_BP} to {MAX_CAPACITY_BP} bp",
                code="giga_grade_capacity_implausible",
            )
        clash = store.fetch_one(
            "SELECT code FROM giga_grades WHERE channel_id = ?"
            " AND batch_ref = ? AND status <> 'void'",
            (channel["id"], batch_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"channel {channel_code} already has live grade"
                f" {clash['code']} for batch {batch_ref}",
                code="giga_grade_duplicate_batch",
            )
        grade = derive_grade(
            ratio, capacity_spread_bp, self_discharge_bp, ir_micro_ohm
        )
        return entity.create_row(
            store,
            actor,
            table="giga_grades",
            label="batch grade",
            values={
                "code": code,
                "channel_id": channel["id"],
                "rack_id": rack["id"],
                "batch_ref": batch_ref,
                "status": "recorded",
                "formed_on": formed,
                "graded_on": graded,
                "cells_count": cells_count,
                "aged_hours": aged_hours,
                "mean_capacity_milli_ah": mean_capacity_milli_ah,
                "capacity_spread_bp": capacity_spread_bp,
                "self_discharge_bp": self_discharge_bp,
                "ir_micro_ohm": ir_micro_ohm,
                "grade": grade,
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="gigagrade.add",
            entity="giga_grade",
            detail=f"{channel_code} {rack_code} {batch_ref} grade {grade}",
            present_row=lambda s, c: get_grade(s, c),
        )


def set_grade_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, GRADE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = grade_row(store, code)
        entity.check_transition(
            "batch grade",
            code,
            str(row["status"]),
            target,
            GRADE_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "batch grade",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["graded_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes graded_on"
                    f" {row['graded_on']}",
                    code="giga_grade_verified_before_graded",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="giga_grades",
            label="batch grade",
            row=row,
            target=target,
            transitions=GRADE_TRANSITIONS,
            audit_action="gigagrade.status",
            entity="giga_grade",
            extra=extra,
        )
        return get_grade(store, code)


def prime_share_bp(grades: list[Payload]) -> int | None:
    """Share of listed batches grading prime (A or B), in bp."""
    prime = sum(1 for row in grades if row["grade"] in ("A", "B"))
    return ratio_bp(prime, len(grades))
