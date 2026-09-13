"""Restoration sequences and their ordered steps.

Split from ``restoration`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``restoration``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import (
    parse_instant,
)

TRIGGER_KINDS = (
    "total_blackout",
    "partial_blackout",
    "islanding",
    "planned_test",
    "other",
)
SEQUENCE_STATUSES = (
    "draft",
    "approved",
    "active",
    "completed",
    "aborted",
    "superseded",
)

SEQUENCE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "superseded"),
    "approved": ("active", "superseded"),
    "active": ("completed", "aborted"),
    "completed": (),
    "aborted": (),
    "superseded": (),
}

_SEQUENCE_SELECT = (
    "SELECT restoration_sequences.*, sites.code AS site_code,"
    " island_zones.code AS zone_code FROM restoration_sequences"
    " JOIN sites ON sites.id = restoration_sequences.site_id"
    " LEFT JOIN island_zones"
    "   ON island_zones.id = restoration_sequences.zone_id"
)
_SEQUENCE_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("zone", "zone_code"),
    "name",
    "trigger_kind",
    "target_duration_minutes",
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    "started_at",
    "completed_at",
    *entity.SPEC_TAIL,
)
sequence_row = entity.row_lookup(_SEQUENCE_SELECT, "restoration_sequences", "restoration sequence")


def sequence_steps(store: Store, sequence_id: object) -> list[Row]:
    return store.fetch_all(
        "SELECT * FROM restoration_steps WHERE sequence_id = ?" " ORDER BY step_order",
        (sequence_id,),
    )


def critical_path_minutes(steps: list[Row]) -> int:
    """Longest dependency chain through the steps, in minutes.

    Steps without an explicit dependency chain behind their
    predecessor, so the critical path is the elapsed time of a
    strictly ordered execution unless dependencies say otherwise.
    """
    finish: dict[int, int] = {}
    for step in steps:
        order = int(step["step_order"])
        dependency = step["depends_on_order"]
        base = finish.get(int(dependency), 0) if dependency is not None else 0
        if dependency is None and order > 1:
            base = finish.get(order - 1, 0)
        finish[order] = base + int(step["estimated_minutes"])
    return max(finish.values(), default=0)


def present_sequence(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SEQUENCE_SPEC)
    steps = sequence_steps(store, row["id"])
    counts = {status: 0 for status in ("pending", "in_progress", "done", "skipped", "failed")}
    for step in steps:
        counts[str(step["status"])] += 1
    estimated = sum(int(step["estimated_minutes"]) for step in steps)
    presented["step_count"] = len(steps)
    presented["estimated_minutes"] = estimated
    presented["critical_path_minutes"] = critical_path_minutes(steps)
    presented["within_target"] = estimated <= int(row["target_duration_minutes"])
    for status in counts:
        presented[f"{status}_step_count"] = counts[status]
    presented["orders_contiguous"] = [int(s["step_order"]) for s in steps] == list(
        range(1, len(steps) + 1)
    )
    if row["started_at"] and row["completed_at"]:
        elapsed = parse_instant(str(row["completed_at"])) - parse_instant(str(row["started_at"]))
        presented["elapsed_seconds"] = int(elapsed.total_seconds())
    else:
        presented["elapsed_seconds"] = None
    return presented


get_sequence = entity.derived_presenter(sequence_row, present_sequence)

list_sequences = entity.presenting_lister(
    "list_sequences",
    _SEQUENCE_SELECT,
    _SEQUENCE_SPEC,
    "restoration_sequences.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("zone_code", "island_zones.code", validate.optional_code),
        (
            "status",
            "restoration_sequences.status",
            validate.choice_filter(SEQUENCE_STATUSES, "status"),
        ),
        (
            "trigger_kind",
            "restoration_sequences.trigger_kind",
            validate.choice_filter(TRIGGER_KINDS, "trigger_kind"),
        ),
    ),
    get_sequence,
)
