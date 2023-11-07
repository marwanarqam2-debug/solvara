"""Port logistics and marine permits.

A port call is a vessel's planned stay alongside: crew change,
bunkering, cargo, maintenance, shelter or inspection, with exact
cargo, waste and fuel-bunkered quantities. Live calls never overlap
for one vessel, and a named berth at a named port is never promised
to two vessels at once. Purpose quantities are enforced — a fuel
call bunkers fuel (never more than the vessel can carry), a cargo
call moves cargo — and berthing/departure stamps are recorded
against the ETA/ETD plan so turnaround is derived, not asserted.

A marine permit authorises an activity at a site — marine
operations, diving, lifting, cable work, an exclusion zone,
helicopter operations — under an authority reference and a validity
window. Diving, lifting and helicopter permits name the vessel
working them. Activation is second-person approval and never
overlaps another active permit for the same activity and scope
(a site-wide permit blocks a vessel permit and vice versa);
expiry only once validity has actually run out.
"""

from __future__ import annotations

from solvara import entity, errors, marine, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_day, parse_instant, period_seconds
from solvara.units import require_non_negative

PORT_PURPOSES = ("crew_change", "fuel", "cargo", "maintenance", "shelter", "inspection")
PORT_STATUSES = ("scheduled", "berthed", "departed", "cancelled")
PORT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "scheduled": ("berthed", "cancelled"),
    "berthed": ("departed",),
    "departed": (),
    "cancelled": (),
}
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

_PORT_SELECT = (
    "SELECT marine_port_calls.*, marine_vessels.code AS vessel_code,"
    " marine_vessels.fuel_capacity_milli_l AS fuel_capacity_milli_l,"
    " sites.code AS site_code FROM marine_port_calls"
    " JOIN marine_vessels ON marine_vessels.id = marine_port_calls.vessel_id"
    " JOIN sites ON sites.id = marine_vessels.site_id"
)
_PORT_SPEC: entity.Spec = (
    "code",
    ("vessel", "vessel_code"),
    ("site", "site_code"),
    "port_name",
    "berth",
    "purpose",
    "eta_at",
    "etd_at",
    "cargo_on_kg",
    "cargo_off_kg",
    "fuel_bunkered_milli_l",
    entity.milli_field("fuel_bunkered_l", "fuel_bunkered_milli_l"),
    "waste_off_kg",
    "status",
    "created_by",
    "berthed_at",
    "departed_at",
    *entity.SPEC_TAIL,
)
port_call_row = entity.row_lookup(_PORT_SELECT, "marine_port_calls", "port call")


def present_port_call(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PORT_SPEC)
    presented["planned_stay_minutes"] = (
        period_seconds(parse_instant(str(row["eta_at"])), parse_instant(str(row["etd_at"]))) // 60
    )
    presented["cargo_net_kg"] = int(row["cargo_on_kg"]) - int(row["cargo_off_kg"])
    presented["cargo_total_kg"] = int(row["cargo_on_kg"]) + int(row["cargo_off_kg"])
    if row["berthed_at"] and row["departed_at"]:
        presented["turnaround_minutes"] = (
            period_seconds(
                parse_instant(str(row["berthed_at"])), parse_instant(str(row["departed_at"]))
            )
            // 60
        )
    else:
        presented["turnaround_minutes"] = None
    if row["berthed_at"]:
        presented["arrival_delay_minutes"] = (
            period_seconds(parse_instant(str(row["eta_at"])), parse_instant(str(row["berthed_at"])))
            // 60
        )
    else:
        presented["arrival_delay_minutes"] = None
    return presented


get_port_call = entity.derived_presenter(port_call_row, present_port_call)

list_port_calls = entity.presenting_lister(
    "list_port_calls",
    _PORT_SELECT,
    _PORT_SPEC,
    "marine_port_calls.eta_at, marine_port_calls.code",
    (
        ("vessel_code", "marine_vessels.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "marine_port_calls.status", validate.choice_filter(PORT_STATUSES, "status")),
        ("purpose", "marine_port_calls.purpose", validate.choice_filter(PORT_PURPOSES, "purpose")),
        ("port_name", "marine_port_calls.port_name", validate.name_filter("port")),
    ),
    get_port_call,
)


def add_port_call(
    store: Store,
    actor: str,
    *,
    code: str,
    vessel_code: str,
    port_name: str,
    berth: str,
    purpose: str,
    eta_at: str,
    etd_at: str,
    cargo_on_kg: int = 0,
    cargo_off_kg: int = 0,
    fuel_bunkered_milli_l: int = 0,
    waste_off_kg: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    port_name = validate.require_name(port_name, "port", max_len=120)
    berth = validate.require_name(berth, "berth", max_len=60)
    purpose = validate.require_choice(purpose, PORT_PURPOSES, "purpose")
    eta = parse_instant(eta_at, "eta_at")
    etd = parse_instant(etd_at, "etd_at")
    if etd <= eta:
        raise errors.ValidationError(
            f"etd_at {format_instant(etd)} must be after eta_at {format_instant(eta)}",
            code="bad_period",
        )
    require_non_negative(cargo_on_kg, "cargo_on_kg")
    require_non_negative(cargo_off_kg, "cargo_off_kg")
    require_non_negative(fuel_bunkered_milli_l, "fuel_bunkered_l")
    require_non_negative(waste_off_kg, "waste_off_kg")
    if purpose == "fuel" and fuel_bunkered_milli_l == 0:
        raise errors.ValidationError(
            "a fuel port call must bunker a positive quantity",
            code="fuel_quantity_required",
        )
    if purpose == "cargo" and cargo_on_kg + cargo_off_kg == 0:
        raise errors.ValidationError(
            "a cargo port call must move cargo on or off",
            code="cargo_quantity_required",
        )
    note = validate.optional_text(note, "note")
    eta_stamp, etd_stamp = format_instant(eta), format_instant(etd)
    with store.transaction():
        vessel = marine.require_live_vessel(store, vessel_code)
        if fuel_bunkered_milli_l > int(vessel["fuel_capacity_milli_l"]):
            raise errors.ValidationError(
                f"fuel bunkered exceeds vessel {vessel_code}'s tank capacity",
                code="bunkered_exceeds_capacity",
            )
        clash = store.fetch_one(
            "SELECT code FROM marine_port_calls"
            " WHERE vessel_id = ? AND status IN ('scheduled','berthed')"
            " AND eta_at < ? AND ? < etd_at ORDER BY code LIMIT 1",
            (vessel["id"], etd_stamp, eta_stamp),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"port call {code} overlaps live port call {clash['code']}"
                f" for vessel {vessel_code}",
                code="port_call_overlap",
            )
        berth_clash = store.fetch_one(
            "SELECT code FROM marine_port_calls"
            " WHERE lower(port_name) = lower(?) AND lower(berth) = lower(?)"
            " AND status IN ('scheduled','berthed')"
            " AND eta_at < ? AND ? < etd_at ORDER BY code LIMIT 1",
            (port_name, berth, etd_stamp, eta_stamp),
        )
        if berth_clash is not None:
            raise errors.ConflictError(
                f"berth {berth} at {port_name} is already promised to"
                f" port call {berth_clash['code']} in that window",
                code="berth_conflict",
            )
        return entity.create_row(
            store,
            actor,
            table="marine_port_calls",
            label="port call",
            values={
                "code": code,
                "vessel_id": vessel["id"],
                "port_name": port_name,
                "berth": berth,
                "purpose": purpose,
                "eta_at": eta_stamp,
                "etd_at": etd_stamp,
                "cargo_on_kg": cargo_on_kg,
                "cargo_off_kg": cargo_off_kg,
                "fuel_bunkered_milli_l": fuel_bunkered_milli_l,
                "waste_off_kg": waste_off_kg,
                "status": "scheduled",
                "created_by": actor,
                "note": note,
            },
            audit_action="portcall.add",
            entity="marine_port_call",
            detail=f"{purpose} at {port_name} berth {berth} for {vessel_code}",
            present_row=lambda s, c: get_port_call(s, c),
        )


def set_port_call_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    at: str | None = None,
) -> Payload:
    """scheduled -> berthed -> departed, stamps against the plan."""
    target = validate.require_choice(status, PORT_STATUSES, "status")
    stamp = format_instant(parse_instant(at, "at")) if at else None
    with store.transaction():
        row = port_call_row(store, code)
        entity.check_transition("port call", code, str(row["status"]), target, PORT_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "berthed":
            berthed_at = stamp or str(row["eta_at"])
            if berthed_at < str(row["eta_at"]):
                raise errors.ValidationError(
                    f"berthed_at {berthed_at} precedes eta_at {row['eta_at']}",
                    code="berthed_before_eta",
                )
            extra = {"berthed_at": berthed_at}
        if target == "departed":
            departed_at = stamp or str(row["etd_at"])
            if departed_at < str(row["berthed_at"]):
                raise errors.ValidationError(
                    f"departed_at {departed_at} precedes berthed_at {row['berthed_at']}",
                    code="departed_before_berthed",
                )
            extra = {"departed_at": departed_at}
        entity.apply_status_change(
            store,
            actor,
            table="marine_port_calls",
            label="port call",
            row=row,
            target=target,
            transitions=PORT_TRANSITIONS,
            audit_action="portcall.status",
            entity="marine_port_call",
            extra=extra,
        )
        return get_port_call(store, code)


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
