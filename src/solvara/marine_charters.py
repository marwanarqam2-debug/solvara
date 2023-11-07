"""Vessel charters: hire terms, off-hire and settlement.

A charter hires a vessel for a term at an exact day rate with a
lower off-hire rate for days the vessel cannot work. Activation is
a second-person approval that never double-books a vessel,
completion records the off-hire days inside the term, and
settlement is a third hand (neither creator nor approver) freezing
the derived amount: billable days at the day rate plus off-hire
days at the off-hire rate, in exact cents, never rounded or
clamped, so the ledger and the settlement can never disagree.
"""

from __future__ import annotations

from solvara import entity, errors, marine, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_cents, ratio_bp, require_non_negative, require_positive

CHARTER_KINDS = ("time", "voyage", "bareboat")
CHARTER_STATUSES = ("draft", "active", "suspended", "completed", "settled", "terminated")
LIVE_CHARTER_STATUSES = ("active", "suspended")

CHARTER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "terminated"),
    "active": ("suspended", "completed", "terminated"),
    "suspended": ("active", "completed", "terminated"),
    "completed": ("settled",),
    "settled": (),
    "terminated": (),
}

_CHARTER_SELECT = (
    "SELECT marine_charters.*, marine_vessels.code AS vessel_code,"
    " marine_vessels.status AS vessel_status,"
    " marine_vessels.vessel_kind AS vessel_kind,"
    " sites.code AS site_code FROM marine_charters"
    " JOIN marine_vessels ON marine_vessels.id = marine_charters.vessel_id"
    " JOIN sites ON sites.id = marine_vessels.site_id"
)
_CHARTER_SPEC: entity.Spec = (
    "code",
    ("vessel", "vessel_code"),
    ("site", "site_code"),
    "charterer",
    "charter_kind",
    "starts_on",
    "ends_on",
    "day_rate_cents",
    entity.cents_field("day_rate", "day_rate_cents"),
    "offhire_rate_cents",
    entity.cents_field("offhire_rate", "offhire_rate_cents"),
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    "completed_on",
    "offhire_days",
    "settled_by",
    "settled_on",
    "settled_amount_cents",
    entity.cents_field("settled_amount", "settled_amount_cents", optional=True),
    *entity.SPEC_TAIL,
)
charter_row = entity.row_lookup(_CHARTER_SELECT, "marine_charters", "charter")


def charter_term_days(row: Row) -> int:
    return (parse_day(str(row["ends_on"])) - parse_day(str(row["starts_on"]))).days


def charter_amount_cents(row: Row) -> int | None:
    """Derived hire: billable days at day rate, off-hire at its rate.

    None until completion records the off-hire days; settlement
    freezes exactly this figure, so report and settlement agree.
    """
    if row["offhire_days"] is None:
        return None
    term = charter_term_days(row)
    offhire = int(row["offhire_days"])
    return (term - offhire) * int(row["day_rate_cents"]) + offhire * int(row["offhire_rate_cents"])


def present_charter(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CHARTER_SPEC)
    term = charter_term_days(row)
    presented["term_days"] = term
    presented["gross_hire_cents"] = term * int(row["day_rate_cents"])
    amount = charter_amount_cents(row)
    presented["amount_due_cents"] = amount
    presented["amount_due"] = format_cents(amount) if amount is not None else None
    presented["offhire_share_bp"] = (
        ratio_bp(int(row["offhire_days"]), term) if row["offhire_days"] is not None else None
    )
    return presented


get_charter = entity.derived_presenter(charter_row, present_charter)

list_charters = entity.presenting_lister(
    "list_charters",
    _CHARTER_SELECT,
    _CHARTER_SPEC,
    "marine_charters.starts_on, marine_charters.code",
    (
        ("vessel_code", "marine_vessels.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "marine_charters.status", validate.choice_filter(CHARTER_STATUSES, "status")),
        (
            "charter_kind",
            "marine_charters.charter_kind",
            validate.choice_filter(CHARTER_KINDS, "charter_kind"),
        ),
        ("charterer", "marine_charters.charterer", validate.name_filter("charterer")),
    ),
    get_charter,
)


def add_charter(
    store: Store,
    actor: str,
    *,
    code: str,
    vessel_code: str,
    charterer: str,
    charter_kind: str,
    starts_on: str,
    ends_on: str,
    day_rate_cents: int,
    offhire_rate_cents: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    charter_kind = validate.require_choice(charter_kind, CHARTER_KINDS, "charter_kind")
    charterer = validate.require_name(charterer, "charterer", max_len=120)
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    if ends <= starts:
        raise errors.ValidationError(
            f"ends_on {ends} must be after starts_on {starts}", code="bad_period"
        )
    require_positive(day_rate_cents, "day_rate")
    require_non_negative(offhire_rate_cents, "offhire_rate")
    if offhire_rate_cents > day_rate_cents:
        raise errors.ValidationError(
            "offhire_rate may not exceed the day rate; off-hire is the"
            " reduced rate for days the vessel cannot work",
            code="offhire_above_day_rate",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        vessel = marine.require_live_vessel(store, vessel_code)
        return entity.create_row(
            store,
            actor,
            table="marine_charters",
            label="charter",
            values={
                "code": code,
                "vessel_id": vessel["id"],
                "charterer": charterer,
                "charter_kind": charter_kind,
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "day_rate_cents": day_rate_cents,
                "offhire_rate_cents": offhire_rate_cents,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="charter.add",
            entity="marine_charter",
            detail=(
                f"{charter_kind} charter of {vessel_code} to {charterer}"
                f" {starts}..{ends} at {format_cents(day_rate_cents)}/day"
            ),
            present_row=lambda s, c: get_charter(s, c),
        )


def set_charter_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    offhire_days: int | None = None,
) -> Payload:
    """Charter lifecycle with second-person approval and settlement.

    ``active`` approves (second person, no double-booking),
    ``completed`` records off-hire days inside the term, and
    ``settled`` is a third hand freezing the derived hire amount.
    """
    target = validate.require_choice(status, CHARTER_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else None
    with store.transaction():
        row = charter_row(store, code)
        entity.check_transition("charter", code, str(row["status"]), target, CHARTER_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "active" and row["status"] == "draft":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"charter {code} was recorded by {actor};" " a second person must approve it",
            )
            if row["vessel_status"] != "active":
                raise errors.ConflictError(
                    f"vessel {row['vessel_code']} is {row['vessel_status']};"
                    " only an active vessel can start a charter",
                    code="vessel_not_active",
                )
            clash = entity.overlapping_code(
                store,
                "marine_charters",
                equals={"vessel_id": row["vessel_id"]},
                statuses=LIVE_CHARTER_STATUSES,
                row=row,
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"charter {code} overlaps live charter {clash}"
                    f" on vessel {row['vessel_code']}",
                    code="charter_overlap",
                )
            approved_on = day or str(row["starts_on"])
            if approved_on > str(row["ends_on"]):
                raise errors.ValidationError(
                    f"approved_on {approved_on} is after ends_on {row['ends_on']}",
                    code="approved_after_end",
                )
            extra = {"approved_by": actor, "approved_on": approved_on}
        elif target == "completed":
            term = charter_term_days(row)
            offhire = offhire_days if offhire_days is not None else 0
            require_non_negative(offhire, "offhire_days")
            if offhire > term:
                raise errors.ValidationError(
                    f"offhire_days {offhire} exceeds the {term}-day charter term",
                    code="offhire_exceeds_term",
                )
            completed_on = day or str(row["ends_on"])
            if completed_on < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"completed_on {completed_on} precedes starts_on {row['starts_on']}",
                    code="completed_before_start",
                )
            extra = {"completed_on": completed_on, "offhire_days": offhire}
        elif target == "settled":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"charter {code} was recorded by {actor};" " a second person must settle it",
            )
            entity.require_second_person(
                row["approved_by"],
                actor,
                f"charter {code} was approved by {actor};" " settlement needs a third hand",
            )
            settled_on = day or str(row["completed_on"])
            if settled_on < str(row["completed_on"]):
                raise errors.ValidationError(
                    f"settled_on {settled_on} precedes completed_on {row['completed_on']}",
                    code="settled_before_completed",
                )
            amount = charter_amount_cents(row)
            extra = {
                "settled_by": actor,
                "settled_on": settled_on,
                "settled_amount_cents": amount,
            }
        entity.apply_status_change(
            store,
            actor,
            table="marine_charters",
            label="charter",
            row=row,
            target=target,
            transitions=CHARTER_TRANSITIONS,
            audit_action="charter.status",
            entity="marine_charter",
            extra=extra,
        )
        return get_charter(store, code)
