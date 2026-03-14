"""Cable protections: where the array cable meets the foundation.

The cable approach is the scour system's weak seam: the cable
leaves its burial trench, crosses the protection layer and
enters the foundation, and every metre of that crossing needs
its own guard -- a concrete mattress, a rock berm, a split
pipe or shell-filled bags -- because the pit that forms at
the pile will otherwise leave the cable spanning free in the
current. A protection records one guard on one cable at one
foundation: its length along the cable, the burial depth it
achieves and its life from planned through installed to
second-person verified, then removed when the cable is
recovered. Kind and burial agree: a split pipe rides on the
surface and buries nothing, while a rock berm that buries
nothing is not a berm. One live protection of a kind per
cable per foundation, so the same mattress cannot be counted
twice. Burial grade and length against the protection radius
are derived, never typed.

Distinct from offshore substation export cables (``oss_*``),
which register the electrical circuit and its joints: this
row guards the physical cable where seabed erosion can
expose it, and says nothing about the power it carries.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import ofs_foundations as foundations
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import ratio_bp

CABLE_KINDS = ("mattress", "rock_berm", "split_pipe", "shells")
CABLE_STATUSES = ("planned", "installed", "verified", "removed", "void")
CABLE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("installed", "void"),
    "installed": ("verified", "removed"),
    "verified": ("removed",),
    "removed": (),
    "void": (),
}
BURIAL_GRADES = ("exposed", "shallow", "buried", "deep")

_SELECT = (
    "SELECT ofs_cable_protections.*, ofs_foundations.code"
    "   AS foundation_code,"
    " ofs_foundations.protection_radius_milli_m"
    "   AS protection_radius_milli_m,"
    " sites.code AS site_code"
    " FROM ofs_cable_protections"
    " JOIN ofs_foundations"
    "   ON ofs_foundations.id = ofs_cable_protections.foundation_id"
    " JOIN sites ON sites.id = ofs_foundations.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("foundation", "foundation_code"),
    ("site", "site_code"),
    "cable_ref",
    "kind",
    "status",
    "installed_on",
    "length_milli_m",
    entity.milli_field("length_m", "length_milli_m"),
    "burial_milli_m",
    entity.milli_field("burial_m", "burial_milli_m"),
    "protection_radius_milli_m",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
cable_row = entity.row_lookup(
    _SELECT, "ofs_cable_protections", "cable protection", "ofs_cable_not_found"
)


def burial_grade(burial_milli_m: int) -> str:
    """Burial condition band from achieved burial depth."""
    if burial_milli_m == 0:
        return "exposed"
    if burial_milli_m < 500:
        return "shallow"
    if burial_milli_m < 1_500:
        return "buried"
    return "deep"


def length_ratio_bp(length_milli_m: int, protection_radius_milli_m: int) -> int | None:
    """Guarded length as a share of the protection radius, bp."""
    return ratio_bp(length_milli_m, protection_radius_milli_m)


def burial_margin_milli_m(burial_milli_m: int, design_scour_milli_m: int) -> int:
    """Burial left once a design-depth pit forms; may go negative."""
    return burial_milli_m - design_scour_milli_m


def present_cable(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["burial_grade"] = burial_grade(int(row["burial_milli_m"]))
    presented["length_ratio_bp"] = length_ratio_bp(
        int(row["length_milli_m"]), int(row["protection_radius_milli_m"])
    )
    return presented


get_cable = entity.derived_presenter(cable_row, present_cable)
list_cables = entity.presenting_lister(
    "list_cables",
    _SELECT,
    _SPEC,
    "ofs_cable_protections.cable_ref, ofs_cable_protections.code",
    (
        ("foundation_code", "ofs_foundations.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "kind",
            "ofs_cable_protections.kind",
            validate.choice_filter(CABLE_KINDS, "kind"),
        ),
        (
            "status",
            "ofs_cable_protections.status",
            validate.choice_filter(CABLE_STATUSES, "status"),
        ),
        ("cable_ref", "ofs_cable_protections.cable_ref", validate.optional_code),
    ),
    get_cable,
)


def _require_range(label: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"ofs_{label}_out_of_range",
        )


def add_cable(
    store: Store,
    actor: str,
    *,
    code: str,
    foundation_code: str,
    cable_ref: str,
    kind: str,
    length_milli_m: int,
    burial_milli_m: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    cable_ref = validate.require_code(cable_ref, "cable_ref")
    kind = validate.require_choice(kind, CABLE_KINDS, "kind")
    _require_range("length_milli_m", length_milli_m, 1_000, 200_000)
    _require_range("burial_milli_m", burial_milli_m, 0, 4_000)
    if kind == "split_pipe" and burial_milli_m != 0:
        raise errors.ValidationError(
            "a split pipe rides on the seabed surface;"
            " burial_milli_m must be 0",
            code="ofs_cable_split_pipe_burial",
        )
    if kind == "rock_berm" and burial_milli_m == 0:
        raise errors.ValidationError(
            "a rock berm that buries nothing is not a berm;"
            " burial_milli_m must be positive",
            code="ofs_cable_berm_burial_missing",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        foundation = foundations.require_open_foundation(store, foundation_code)
        clash = store.fetch_one(
            "SELECT code FROM ofs_cable_protections"
            " WHERE foundation_id = ? AND cable_ref = ?"
            " AND kind = ?"
            " AND status NOT IN ('removed','void')",
            (foundation["id"], cable_ref, kind),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"foundation {foundation_code} already has live"
                f" {kind} protection {clash['code']}"
                f" for cable {cable_ref}",
                code="ofs_cable_duplicate_guard",
            )
        return entity.create_row(
            store,
            actor,
            table="ofs_cable_protections",
            label="cable protection",
            values={
                "code": code,
                "foundation_id": foundation["id"],
                "cable_ref": cable_ref,
                "kind": kind,
                "status": "planned",
                "installed_on": None,
                "length_milli_m": length_milli_m,
                "burial_milli_m": burial_milli_m,
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="ofscable.add",
            entity="ofs_cable_protection",
            detail=f"{foundation_code} {cable_ref} {kind}",
            present_row=lambda s, c: get_cable(s, c),
        )


def set_cable_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CABLE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = cable_row(store, code)
        entity.check_transition(
            "cable protection", code, str(row["status"]), target, CABLE_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "installed":
            foundation = foundations.foundation_row(
                store, str(row["foundation_code"])
            )
            if day < str(foundation["installed_on"]):
                raise errors.ValidationError(
                    f"installed_on {day} precedes the foundation's"
                    f" installed_on {foundation['installed_on']}",
                    code="ofs_cable_before_foundation",
                )
            extra = {"installed_on": day}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "cable protection",
                code,
                "planned",
                "verify it",
            )
            if row["installed_on"] is not None and day < str(row["installed_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes installed_on"
                    f" {row['installed_on']}",
                    code="ofs_cable_verified_before_installed",
                )
            extra = {"verified_by": actor, "verified_on": day}
        if target == "removed" and row["installed_on"] is not None:
            if day < str(row["installed_on"]):
                raise errors.ValidationError(
                    f"removed on {day} precedes installed_on"
                    f" {row['installed_on']}",
                    code="ofs_cable_removed_before_installed",
                )
        entity.apply_status_change(
            store,
            actor,
            table="ofs_cable_protections",
            label="cable protection",
            row=row,
            target=target,
            transitions=CABLE_TRANSITIONS,
            audit_action="ofscable.status",
            entity="ofs_cable_protection",
            extra=extra,
        )
        return get_cable(store, code)
