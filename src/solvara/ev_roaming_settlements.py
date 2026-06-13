"""Roaming period settlements.

Split from ``ev_roaming`` at the settlement seam: a settlement
gathers verified unsettled usage starting in its period, snapshots
count, energy, gross, commission and net, and moves those records
to settled. Confirmation is second-person, payment is dated, and
voiding a draft returns its records to verified for a re-run.
"""

from __future__ import annotations

from solvara import entity
from solvara.entity_lifecycle import update_row
from solvara.errors import ConflictError, ValidationError
from solvara.ev_roaming import partner_row
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import now_utc, parse_day
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
)

SETTLEMENT_STATUSES = ("draft", "confirmed", "paid", "void")
SETTLEMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": ("paid",),
    "paid": (),
    "void": (),
}

_SETTLEMENT_SELECT = (
    "SELECT ev_roaming_settlements.*, ev_roaming_partners.code AS partner_code"
    " FROM ev_roaming_settlements"
    " JOIN ev_roaming_partners"
    " ON ev_roaming_partners.id = ev_roaming_settlements.partner_id"
)
_SETTLEMENT_SPEC: entity.Spec = (
    "code",
    ("partner", "partner_code"),
    "period_start",
    "period_end",
    "usage_count",
    "energy_wh",
    entity.kwh_field("energy_kwh", "energy_wh"),
    "gross_cents",
    entity.cents_field("gross_usd", "gross_cents"),
    "commission_cents",
    "net_cents",
    entity.cents_field("net_usd", "net_cents"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    "paid_on",
    *entity.SPEC_TAIL,
)
settlement_row = entity.row_lookup(
    _SETTLEMENT_SELECT, "ev_roaming_settlements", "roaming settlement"
)
get_settlement = entity.presenter(settlement_row, _SETTLEMENT_SPEC)
list_settlements = entity.lister(
    "list_settlements",
    _SETTLEMENT_SELECT,
    _SETTLEMENT_SPEC,
    "ev_roaming_settlements.period_start, ev_roaming_settlements.code",
    (
        ("partner_code", "ev_roaming_partners.code", optional_code),
        (
            "status",
            "ev_roaming_settlements.status",
            choice_filter(SETTLEMENT_STATUSES, "status"),
        ),
    ),
)


def add_settlement(
    store: Store,
    actor: str,
    *,
    code: str,
    partner_code: str,
    period_start: str,
    period_end: str,
    note: str = "",
) -> Payload:
    """Gather verified unsettled usage starting in the period."""
    code = require_code(code)
    start = parse_day(period_start, "period_start")
    end = parse_day(period_end, "period_end")
    if end <= start:
        raise ValidationError("period_end must be after period_start", code="bad_period")
    with store.transaction():
        partner = partner_row(store, partner_code)
        if partner["status"] == "terminated":
            raise ConflictError(
                f"roaming partner {partner_code} is terminated", code="partner_terminated"
            )
        rows = store.fetch_all(
            "SELECT * FROM ev_roaming_usage WHERE partner_id = ?"
            " AND status = 'verified' AND settlement_id IS NULL"
            " AND substr(starts_at, 1, 10) >= ? AND substr(starts_at, 1, 10) < ?"
            " ORDER BY starts_at, code",
            (partner["id"], start.isoformat(), end.isoformat()),
        )
        if not rows:
            raise ConflictError(
                f"no verified unsettled usage for {partner_code} in"
                f" {start.isoformat()}..{end.isoformat()}",
                code="nothing_to_settle",
            )
        gross = sum(int(row["amount_cents"]) for row in rows)
        commission = sum(int(row["commission_cents"]) for row in rows)
        created = entity.create_row(
            store,
            actor,
            table="ev_roaming_settlements",
            label="roaming settlement",
            values={
                "code": code,
                "partner_id": partner["id"],
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "usage_count": len(rows),
                "energy_wh": sum(int(row["energy_wh"]) for row in rows),
                "gross_cents": gross,
                "commission_cents": commission,
                "net_cents": gross - commission,
                "status": "draft",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="roaming.settlement_add",
            entity="roaming_settlement",
            detail=f"{len(rows)} records net {gross - commission} cents",
            present_row=lambda s, c: get_settlement(s, c),
        )
        settlement = settlement_row(store, code)
        for row in rows:
            update_row(
                store,
                "ev_roaming_usage",
                row["id"],
                {"status": "settled", "settlement_id": settlement["id"]},
            )
        return created


def set_settlement_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """Confirm second-person, pay, or void a draft settlement."""
    target = require_choice(status, SETTLEMENT_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = settlement_row(store, code)
        entity.check_transition(
            "roaming settlement", code, str(row["status"]), target, SETTLEMENT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"roaming settlement {code} was created by {actor};"
                " a second person must confirm it",
            )
            if day < str(row["period_end"]):
                raise ValidationError(
                    f"confirmed_on {day} precedes period end {row['period_end']}",
                    code="confirmed_before_period_end",
                )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        if target == "paid":
            if day < str(row["confirmed_on"]):
                raise ValidationError(
                    f"paid_on {day} precedes confirmed_on {row['confirmed_on']}",
                    code="paid_before_confirmed",
                )
            extra = {"paid_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ev_roaming_settlements",
            label="roaming settlement",
            row=row,
            target=target,
            transitions=SETTLEMENT_TRANSITIONS,
            audit_action="roaming.settlement_status",
            entity="roaming_settlement",
            extra=extra,
        )
        if target == "void":
            store.execute(
                "UPDATE ev_roaming_usage SET status = 'verified',"
                " settlement_id = NULL WHERE settlement_id = ?",
                (row["id"],),
            )
        return get_settlement(store, code)
