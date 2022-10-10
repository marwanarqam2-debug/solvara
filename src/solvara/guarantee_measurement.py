"""Guarantee measurement and settlement.

Measurement prices the shortfall of a finished period with the
unioned, capacity-weighted method in ``availability.py`` and may be
repeated while the guarantee is active, because outage records get
corrected. Settlement is the final step and a second person's: the
creator and the measurer are both barred from settling, so the
figures are always checked by someone who neither wrote the terms
nor produced the numbers.
"""

from __future__ import annotations

from solvara import availability, entity
from solvara.errors import ConflictError, ValidationError
from solvara.guarantees import guarantee_row, ld_for_shortfall, present_guarantee
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import format_instant, now_utc, parse_day


def measure_guarantee(store: Store, actor: str, code: str, *, as_of: str) -> Payload:
    """Measure a finished period and price the shortfall.

    Re-measurement while active is allowed (outage records get
    corrected); each run overwrites the figures and is audited.
    """
    measured_on = parse_day(as_of, "as_of")
    with store.transaction():
        row = guarantee_row(store, code)
        if row["status"] != "active":
            raise ConflictError(
                f"availability guarantee {code} is {row['status']};"
                " only an active guarantee can be measured",
                code="bad_transition",
            )
        period_end = parse_day(str(row["period_end"]))
        if measured_on < period_end:
            raise ConflictError(
                f"guarantee {code} runs until {period_end}; it cannot be"
                f" measured as of {measured_on}",
                code="period_not_ended",
            )
        result = availability.measure_availability(
            store,
            site_id=int(row["site_id"]),
            start_day=parse_day(str(row["period_start"])),
            end_day=period_end,
        )
        measured_bp = int(result["measured_bp"])
        shortfall_bp = max(0, int(row["guaranteed_bp"]) - measured_bp)
        cap = int(row["ld_cap_cents"]) if row["ld_cap_cents"] is not None else None
        ld_cents = ld_for_shortfall(shortfall_bp, int(row["ld_rate_cents_per_bp"]), cap)
        store.execute(
            "UPDATE availability_guarantees SET measured_bp = ?, shortfall_bp = ?,"
            " ld_cents = ?, measured_by = ?, measured_on = ?, updated_at = ?"
            " WHERE id = ?",
            (
                measured_bp,
                shortfall_bp,
                ld_cents,
                actor,
                measured_on.isoformat(),
                format_instant(now_utc()),
                row["id"],
            ),
        )
        store.audit(
            actor,
            "guarantee.measure",
            "availability_guarantee",
            code,
            f"measured {measured_bp}bp shortfall {shortfall_bp}bp ld {ld_cents}c",
        )
        presented = present_guarantee(guarantee_row(store, code))
        presented["measurement"] = result
        return presented


def settle_guarantee(store: Store, actor: str, code: str, *, on: str) -> Payload:
    settled_on = parse_day(on, "on")
    with store.transaction():
        row = guarantee_row(store, code)
        entity.require_status_change("availability guarantee", code, str(row["status"]), "settled")
        if row["status"] != "active":
            raise ConflictError(
                f"availability guarantee {code} cannot move from {row['status']} to settled",
                code="bad_transition",
            )
        if row["measured_bp"] is None:
            raise ConflictError(
                f"guarantee {code} has not been measured; measure it before settling",
                code="not_measured",
            )
        entity.require_second_person(
            row["created_by"], actor, f"the creator of guarantee {code} cannot settle it"
        )
        entity.require_second_person(
            row["measured_by"], actor, f"the measurer of guarantee {code} cannot settle it"
        )
        if settled_on < parse_day(str(row["measured_on"])):
            raise ValidationError(
                f"settlement date {settled_on} precedes the measurement"
                f" date {row['measured_on']}",
                code="bad_period",
            )
        store.execute(
            "UPDATE availability_guarantees SET status = 'settled', settled_by = ?,"
            " settled_on = ?, updated_at = ? WHERE id = ?",
            (actor, settled_on.isoformat(), format_instant(now_utc()), row["id"]),
        )
        store.audit(
            actor,
            "guarantee.settle",
            "availability_guarantee",
            code,
            f"ld {row['ld_cents']}c",
        )
        return present_guarantee(guarantee_row(store, code))
