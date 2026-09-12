"""End-of-life batches and their declared material composition.

Split from ``recycling_batches`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``recycling_batches``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.recycling import (
    BATCH_STATUSES,
    ORIGINS,
    SOURCE_KINDS,
    batch_input_grams,
    mass_balance,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_kg, ratio_bp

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
