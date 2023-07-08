"""End-of-life batches and their declared material composition.

A batch is retired hardware counted and weighed at one site. It is
assigned to an active recycler contract whose scope covers its
source kind (and which is hazardous-licensed when the batch already
carries hazardous lots), then travels the custody chain in
``recycling_ops``. Direct status moves here cover storage,
quarantine and the processing states; dispatch and receipt move the
batch through custody transfers so the chain of custody and the
batch state can never disagree. Closing needs a second person, a
mass balance accounted to within tolerance, and no open custody or
hazardous lot.

Composition lines cap later recovery per material. Declaring more
composition than the batch weighs, or a second line for one material,
is refused; verification is a second-person act.
"""

from __future__ import annotations

from solvara import assets, entity, errors, recycling, validate
from solvara.recycling import (
    BATCH_STATUSES,
    BATCH_TRANSITIONS,
    CLOSE_TOLERANCE_BP,
    ORIGINS,
    SOURCE_ASSET_KINDS,
    SOURCE_KINDS,
    SOURCE_SCOPES,
    batch_input_grams,
    mass_balance,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_kg, ratio_bp, require_positive

_BATCH_SELECT = (
    "SELECT eol_batches.*, sites.code AS site_code,"
    " assets.code AS asset_code,"
    " recycling_contracts.code AS contract_code,"
    " recycling_contracts.target_recovery_bp AS contract_target_bp,"
    " recycling_contracts.gate_fee_cents_per_tonne AS gate_fee_cents"
    " FROM eol_batches"
    " JOIN sites ON sites.id = eol_batches.site_id"
    " LEFT JOIN assets ON assets.id = eol_batches.asset_id"
    " LEFT JOIN recycling_contracts"
    "   ON recycling_contracts.id = eol_batches.contract_id"
)
_BATCH_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("asset", "asset_code"),
    ("contract", "contract_code"),
    "source_kind",
    "origin",
    "unit_count",
    "unit_mass_grams",
    entity.kg_field("unit_mass_kg", "unit_mass_grams"),
    "retired_on",
    "assigned_on",
    "status",
    "created_by",
    "closed_by",
    "closed_on",
    *entity.SPEC_TAIL,
)
batch_row = entity.row_lookup(_BATCH_SELECT, "eol_batches", "eol batch")


def present_batch(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _BATCH_SPEC)
    input_grams = batch_input_grams(row)
    balance = mass_balance(store, row["id"])
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COALESCE(SUM(expected_mass_grams), 0)"
            "   FROM batch_compositions WHERE batch_id = ?)"
            "   AS composition_grams,"
            " (SELECT COUNT(*) FROM custody_transfers WHERE batch_id = ?"
            "   AND status IN ('prepared','dispatched')) AS open_custody,"
            " (SELECT COUNT(*) FROM hazardous_lots WHERE batch_id = ?"
            "   AND status NOT IN ('treated','disposed')) AS open_hazardous,"
            " (SELECT COUNT(*) FROM recycled_certificates"
            "   WHERE batch_id = ? AND status != 'revoked')"
            "   AS certificate_count",
            (row["id"],) * 4,
        )
    )
    accounted = balance["accounted_grams"]
    presented["input_mass_grams"] = input_grams
    presented["input_mass_kg"] = format_kg(input_grams)
    presented["composition_grams"] = int(counts["composition_grams"])
    presented["composition_bp"] = ratio_bp(int(counts["composition_grams"]), input_grams)
    presented["accounted_grams"] = accounted
    presented["accounted_bp"] = ratio_bp(accounted, input_grams)
    presented["unaccounted_grams"] = input_grams - accounted
    presented["verified_grams"] = balance["verified_grams"]
    presented["recovered_grams"] = balance["recovered_grams"]
    presented["recovered_kg"] = format_kg(balance["recovered_grams"])
    presented["recovery_rate_bp"] = ratio_bp(balance["recovered_grams"], input_grams)
    presented["landfill_grams"] = balance["landfill_grams"]
    presented["diversion_bp"] = ratio_bp(
        balance["verified_grams"] - balance["landfill_grams"], input_grams
    )
    presented["verified_value_cents"] = balance["verified_value_cents"]
    presented["open_custody"] = int(counts["open_custody"])
    presented["open_hazardous"] = int(counts["open_hazardous"])
    presented["certificate_count"] = int(counts["certificate_count"])
    target = row["contract_target_bp"]
    presented["contract_target_bp"] = int(target) if target is not None else None
    rate = presented["recovery_rate_bp"]
    presented["meets_target"] = (
        bool(rate is not None and target is not None and int(rate) >= int(target))
        if target is not None
        else None
    )
    return presented


get_batch = entity.derived_presenter(batch_row, present_batch)

list_batches = entity.presenting_lister(
    "list_batches",
    _BATCH_SELECT,
    _BATCH_SPEC,
    "eol_batches.retired_on, eol_batches.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("contract_code", "recycling_contracts.code", validate.optional_code),
        ("status", "eol_batches.status", validate.choice_filter(BATCH_STATUSES, "status")),
        (
            "source_kind",
            "eol_batches.source_kind",
            validate.choice_filter(SOURCE_KINDS, "source_kind"),
        ),
        ("origin", "eol_batches.origin", validate.choice_filter(ORIGINS, "origin")),
    ),
    get_batch,
)


def add_batch(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    source_kind: str,
    origin: str,
    unit_count: int,
    unit_mass_grams: int,
    retired_on: str,
    asset_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    source_kind = validate.require_choice(source_kind, SOURCE_KINDS, "source_kind")
    origin = validate.require_choice(origin, ORIGINS, "origin")
    require_positive(unit_count, "unit_count")
    require_positive(unit_mass_grams, "unit_mass_kg")
    retired = parse_day(retired_on, "retired_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site, asset_id = assets.resolve_site_asset(store, site_code, asset_code)
        if site["status"] == "decommissioned" and origin != "decommissioning":
            raise errors.ConflictError(
                f"site {site_code} is decommissioned; only decommissioning"
                " batches may be collected there",
                code="site_closed",
            )
        if asset_code is not None:
            asset = assets.get_asset_row(store, asset_code)
            if asset["kind"] not in SOURCE_ASSET_KINDS[source_kind]:
                raise errors.ValidationError(
                    f"{source_kind} batches cannot be retired from a"
                    f" {asset['kind']} asset ({asset_code})",
                    code="source_asset_mismatch",
                )
            if asset["status"] == "planned":
                raise errors.ConflictError(
                    f"asset {asset_code} is still planned; nothing to retire",
                    code="asset_not_installed",
                )
        return entity.create_row(
            store,
            actor,
            table="eol_batches",
            label="eol batch",
            values={
                "code": code,
                "site_id": site["id"],
                "asset_id": asset_id,
                "source_kind": source_kind,
                "origin": origin,
                "unit_count": unit_count,
                "unit_mass_grams": unit_mass_grams,
                "retired_on": retired.isoformat(),
                "status": "collected",
                "created_by": actor,
                "note": note,
            },
            audit_action="eolbatch.add",
            entity="eol_batch",
            detail=(
                f"{unit_count} x {source_kind} ({origin})"
                f" {format_kg(unit_count * unit_mass_grams)} kg at {site_code}"
            ),
            present_row=lambda s, c: get_batch(s, c),
        )


def assign_batch(
    store: Store, actor: str, code: str, *, contract_code: str, on: str | None = None
) -> Payload:
    """Assign (or reassign before dispatch) an active recycler contract."""
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = batch_row(store, code)
        if row["status"] not in ("collected", "stored", "quarantined"):
            raise errors.ConflictError(
                f"eol batch {code} is {row['status']}; assignment is only"
                " possible before dispatch",
                code="batch_not_assignable",
            )
        if day < str(row["retired_on"]):
            raise errors.ValidationError(
                f"assignment on {day} precedes retirement {row['retired_on']}",
                code="assigned_before_retirement",
            )
        contract = recycling.require_active_contract(store, contract_code, day)
        if contract["scope"] not in SOURCE_SCOPES[str(row["source_kind"])]:
            raise errors.ConflictError(
                f"recycling contract {contract_code} scope {contract['scope']}"
                f" does not cover {row['source_kind']} batches",
                code="contract_scope_mismatch",
            )
        hazardous = store.fetch_one(
            "SELECT code FROM hazardous_lots WHERE batch_id = ?"
            " AND status NOT IN ('treated','disposed') ORDER BY code LIMIT 1",
            (row["id"],),
        )
        if hazardous is not None and not int(contract["hazardous_licensed"]):
            raise errors.ConflictError(
                f"eol batch {code} carries hazardous lot {hazardous['code']};"
                f" contract {contract_code} is not hazardous-licensed",
                code="contract_not_hazardous_licensed",
            )
        entity.update_row(
            store,
            "eol_batches",
            row["id"],
            {"contract_id": contract["id"], "assigned_on": day},
        )
        store.audit(
            actor,
            "eolbatch.assign",
            "eol_batch",
            code,
            f"assigned to {contract_code} on {day}",
        )
        return get_batch(store, code)


def _close_guard(store: Store, row: Row) -> None:
    balance = mass_balance(store, row["id"])
    input_grams = batch_input_grams(row)
    accounted_bp = ratio_bp(balance["accounted_grams"], input_grams) or 0
    if accounted_bp < 10_000 - CLOSE_TOLERANCE_BP:
        raise errors.ConflictError(
            f"eol batch {row['code']} mass balance accounts for"
            f" {format_kg(balance['accounted_grams'])} of"
            f" {format_kg(input_grams)} kg ({accounted_bp} bp); closing"
            f" needs at least {10_000 - CLOSE_TOLERANCE_BP} bp accounted",
            code="mass_balance_incomplete",
        )
    if balance["recorded_grams"]:
        raise errors.ConflictError(
            f"eol batch {row['code']} still has unverified recovery;"
            " verify or reject it before closing",
            code="recovery_unverified",
        )
    for table, label, error in (
        ("custody_transfers", "open custody transfer", "custody_open"),
        ("hazardous_lots", "open hazardous lot", "hazardous_open"),
    ):
        status_clause = (
            "status IN ('prepared','dispatched')"
            if table == "custody_transfers"
            else "status NOT IN ('treated','disposed')"
        )
        found = store.fetch_one(
            f"SELECT code FROM {table} WHERE batch_id = ?"  # noqa: S608
            f" AND {status_clause} ORDER BY code LIMIT 1",
            (row["id"],),
        )
        if found is not None:
            raise errors.ConflictError(
                f"eol batch {row['code']} still has {label} {found['code']}",
                code=error,
            )


def set_batch_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """Move a batch; dispatch/receipt belong to custody, close is gated."""
    target = validate.require_choice(status, BATCH_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = batch_row(store, code)
        entity.check_transition("eol batch", code, str(row["status"]), target, BATCH_TRANSITIONS)
        if target in ("in_transit", "at_recycler"):
            raise errors.ConflictError(
                f"eol batch {code} reaches {target} through a custody"
                " transfer, not a direct status move",
                code="custody_required",
            )
        if target == "processing" and row["contract_id"] is None:
            raise errors.ConflictError(
                f"eol batch {code} has no recycler contract assigned",
                code="contract_required",
            )
        if target == "cancelled" and store.fetch_one(
            "SELECT code FROM custody_transfers WHERE batch_id = ?"
            " AND status IN ('prepared','dispatched') LIMIT 1",
            (row["id"],),
        ):
            raise errors.ConflictError(
                f"eol batch {code} has an open custody transfer;" " cancel or complete it first",
                code="custody_open",
            )
        extra: dict[str, object] = {}
        if target == "closed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"eol batch {code} was collected by {actor};" " a second person must close it",
            )
            if day < str(row["retired_on"]):
                raise errors.ValidationError(
                    f"closing on {day} precedes retirement {row['retired_on']}",
                    code="closed_before_retirement",
                )
            _close_guard(store, row)
            extra = {"closed_by": actor, "closed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="eol_batches",
            label="eol batch",
            row=row,
            target=target,
            transitions=BATCH_TRANSITIONS,
            audit_action="eolbatch.status",
            entity="eol_batch",
            extra=extra,
        )
        return get_batch(store, code)
