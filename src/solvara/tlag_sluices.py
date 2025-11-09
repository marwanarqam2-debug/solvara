"""Lagoon sluices, fish passes and navigation locks.

The wall openings are what let the basin fill and empty around
generation: sluice gates carry a discharge capacity, while a
fish pass or navigation lock is an ecological or access
obligation and may not claim discharge it does not provide.
Every sill must sit inside the lagoon's operating level band,
and the active sluices together decide the prism exchange
time the lagoon register derives. Gates move planned -> active
<-> maintenance -> retired; retiring the last active sluice of
an operating lagoon is refused, because the basin could no
longer be exchanged, and a gate under maintenance on an
operating lagoon is a report concern, not a silent derating.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import tlag_lagoons as lagoons
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import require_non_negative, require_positive

SLUICE_KINDS = ("sluice", "fish_pass", "navigation_lock")
SLUICE_STATUSES = ("planned", "active", "maintenance", "retired")
SLUICE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("active", "retired"),
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}

_SELECT = (
    "SELECT tlag_sluices.*, tlag_lagoons.code AS lagoon_code,"
    " tlag_lagoons.status AS lagoon_status,"
    " tlag_lagoons.min_level_milli_m AS lagoon_min_level_milli_m,"
    " tlag_lagoons.max_level_milli_m AS lagoon_max_level_milli_m,"
    " sites.code AS site_code FROM tlag_sluices"
    " JOIN tlag_lagoons ON tlag_lagoons.id = tlag_sluices.lagoon_id"
    " JOIN sites ON sites.id = tlag_lagoons.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("lagoon", "lagoon_code"),
    ("site", "site_code"),
    "kind",
    "width_milli_m",
    entity.milli_field("width_m", "width_milli_m"),
    "sill_level_milli_m",
    entity.milli_field("sill_level_m", "sill_level_milli_m"),
    "discharge_milli_m3s",
    entity.milli_field("discharge_m3s", "discharge_milli_m3s"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
sluice_row = entity.row_lookup(_SELECT, "tlag_sluices", "lagoon sluice", "tlag_sluice_not_found")


def present_sluice(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["sill_above_min_milli_m"] = int(row["sill_level_milli_m"]) - int(
        row["lagoon_min_level_milli_m"]
    )
    presented["counts_toward_exchange"] = bool(
        row["kind"] == "sluice" and row["status"] == "active"
    )
    presented["lagoon_status"] = row["lagoon_status"]
    return presented


get_sluice = entity.derived_presenter(sluice_row, present_sluice)
list_sluices = entity.presenting_lister(
    "list_sluices",
    _SELECT,
    _SPEC,
    "tlag_sluices.code",
    (
        ("lagoon_code", "tlag_lagoons.code", validate.optional_code),
        ("kind", "tlag_sluices.kind", validate.choice_filter(SLUICE_KINDS, "kind")),
        ("status", "tlag_sluices.status", validate.choice_filter(SLUICE_STATUSES, "status")),
    ),
    get_sluice,
)


def add_sluice(
    store: Store,
    actor: str,
    *,
    code: str,
    lagoon_code: str,
    kind: str,
    width_milli_m: int,
    sill_level_milli_m: int,
    discharge_milli_m3s: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, SLUICE_KINDS, "kind")
    require_positive(width_milli_m, "width")
    require_non_negative(sill_level_milli_m, "sill_level")
    require_non_negative(discharge_milli_m3s, "discharge")
    if kind == "sluice" and not discharge_milli_m3s:
        raise errors.ValidationError(
            "a sluice must state its discharge capacity", code="tlag_sluice_no_discharge"
        )
    if kind != "sluice" and discharge_milli_m3s:
        raise errors.ValidationError(
            f"a {kind} carries no discharge claim; only sluices exchange the prism",
            code="tlag_pass_discharge_claim",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        lagoon = lagoons.require_open_lagoon(store, lagoon_code)
        if not (
            int(lagoon["min_level_milli_m"])
            <= sill_level_milli_m
            <= int(lagoon["max_level_milli_m"])
        ):
            raise errors.ValidationError(
                f"sill level {sill_level_milli_m} milli-m outside the lagoon"
                f" level band {lagoon['min_level_milli_m']}.."
                f"{lagoon['max_level_milli_m']} milli-m",
                code="tlag_sill_outside_band",
            )
        return entity.create_row(
            store,
            actor,
            table="tlag_sluices",
            label="lagoon sluice",
            values={
                "code": code,
                "lagoon_id": lagoon["id"],
                "kind": kind,
                "width_milli_m": width_milli_m,
                "sill_level_milli_m": sill_level_milli_m,
                "discharge_milli_m3s": discharge_milli_m3s,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="tlagsluice.add",
            entity="tlag_sluice",
            detail=f"{kind} in {lagoon_code} discharge {discharge_milli_m3s} milli-m3/s",
            present_row=lambda s, c: get_sluice(s, c),
        )


def set_sluice_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, SLUICE_STATUSES, "status")

    def guard(row: Row) -> None:
        if target in ("active", "maintenance"):
            lagoons.require_open_lagoon(store, str(row["lagoon_code"]))
        if (
            target in ("maintenance", "retired")
            and row["kind"] == "sluice"
            and row["status"] == "active"
            and row["lagoon_status"] == "operating"
        ):
            totals = lagoons.fleet_totals(store, row["lagoon_id"])
            if int(totals["active_sluices"]) <= 1:
                raise errors.ConflictError(
                    f"sluice {code} is the last active sluice of operating"
                    f" lagoon {row['lagoon_code']}; the prism could not exchange",
                    code="tlag_last_active_sluice",
                )

    return entity.lifecycle_status(
        store,
        actor,
        table="tlag_sluices",
        label="lagoon sluice",
        lookup=sluice_row,
        code=code,
        target=target,
        transitions=SLUICE_TRANSITIONS,
        audit_action="tlagsluice.status",
        entity="tlag_sluice",
        present_row=lambda s, c, _row: get_sluice(s, c),
        guard=guard,
    )
