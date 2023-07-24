"""Recycler contracts, end-of-life batches and material composition.

Circularity starts with a contract: a named recycler at a permitted
facility, scoped to panels, turbines or both, with a recovery-rate
target in basis points, an exact gate fee per tonne and a flag for
whether the facility may take hazardous fractions. A contract is
drafted, approved by a second person, then active; suspension pauses
new assignments without stranding batches already in transit, and
termination is refused while batches are still moving or processing.

An end-of-life batch is a counted, weighed lot of retired hardware
from one site (optionally one asset): panels, blades, nacelles,
inverters, batteries or mounting. Its input mass is always derived
as ``unit_count * unit_mass_grams`` in integer grams, never stored,
so the mass balance every later record is judged against cannot
drift from the weighed units. Batches move collected -> stored ->
in_transit -> at_recycler -> processing -> processed -> closed, with
quarantine reachable from any live state and cancellation only before
dispatch. Closing is a second-person decision gated on a complete
mass balance, no open custody transfer and no open hazardous lot.

Composition lines declare what a batch is made of (glass, silicon,
silver, copper, steel, blade composite, ...) in exact grams. The
declared composition may never exceed the input mass, and material
recovery is later capped per material by the declared line, so a
recycler cannot report recovering more silver than the batch held.
"""

from __future__ import annotations

from solvara import assets, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import (
    format_cents,
    format_kg,
    mass_value_cents,
    require_bp,
    require_non_negative,
)

CONTRACT_SCOPES = ("panel", "turbine", "both")
CONTRACT_STATUSES = ("draft", "active", "suspended", "expired", "terminated")
SOURCE_KINDS = (
    "panel",
    "turbine_blade",
    "turbine_nacelle",
    "inverter",
    "battery",
    "mounting",
    "other",
)
ORIGINS = ("end_of_life", "repowering", "damage", "decommissioning")
BATCH_STATUSES = (
    "collected",
    "stored",
    "in_transit",
    "at_recycler",
    "processing",
    "processed",
    "quarantined",
    "closed",
    "cancelled",
)
MATERIALS = (
    "glass",
    "silicon",
    "silver",
    "copper",
    "steel",
    "blade_composite",
    "aluminium",
    "plastic",
    "hazardous",
    "residue",
    "other",
)
COMPOSITION_STATUSES = ("declared", "verified")

CONTRACT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active",),
    "active": ("suspended", "expired", "terminated"),
    "suspended": ("active", "expired", "terminated"),
    "expired": (),
    "terminated": (),
}
BATCH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "collected": ("stored", "quarantined", "cancelled"),
    "stored": ("in_transit", "quarantined", "cancelled"),
    "in_transit": ("at_recycler", "quarantined"),
    "at_recycler": ("processing", "quarantined"),
    "processing": ("processed", "quarantined"),
    "processed": ("closed", "quarantined"),
    "quarantined": ("stored", "at_recycler", "processing", "cancelled"),
    "closed": (),
    "cancelled": (),
}
COMPOSITION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "declared": ("verified",),
    "verified": (),
}

# Which asset kinds a source kind may be retired from, when an asset
# is named. Mounting and other hardware may hang off any asset.
SOURCE_ASSET_KINDS: dict[str, tuple[str, ...]] = {
    "panel": ("solar_array",),
    "turbine_blade": ("wind_turbine",),
    "turbine_nacelle": ("wind_turbine",),
    "inverter": ("inverter",),
    "battery": ("battery",),
    "mounting": assets.ASSET_KINDS,
    "other": assets.ASSET_KINDS,
}
# Which contract scopes may take each source kind.
SOURCE_SCOPES: dict[str, tuple[str, ...]] = {
    "panel": ("panel", "both"),
    "inverter": ("panel", "both"),
    "turbine_blade": ("turbine", "both"),
    "turbine_nacelle": ("turbine", "both"),
    "battery": ("panel", "turbine", "both"),
    "mounting": ("panel", "turbine", "both"),
    "other": ("panel", "turbine", "both"),
}
# Dispositions that count as recovered material in the recovery rate.
RECOVERED_DISPOSITIONS = ("reused", "recycled")
# A batch may close once at most this share of input is unaccounted:
# weighbridge and moisture losses are real, a missing tenth is not.
CLOSE_TOLERANCE_BP = 200


def batch_input_grams(row: Row) -> int:
    """Input mass of a batch row: units times unit mass, exact grams."""
    return int(row["unit_count"]) * int(row["unit_mass_grams"])


def mass_balance(store: Store, batch_id: object) -> dict[str, int]:
    """Accounted mass of one batch by recovery state and disposition.

    Recorded (unverified) recovery counts toward the balance cap so
    two clerks cannot each book the same glass; only verified
    recovery counts toward the recovery rate and certificates.
    Rejected recovery counts toward neither.
    """
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " COALESCE(SUM(CASE WHEN status IN ('recorded','verified')"
            "   THEN mass_grams END), 0) AS accounted_grams,"
            " COALESCE(SUM(CASE WHEN status = 'verified'"
            "   THEN mass_grams END), 0) AS verified_grams,"
            " COALESCE(SUM(CASE WHEN status = 'verified'"
            "   AND disposition IN ('reused','recycled')"
            "   THEN mass_grams END), 0) AS recovered_grams,"
            " COALESCE(SUM(CASE WHEN status = 'verified'"
            "   AND disposition = 'landfill' THEN mass_grams END), 0)"
            "   AS landfill_grams,"
            " COALESCE(SUM(CASE WHEN status = 'verified'"
            "   AND disposition = 'energy_recovery' THEN mass_grams END), 0)"
            "   AS energy_grams,"
            " COALESCE(SUM(CASE WHEN status = 'verified'"
            "   AND disposition = 'hazardous_treatment'"
            "   THEN mass_grams END), 0) AS hazardous_grams,"
            " COALESCE(SUM(CASE WHEN status = 'verified'"
            "   THEN value_cents END), 0) AS verified_value_cents,"
            " COALESCE(SUM(CASE WHEN status = 'recorded'"
            "   THEN mass_grams END), 0) AS recorded_grams"
            " FROM material_recoveries WHERE batch_id = ?",
            (batch_id,),
        )
    )
    return {key: int(totals[key]) for key in totals}


# ---------------------------------------------------------------- contracts
_CONTRACT_SELECT = "SELECT * FROM recycling_contracts"
_CONTRACT_SPEC: entity.Spec = (
    "code",
    "recycler",
    "facility",
    "permit_ref",
    "scope",
    "starts_on",
    "ends_on",
    "target_recovery_bp",
    entity.bp_field("target_recovery_percent", "target_recovery_bp"),
    "gate_fee_cents_per_tonne",
    entity.cents_field("gate_fee_per_tonne", "gate_fee_cents_per_tonne"),
    entity.bool_field("hazardous_licensed"),
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
contract_row = entity.row_lookup(_CONTRACT_SELECT, "recycling_contracts", "recycling contract")


def present_contract(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CONTRACT_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM eol_batches WHERE contract_id = ?)"
            "   AS batch_count,"
            " (SELECT COUNT(*) FROM eol_batches WHERE contract_id = ?"
            "   AND status IN ('in_transit','at_recycler','processing'))"
            "   AS live_batches,"
            " (SELECT COUNT(*) FROM recycled_certificates"
            "   WHERE contract_id = ? AND status != 'revoked')"
            "   AS certificate_count,"
            " (SELECT COALESCE(SUM(unit_count * unit_mass_grams), 0)"
            "   FROM eol_batches WHERE contract_id = ?"
            "   AND status NOT IN ('cancelled')) AS input_grams",
            (row["id"],) * 4,
        )
    )
    presented["batch_count"] = int(totals["batch_count"])
    presented["live_batches"] = int(totals["live_batches"])
    presented["certificate_count"] = int(totals["certificate_count"])
    presented["input_grams"] = int(totals["input_grams"])
    presented["input_kg"] = format_kg(int(totals["input_grams"]))
    presented["gate_fee_exposure_cents"] = mass_value_cents(
        int(totals["input_grams"]), int(row["gate_fee_cents_per_tonne"])
    )
    return presented


get_contract = entity.derived_presenter(contract_row, present_contract)

list_contracts = entity.presenting_lister(
    "list_contracts",
    _CONTRACT_SELECT,
    _CONTRACT_SPEC,
    "recycling_contracts.code",
    (
        (
            "status",
            "recycling_contracts.status",
            validate.choice_filter(CONTRACT_STATUSES, "status"),
        ),
        ("scope", "recycling_contracts.scope", validate.choice_filter(CONTRACT_SCOPES, "scope")),
        ("recycler", "recycling_contracts.recycler", validate.name_filter("recycler")),
    ),
    get_contract,
)


def add_contract(
    store: Store,
    actor: str,
    *,
    code: str,
    recycler: str,
    facility: str,
    permit_ref: str,
    scope: str,
    starts_on: str,
    ends_on: str,
    target_recovery_bp: int,
    gate_fee_cents_per_tonne: int = 0,
    hazardous_licensed: bool = False,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    recycler = validate.require_name(recycler, "recycler", max_len=120)
    facility = validate.require_name(facility, "facility", max_len=160)
    permit_ref = validate.require_name(permit_ref, "permit_ref", max_len=80)
    scope = validate.require_choice(scope, CONTRACT_SCOPES, "scope")
    require_bp(target_recovery_bp, "target_recovery", positive=True)
    require_non_negative(gate_fee_cents_per_tonne, "gate_fee_per_tonne")
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    if ends <= starts:
        raise errors.ValidationError(
            f"ends_on {ends} must be after starts_on {starts}", code="bad_period"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        return entity.create_row(
            store,
            actor,
            table="recycling_contracts",
            label="recycling contract",
            values={
                "code": code,
                "recycler": recycler,
                "facility": facility,
                "permit_ref": permit_ref,
                "scope": scope,
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "target_recovery_bp": target_recovery_bp,
                "gate_fee_cents_per_tonne": gate_fee_cents_per_tonne,
                "hazardous_licensed": int(hazardous_licensed),
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="recycler.add",
            entity="recycling_contract",
            detail=(
                f"{recycler} {scope} target {target_recovery_bp} bp"
                f" gate fee {format_cents(gate_fee_cents_per_tonne)}/t"
                f" {starts}..{ends}"
            ),
            present_row=lambda s, c: get_contract(s, c),
        )


def set_contract_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> active (second-person approval) -> suspended/expired/terminated."""
    target = validate.require_choice(status, CONTRACT_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = contract_row(store, code)
        entity.check_transition(
            "recycling contract", code, str(row["status"]), target, CONTRACT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active" and row["status"] == "draft":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"recycling contract {code} was drafted by {actor};"
                " a second person must approve it",
            )
            if day < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"approval on {day} precedes contract start {row['starts_on']}",
                    code="approved_before_start",
                )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "terminated":
            live = store.fetch_one(
                "SELECT code FROM eol_batches WHERE contract_id = ?"
                " AND status IN ('in_transit','at_recycler','processing')"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise errors.ConflictError(
                    f"recycling contract {code} still has live batch"
                    f" {live['code']}; finish or quarantine it first",
                    code="contract_batches_live",
                )
        entity.apply_status_change(
            store,
            actor,
            table="recycling_contracts",
            label="recycling contract",
            row=row,
            target=target,
            transitions=CONTRACT_TRANSITIONS,
            audit_action="recycler.status",
            entity="recycling_contract",
            extra=extra,
            expires_on=str(row["ends_on"]),
        )
        return get_contract(store, code)


def require_active_contract(store: Store, code: str, on: str) -> Row:
    """Contract row usable for new work on ``on``: active and in term."""
    row = contract_row(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"recycling contract {code} is {row['status']}, not active",
            code="contract_not_active",
        )
    if not str(row["starts_on"]) <= on < str(row["ends_on"]):
        raise errors.ConflictError(
            f"recycling contract {code} runs {row['starts_on']}..{row['ends_on']};"
            f" {on} is outside its term",
            code="contract_out_of_term",
        )
    return row
