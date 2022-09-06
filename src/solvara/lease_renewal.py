"""Exercising land-lease renewal options into successor leases."""

from __future__ import annotations

from solvara import entity, validate, validity
from solvara.errors import ConflictError
from solvara.leases import _present_lease, lease_row
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import require_non_negative


def renew_lease(
    store: Store,
    actor: str,
    code: str,
    *,
    new_code: str,
    starts_on: str,
    ends_on: str,
    annual_rent_cents: int | None = None,
) -> Payload:
    """Exercise a renewal option: draft the successor lease.

    The successor copies the parcel, landlord and commercial terms of
    the expiring lease, starts no earlier than the old lease ends,
    and defaults its annual rent to the escalated rent the old lease
    had reached at expiry. It starts as a draft, so activation still
    runs the parcel-overlap guard against the old lease.
    """
    new_code = validate.require_code(new_code, "new_code")
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on")
    validity.require_window(start, end, "renewed lease")
    if annual_rent_cents is not None:
        require_non_negative(annual_rent_cents, "annual_rent")
    with store.transaction():
        old = lease_row(store, code)
        if not old["renewal_option"]:
            raise ConflictError(f"lease {code} has no renewal option", code="no_renewal_option")
        if old["status"] not in ("active", "suspended", "expired"):
            raise ConflictError(
                f"lease {code} is {old['status']} and cannot be renewed",
                code="lease_not_renewable",
            )
        old_end = parse_day(str(old["ends_on"]))
        if start < old_end:
            raise ConflictError(
                f"renewal of {code} cannot start {start} before the old" f" lease ends {old_end}",
                code="renewal_before_expiry",
            )
        entity.require_unique_code(store, "land_leases", new_code, "land lease")
        rent = (
            annual_rent_cents
            if annual_rent_cents is not None
            else validity.escalated_annual_cents(
                int(old["annual_rent_cents"]),
                int(old["rent_escalation_bp"]),
                validity.completed_years(parse_day(str(old["starts_on"])), old_end),
            )
        )
        entity.insert_coded_row(
            store,
            actor,
            table="land_leases",
            values={
                "code": new_code,
                "site_id": old["site_id"],
                "landlord": old["landlord"],
                "parcel_ref": old["parcel_ref"],
                "area_m2": old["area_m2"],
                "starts_on": start.isoformat(),
                "ends_on": end.isoformat(),
                "annual_rent_cents": rent,
                "rent_escalation_bp": old["rent_escalation_bp"],
                "payment_frequency": old["payment_frequency"],
                "status": "draft",
                "notice_period_days": old["notice_period_days"],
                "renewal_option": 1,
                "created_by": actor,
                "note": f"renewal of {code}",
            },
            audit_action="lease.renew",
            entity="land_lease",
            detail=f"successor to {code}",
        )
        return _present_lease(store, lease_row(store, new_code), start)
