"""Marine permits: activity authorisations by site and vessel.

Split from ``marine_ops`` (port calls) at the permit seam:
activation is second-person approval and never overlaps another
active permit for the same activity and scope; expiry only once
validity has actually run out.
"""

from __future__ import annotations

from solvara import entity, errors, marine, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day

PERMIT_KINDS = (
    "marine_operations",
    "diving",
    "lifting",
    "cable_work",
    "exclusion_zone",
    "helicopter_ops",
)
PERMIT_STATUSES = ("draft", "active", "suspended", "expired", "revoked")
PERMIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "revoked"),
    "active": ("suspended", "expired", "revoked"),
    "suspended": ("active", "expired", "revoked"),
    "expired": (),
    "revoked": (),
}
VESSEL_PERMIT_KINDS = ("diving", "lifting", "helicopter_ops")

_PERMIT_SELECT = (
    "SELECT marine_permits.*, sites.code AS site_code,"
    " marine_vessels.code AS vessel_code FROM marine_permits"
    " JOIN sites ON sites.id = marine_permits.site_id"
    " LEFT JOIN marine_vessels ON marine_vessels.id = marine_permits.vessel_id"
)
_PERMIT_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("vessel", "vessel_code"),
    "permit_kind",
    "authority",
    "reference",
    "valid_from",
    "valid_to",
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
permit_row = entity.row_lookup(_PERMIT_SELECT, "marine_permits", "marine permit")


def present_permit(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PERMIT_SPEC)
    presented["validity_days"] = (
        parse_day(str(row["valid_to"])) - parse_day(str(row["valid_from"]))
    ).days
    presented["site_wide"] = row["vessel_id"] is None
    return presented


get_permit = entity.derived_presenter(permit_row, present_permit)

list_permits = entity.presenting_lister(
    "list_permits",
    _PERMIT_SELECT,
    _PERMIT_SPEC,
    "marine_permits.valid_from, marine_permits.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("vessel_code", "marine_vessels.code", validate.optional_code),
        ("status", "marine_permits.status", validate.choice_filter(PERMIT_STATUSES, "status")),
        (
            "permit_kind",
            "marine_permits.permit_kind",
            validate.choice_filter(PERMIT_KINDS, "permit_kind"),
        ),
    ),
    get_permit,
)


def add_permit(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    permit_kind: str,
    authority: str,
    reference: str,
    valid_from: str,
    valid_to: str,
    vessel_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    permit_kind = validate.require_choice(permit_kind, PERMIT_KINDS, "permit_kind")
    authority = validate.require_name(authority, "authority", max_len=120)
    reference = validate.require_name(reference, "reference", max_len=80)
    starts = parse_day(valid_from, "valid_from")
    ends = parse_day(valid_to, "valid_to")
    if ends <= starts:
        raise errors.ValidationError(
            f"valid_to {ends} must be after valid_from {starts}", code="bad_period"
        )
    if permit_kind in VESSEL_PERMIT_KINDS and not vessel_code:
        raise errors.ValidationError(
            f"a {permit_kind} permit must name the vessel working it",
            code="permit_vessel_required",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        vessel = marine.require_live_vessel(store, vessel_code) if vessel_code else None
        if vessel is not None and int(vessel["site_id"]) != int(site["id"]):
            raise errors.ConflictError(
                f"vessel {vessel_code} is based at {vessel['site_code']}, not {site_code}",
                code="vessel_site_mismatch",
            )
        return entity.create_row(
            store,
            actor,
            table="marine_permits",
            label="marine permit",
            values={
                "code": code,
                "site_id": site["id"],
                "vessel_id": vessel["id"] if vessel else None,
                "permit_kind": permit_kind,
                "authority": authority,
                "reference": reference,
                "valid_from": starts.isoformat(),
                "valid_to": ends.isoformat(),
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="marinepermit.add",
            entity="marine_permit",
            detail=f"{permit_kind} permit {reference} from {authority} at {site_code}",
            present_row=lambda s, c: get_permit(s, c),
        )


def set_permit_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
) -> Payload:
    """draft -> active (second person, scope overlap) -> suspended/
    expired/revoked. Reactivation from suspended re-checks overlap
    but keeps the original approval on record."""
    target = validate.require_choice(status, PERMIT_STATUSES, "status")
    day = parse_day(on, "approved_on").isoformat() if on else None
    with store.transaction():
        row = permit_row(store, code)
        entity.check_transition(
            "marine permit", code, str(row["status"]), target, PERMIT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active":
            clash = store.fetch_one(
                "SELECT code FROM marine_permits"
                " WHERE site_id = ? AND permit_kind = ? AND status = 'active'"
                " AND id != ? AND valid_from < ? AND ? < valid_to"
                " AND (vessel_id IS NULL OR ? IS NULL OR vessel_id = ?)"
                " ORDER BY code LIMIT 1",
                (
                    row["site_id"],
                    row["permit_kind"],
                    row["id"],
                    row["valid_to"],
                    row["valid_from"],
                    row["vessel_id"],
                    row["vessel_id"],
                ),
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"marine permit {code} overlaps active permit {clash['code']}"
                    f" for {row['permit_kind']} at {row['site_code']}",
                    code="permit_overlap",
                )
            if row["status"] == "draft":
                entity.require_second_person(
                    row["created_by"],
                    actor,
                    f"marine permit {code} was recorded by {actor};"
                    " a second person must approve it",
                )
                approved_on = day or str(row["valid_from"])
                if approved_on > str(row["valid_to"]):
                    raise errors.ValidationError(
                        f"approved_on {approved_on} is after valid_to {row['valid_to']}",
                        code="approved_after_validity",
                    )
                extra = {"approved_by": actor, "approved_on": approved_on}
        entity.apply_status_change(
            store,
            actor,
            table="marine_permits",
            label="marine permit",
            row=row,
            target=target,
            transitions=PERMIT_TRANSITIONS,
            audit_action="marinepermit.status",
            entity="marine_permit",
            extra=extra,
            expires_on=str(row["valid_to"]),
        )
        return get_permit(store, code)
