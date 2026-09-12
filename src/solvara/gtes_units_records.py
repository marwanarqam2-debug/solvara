"""Grid thermal storage units: the envelope itself.

Split from ``gtes_units`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``gtes_units``, which
import surface.
"""

from __future__ import annotations

from solvara import entity
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

MEDIA = (
    "molten_nitrate_salt",
    "molten_chloride_salt",
    "rock_bed",
    "concrete_block",
    "ceramic_brick",
)
UNIT_STATUSES = ("draft", "approved", "operating", "suspended", "retired")
UNIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "retired"),
    "approved": ("operating", "retired"),
    "operating": ("suspended", "retired"),
    "suspended": ("operating", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "approved", "operating", "suspended")
MIN_DURATION_HOURS = 2
MAX_DURATION_HOURS = 200

_SELECT = (
    "SELECT gtes_units.*, sites.code AS site_code,"
    " sites.status AS site_status FROM gtes_units"
    " JOIN sites ON sites.id = gtes_units.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "medium",
    "status",
    "permit_ref",
    "capacity_wh",
    entity.kwh_field("capacity_kwh", "capacity_wh"),
    "charge_rate_w",
    entity.kw_field("charge_rate_kw", "charge_rate_w"),
    "discharge_rate_w",
    entity.kw_field("discharge_rate_kw", "discharge_rate_w"),
    "hot_temp_c",
    "cold_temp_c",
    "heat_loss_cap_bp",
    entity.bp_field("heat_loss_cap_percent_day", "heat_loss_cap_bp"),
    "roundtrip_target_bp",
    entity.bp_field("roundtrip_target_percent", "roundtrip_target_bp"),
    "starts_on",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
unit_row = entity.row_lookup(_SELECT, "gtes_units", "thermal storage unit", "gtes_unit_not_found")


def child_totals(store: Store, unit_id: object) -> Row:
    """Cycle, audit, check and test aggregates from live rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM gtes_cycles WHERE unit_id = ?"
            "   AND status = 'verified') AS verified_cycles,"
            " (SELECT COUNT(*) FROM gtes_cycles WHERE unit_id = ?"
            "   AND status = 'recorded') AS unverified_cycles,"
            " (SELECT COALESCE(SUM(charged_wh), 0) FROM gtes_cycles"
            "   WHERE unit_id = ? AND status = 'verified')"
            "   AS charged_wh,"
            " (SELECT COALESCE(SUM(discharged_wh), 0) FROM gtes_cycles"
            "   WHERE unit_id = ? AND status = 'verified')"
            "   AS discharged_wh,"
            " (SELECT COUNT(*) FROM gtes_audits WHERE unit_id = ?"
            "   AND status = 'verified') AS verified_audits,"
            " (SELECT COUNT(*) FROM gtes_audits WHERE unit_id = ?"
            "   AND status = 'recorded') AS unverified_audits,"
            " (SELECT COUNT(*) FROM gtes_checks WHERE unit_id = ?"
            "   AND status = 'passed') AS passed_checks,"
            " (SELECT COUNT(*) FROM gtes_checks WHERE unit_id = ?"
            "   AND status = 'failed') AS failed_checks,"
            " (SELECT COUNT(*) FROM gtes_checks WHERE unit_id = ?"
            "   AND status = 'recorded') AS undecided_checks,"
            " (SELECT COUNT(*) FROM gtes_tests WHERE unit_id = ?"
            "   AND status = 'verified') AS verified_tests,"
            " (SELECT COUNT(*) FROM gtes_tests WHERE unit_id = ?"
            "   AND status = 'recorded') AS unverified_tests",
            (unit_id,) * 11,
        )
    )


def latest_verified_audit(store: Store, unit_id: object) -> Row | None:
    return store.fetch_one(
        "SELECT * FROM gtes_audits WHERE unit_id = ?"
        " AND status = 'verified' ORDER BY audit_on DESC, code DESC LIMIT 1",
        (unit_id,),
    )


def latest_verified_test(store: Store, unit_id: object) -> Row | None:
    return store.fetch_one(
        "SELECT * FROM gtes_tests WHERE unit_id = ?"
        " AND status = 'verified' ORDER BY tested_on DESC, code DESC LIMIT 1",
        (unit_id,),
    )


def latest_decided_check(store: Store, unit_id: object) -> Row | None:
    return store.fetch_one(
        "SELECT * FROM gtes_checks WHERE unit_id = ?"
        " AND status IN ('passed','failed')"
        " ORDER BY checked_on DESC, code DESC LIMIT 1",
        (unit_id,),
    )


def heat_loss_bp_per_day(audit: Row) -> int:
    """Standing loss as basis points of stored heat per day."""
    loss = int(audit["start_wh"]) - int(audit["end_wh"])
    return loss * 10_000 * 24_000 // (int(audit["start_wh"]) * int(audit["hold_hours_milli"]))


def present_unit(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = child_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "verified_cycles",
            "unverified_cycles",
            "charged_wh",
            "discharged_wh",
            "verified_audits",
            "unverified_audits",
            "passed_checks",
            "failed_checks",
            "undecided_checks",
            "verified_tests",
            "unverified_tests",
        )
    )
    capacity = int(row["capacity_wh"])
    presented["charge_duration_hours_milli"] = capacity * 1000 // int(row["charge_rate_w"])
    presented["discharge_duration_hours_milli"] = capacity * 1000 // int(row["discharge_rate_w"])
    presented["temp_swing_c"] = int(row["hot_temp_c"]) - int(row["cold_temp_c"])
    presented["roundtrip_bp"] = ratio_bp(int(totals["discharged_wh"]), int(totals["charged_wh"]))
    presented["equivalent_full_cycles_milli"] = int(totals["discharged_wh"]) * 1000 // capacity
    audit = latest_verified_audit(store, row["id"])
    presented["latest_heat_loss_bp_day"] = heat_loss_bp_per_day(audit) if audit else None
    presented["latest_audit_on"] = audit["audit_on"] if audit else None
    test = latest_verified_test(store, row["id"])
    presented["tested_capacity_bp"] = (
        ratio_bp(int(test["discharged_wh"]), capacity) if test else None
    )
    presented["latest_test_on"] = test["tested_on"] if test else None
    check = latest_decided_check(store, row["id"])
    presented["latest_check_status"] = check["status"] if check else None
    presented["latest_check_on"] = check["checked_on"] if check else None
    return presented
