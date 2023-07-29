"""Time-of-day noise limits per receptor.

Split from noise.py at the limit seam: a limit is drafted, approved
into force by a second person, and never overlaps another active
limit for the same receptor and period, so the limit a reading is
judged against is always unambiguous.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.noise import PERIODS, require_live_receptor
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_tenths

LIMIT_STATUSES = ("draft", "active", "superseded", "expired")
LIMIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active",),
    "active": ("superseded", "expired"),
    "superseded": (),
    "expired": (),
}


_LIMIT_SELECT = (
    "SELECT noise_limits.*, noise_receptors.code AS receptor_code,"
    " sites.code AS site_code FROM noise_limits"
    " JOIN noise_receptors ON noise_receptors.id = noise_limits.receptor_id"
    " JOIN sites ON sites.id = noise_receptors.site_id"
)
_LIMIT_SPEC: entity.Spec = (
    "code",
    ("receptor", "receptor_code"),
    ("site", "site_code"),
    "period",
    "limit_tenths",
    entity.tenths_field("limit_dba", "limit_tenths"),
    "background_tenths",
    entity.tenths_field("background_dba", "background_tenths", optional=True),
    "tonal_penalty_tenths",
    entity.tenths_field("tonal_penalty_dba", "tonal_penalty_tenths"),
    "effective_from",
    "effective_to",
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
limit_row = entity.row_lookup(_LIMIT_SELECT, "noise_limits", "noise limit")


def present_limit(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LIMIT_SPEC)
    background = row["background_tenths"]
    presented["headroom_tenths"] = (
        int(row["limit_tenths"]) - int(background) if background is not None else None
    )
    presented["headroom_dba"] = (
        format_tenths(int(presented["headroom_tenths"]))
        if presented["headroom_tenths"] is not None
        else None
    )
    return presented


get_limit = entity.derived_presenter(limit_row, present_limit)

list_limits = entity.presenting_lister(
    "list_limits",
    _LIMIT_SELECT,
    _LIMIT_SPEC,
    "noise_receptors.code, noise_limits.period, noise_limits.effective_from",
    (
        ("receptor_code", "noise_receptors.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "noise_limits.status", validate.choice_filter(LIMIT_STATUSES, "status")),
        ("period", "noise_limits.period", validate.choice_filter(PERIODS, "period")),
    ),
    get_limit,
)


def _require_level(tenths: int, field: str, low: int, high: int) -> None:
    if not low <= tenths <= high:
        raise errors.ValidationError(
            f"{field} must be {format_tenths(low)}..{format_tenths(high)} dB(A):"
            f" {format_tenths(tenths)}",
            code="level_out_of_range",
        )


def add_limit(
    store: Store,
    actor: str,
    *,
    code: str,
    receptor_code: str,
    period: str,
    limit_tenths: int,
    effective_from: str,
    effective_to: str | None = None,
    background_tenths: int | None = None,
    tonal_penalty_tenths: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    period = validate.require_choice(period, PERIODS, "period")
    _require_level(limit_tenths, "limit_dba", 200, 900)
    if background_tenths is not None:
        _require_level(background_tenths, "background_dba", 0, 900)
        if background_tenths > limit_tenths:
            raise errors.ValidationError(
                f"background {format_tenths(background_tenths)} dB(A) already exceeds"
                f" the {format_tenths(limit_tenths)} dB(A) limit; the limit could"
                " never be met",
                code="background_above_limit",
            )
    _require_level(tonal_penalty_tenths, "tonal_penalty_dba", 0, 100)
    starts = parse_day(effective_from, "effective_from")
    ends = parse_day(effective_to, "effective_to") if effective_to else None
    if ends is not None and ends <= starts:
        raise errors.ValidationError("effective_to must be after effective_from", code="bad_period")
    note = validate.optional_text(note, "note")
    with store.transaction():
        receptor = require_live_receptor(store, receptor_code)
        return entity.create_row(
            store,
            actor,
            table="noise_limits",
            label="noise limit",
            values={
                "code": code,
                "receptor_id": receptor["id"],
                "period": period,
                "limit_tenths": limit_tenths,
                "background_tenths": background_tenths,
                "tonal_penalty_tenths": tonal_penalty_tenths,
                "effective_from": starts.isoformat(),
                "effective_to": ends.isoformat() if ends else None,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="noiselimit.add",
            entity="noise_limit",
            detail=(
                f"{period} limit {format_tenths(limit_tenths)} dB(A)"
                f" for {receptor_code} from {starts.isoformat()}"
            ),
            present_row=lambda s, c: get_limit(s, c),
        )


def _active_overlap(store: Store, row: Row) -> str | None:
    """Code of an active limit overlapping ``row`` for its period."""
    found = store.fetch_one(
        "SELECT code FROM noise_limits WHERE receptor_id = ? AND period = ?"
        " AND status = 'active' AND id != ?"
        " AND effective_from < COALESCE(?, '9999-12-31')"
        " AND ? < COALESCE(effective_to, '9999-12-31')"
        " ORDER BY code LIMIT 1",
        (row["receptor_id"], row["period"], row["id"], row["effective_to"], row["effective_from"]),
    )
    return str(found["code"]) if found is not None else None


def set_limit_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> active (second person, no overlap) -> superseded/expired."""
    target = validate.require_choice(status, LIMIT_STATUSES, "status")
    day = parse_day(on, "approved_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = limit_row(store, code)
        entity.check_transition("noise limit", code, str(row["status"]), target, LIMIT_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "active":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"noise limit {code} was drafted by {actor};"
                " a second person must approve it into force",
            )
            overlap = _active_overlap(store, row)
            if overlap is not None:
                raise errors.ConflictError(
                    f"noise limit {code} overlaps active limit {overlap} for"
                    f" {row['receptor_code']} {row['period']}; supersede it first",
                    code="limit_overlap",
                )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "expired":
            ends = row["effective_to"]
            if ends is None or str(ends) > day:
                raise errors.ConflictError(
                    f"noise limit {code} runs until {ends or 'open-ended'}"
                    " and cannot expire yet",
                    code="not_ended",
                )
        entity.apply_status_change(
            store,
            actor,
            table="noise_limits",
            label="noise limit",
            row=row,
            target=target,
            transitions=LIMIT_TRANSITIONS,
            audit_action="noiselimit.status",
            entity="noise_limit",
            extra=extra,
        )
        return get_limit(store, code)


def active_limit_for(store: Store, receptor_id: object, period: str, day: str) -> Row | None:
    """The active limit covering a receptor/period/day, if any."""
    return store.fetch_one(
        "SELECT * FROM noise_limits WHERE receptor_id = ? AND period = ?"
        " AND status = 'active' AND effective_from <= ?"
        " AND (effective_to IS NULL OR ? < effective_to)"
        " ORDER BY effective_from DESC LIMIT 1",
        (receptor_id, period, day, day),
    )
