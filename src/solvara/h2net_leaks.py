"""Hydrogen leak register.

Split from h2net_ops in round 94: linepack and purity readings
stay there; leaks live here. A leak names exactly one segment or
cavern; its estimate may not exceed the hydrogen that could be
there (pipeline linepack capacity, or cavern inventory), it is
subtracted from cavern inventory from report, and closing one is
second-person.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.h2net_cavern import inventory_grams, require_live_cavern
from solvara.h2net_pipeline import require_live_pipeline, require_live_segment
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_positive

LEAK_SOURCES = ("joint", "valve", "corrosion", "third_party", "wellhead", "unknown")
LEAK_SEVERITIES = ("minor", "major", "critical")
LEAK_STATUSES = ("reported", "investigating", "contained", "remediated", "closed")
LEAK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("investigating", "contained"),
    "investigating": ("contained",),
    "contained": ("remediated",),
    "remediated": ("closed",),
    "closed": (),
}

_LEAK_SELECT = (
    "SELECT h2n_leaks.*, h2n_segments.code AS segment_code,"
    " h2n_segments.pipeline_id AS pipeline_id,"
    " h2n_caverns.code AS cavern_code FROM h2n_leaks"
    " LEFT JOIN h2n_segments ON h2n_segments.id = h2n_leaks.segment_id"
    " LEFT JOIN h2n_caverns ON h2n_caverns.id = h2n_leaks.cavern_id"
)
_LEAK_SPEC: entity.Spec = (
    "code",
    ("segment", "segment_code"),
    ("cavern", "cavern_code"),
    "source",
    "detected_on",
    "estimated_grams",
    entity.kg_field("estimated_kg", "estimated_grams"),
    "severity",
    "status",
    "contained_on",
    "closed_by",
    "closed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
leak_row = entity.row_lookup(_LEAK_SELECT, "h2n_leaks", "hydrogen leak")


def present_leak(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LEAK_SPEC)
    presented["open"] = row["status"] != "closed"
    if row["cavern_id"] is not None:
        presented["cavern_inventory_grams"] = inventory_grams(store, row["cavern_id"])
    else:
        presented["cavern_inventory_grams"] = None
    return presented


get_leak = entity.derived_presenter(leak_row, present_leak)
list_leaks = entity.presenting_lister(
    "list_leaks",
    _LEAK_SELECT,
    _LEAK_SPEC,
    "h2n_leaks.detected_on, h2n_leaks.code",
    (
        ("segment_code", "h2n_segments.code", validate.optional_code),
        ("cavern_code", "h2n_caverns.code", validate.optional_code),
        ("status", "h2n_leaks.status", validate.choice_filter(LEAK_STATUSES, "status")),
        ("severity", "h2n_leaks.severity", validate.choice_filter(LEAK_SEVERITIES, "severity")),
    ),
    get_leak,
)


def add_leak(
    store: Store,
    actor: str,
    *,
    code: str,
    segment_code: str | None,
    cavern_code: str | None,
    source: str,
    detected_on: str,
    estimated_grams: int,
    severity: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    if (segment_code is None) == (cavern_code is None):
        raise errors.ValidationError(
            "a leak names exactly one of --segment or --cavern",
            code="leak_target_ambiguous",
        )
    source = validate.require_choice(source, LEAK_SOURCES, "source")
    severity = validate.require_choice(severity, LEAK_SEVERITIES, "severity")
    day = parse_day(detected_on, "detected_on").isoformat()
    require_positive(estimated_grams, "estimated")
    note = validate.optional_text(note, "note")
    with store.transaction():
        segment = require_live_segment(store, segment_code) if segment_code else None
        cavern = require_live_cavern(store, cavern_code) if cavern_code else None
        if segment is not None:
            pipeline = require_live_pipeline(store, str(segment["pipeline_code"]))
            if estimated_grams > int(pipeline["linepack_capacity_grams"]):
                raise errors.ValidationError(
                    f"estimated leakage {estimated_grams} g exceeds pipeline"
                    f" {segment['pipeline_code']} linepack capacity"
                    f" {pipeline['linepack_capacity_grams']} g",
                    code="leakage_exceeds_linepack",
                )
        if cavern is not None:
            inventory = inventory_grams(store, cavern["id"])
            if estimated_grams > inventory:
                raise errors.ValidationError(
                    f"estimated leakage {estimated_grams} g exceeds cavern"
                    f" {cavern_code} inventory {inventory} g",
                    code="leakage_exceeds_inventory",
                )
        return entity.create_row(
            store,
            actor,
            table="h2n_leaks",
            label="hydrogen leak",
            values={
                "code": code,
                "segment_id": segment["id"] if segment else None,
                "cavern_id": cavern["id"] if cavern else None,
                "source": source,
                "detected_on": day,
                "estimated_grams": estimated_grams,
                "severity": severity,
                "status": "reported",
                "contained_on": None,
                "closed_by": None,
                "closed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="h2leak.add",
            entity="h2n_leak",
            detail=f"{severity} leak at {segment_code or cavern_code} on {day}",
            present_row=lambda s, c: get_leak(s, c),
        )


def set_leak_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LEAK_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = leak_row(store, code)
        entity.check_transition("hydrogen leak", code, str(row["status"]), target, LEAK_TRANSITIONS)
        if day < str(row["detected_on"]):
            raise errors.ValidationError(
                f"on {day} precedes detected_on {row['detected_on']}",
                code="leak_status_before_detected",
            )
        extra: dict[str, object] = {}
        if target == "contained":
            extra = {"contained_on": day}
        if target == "closed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"hydrogen leak {code} was reported by {actor};" " a second person must close it",
            )
            extra = {"closed_by": actor, "closed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="h2n_leaks",
            label="hydrogen leak",
            row=row,
            target=target,
            transitions=LEAK_TRANSITIONS,
            audit_action="h2leak.status",
            entity="h2n_leak",
            extra=extra,
        )
        return get_leak(store, code)
