"""CCUS MRV reports, split from ccus_credits.

An MRV report states reported injected/leaked grams for one
storage site and month; ledger figures derive beside it,
variance is exact basis points, and verification is
second-person, refused beyond tolerance. Re-exported from
ccus_credits.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.ccus_storage import require_live_storage
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_month
from solvara.units import ratio_bp, require_non_negative

MRV_STATUSES = ("draft", "submitted", "verified", "rejected")
MRV_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("submitted", "rejected"),
    "submitted": ("verified", "rejected"),
    "verified": (),
    "rejected": (),
}

_MRV_SELECT = (
    "SELECT ccus_mrv_reports.*, ccus_storage_sites.code AS storage_code"
    " FROM ccus_mrv_reports"
    " JOIN ccus_storage_sites ON ccus_storage_sites.id = ccus_mrv_reports.storage_id"
)
_MRV_SPEC: entity.Spec = (
    "code",
    ("storage", "storage_code"),
    "period",
    "reported_injected_grams",
    entity.tonnes_field("reported_injected_tonnes", "reported_injected_grams"),
    "reported_leaked_grams",
    entity.tonnes_field("reported_leaked_tonnes", "reported_leaked_grams"),
    "tolerance_bp",
    entity.bp_field("tolerance_percent", "tolerance_bp"),
    "verifier",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
mrv_row = entity.row_lookup(_MRV_SELECT, "ccus_mrv_reports", "MRV report")


def _ledger_grams(store: Store, storage_id: object, period: str) -> tuple[int, int]:
    start, end = parse_month(period, "period")
    row = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COALESCE(SUM(quantity_grams), 0) FROM ccus_injections"
            "   JOIN ccus_injection_wells"
            "     ON ccus_injection_wells.id = ccus_injections.well_id"
            "   WHERE ccus_injection_wells.storage_id = ?"
            "   AND ccus_injections.status IN ('confirmed','locked')"
            "   AND ccus_injections.injected_on >= ?"
            "   AND ccus_injections.injected_on < ?) AS injected,"
            " (SELECT COALESCE(SUM(estimated_grams), 0)"
            "   FROM ccus_leakage_events WHERE storage_id = ?"
            "   AND detected_on >= ? AND detected_on < ?) AS leaked",
            (
                storage_id,
                start.isoformat(),
                end.isoformat(),
                storage_id,
                start.isoformat(),
                end.isoformat(),
            ),
        )
    )
    return int(row["injected"]), int(row["leaked"])


def present_mrv(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _MRV_SPEC)
    injected, leaked = _ledger_grams(store, row["storage_id"], str(row["period"]))
    presented["ledger_injected_grams"] = injected
    presented["ledger_leaked_grams"] = leaked
    variance = abs(int(row["reported_injected_grams"]) - injected) + abs(
        int(row["reported_leaked_grams"]) - leaked
    )
    presented["variance_grams"] = variance
    presented["variance_bp"] = ratio_bp(variance, injected + leaked)
    variance_bp = presented["variance_bp"]
    presented["within_tolerance"] = variance == 0 or (
        isinstance(variance_bp, int) and variance_bp <= int(row["tolerance_bp"])
    )
    return presented


get_mrv = entity.derived_presenter(mrv_row, present_mrv)
list_mrv = entity.presenting_lister(
    "list_mrv",
    _MRV_SELECT,
    _MRV_SPEC,
    "ccus_mrv_reports.period, ccus_mrv_reports.code",
    (
        ("storage_code", "ccus_storage_sites.code", validate.optional_code),
        ("status", "ccus_mrv_reports.status", validate.choice_filter(MRV_STATUSES, "status")),
    ),
    get_mrv,
)


def add_mrv(
    store: Store,
    actor: str,
    *,
    code: str,
    storage_code: str,
    period: str,
    reported_injected_grams: int,
    reported_leaked_grams: int,
    tolerance_bp: int,
    verifier: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    parse_month(period, "period")
    require_non_negative(reported_injected_grams, "reported_injected")
    require_non_negative(reported_leaked_grams, "reported_leaked")
    if not 0 <= tolerance_bp <= 5000:
        raise errors.ValidationError(
            "tolerance must be between 0% and 50%", code="tolerance_out_of_range"
        )
    verifier = validate.optional_text(verifier, "verifier", max_len=160)
    note = validate.optional_text(note, "note")
    with store.transaction():
        storage = require_live_storage(store, storage_code)
        existing = store.fetch_one(
            "SELECT code FROM ccus_mrv_reports WHERE storage_id = ?"
            " AND period = ? AND status != 'rejected'",
            (storage["id"], period),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"storage site {storage_code} already has MRV report"
                f" {existing['code']} for {period}",
                code="mrv_report_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="ccus_mrv_reports",
            label="MRV report",
            values={
                "code": code,
                "storage_id": storage["id"],
                "period": period,
                "reported_injected_grams": reported_injected_grams,
                "reported_leaked_grams": reported_leaked_grams,
                "tolerance_bp": tolerance_bp,
                "verifier": verifier,
                "status": "draft",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="ccusmrv.add",
            entity="ccus_mrv_report",
            detail=f"MRV {period} for {storage_code}",
            present_row=lambda s, c: get_mrv(s, c),
        )


def set_mrv_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> submitted -> verified (second person, in tolerance)."""
    target = validate.require_choice(status, MRV_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = mrv_row(store, code)
        entity.check_transition("MRV report", code, str(row["status"]), target, MRV_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "verified":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"MRV report {code} was recorded by {actor};" " a second person must verify it",
            )
            _start, end = parse_month(str(row["period"]), "period")
            if day < end.isoformat():
                raise errors.ValidationError(
                    f"verified_on {day} precedes period end {end.isoformat()}",
                    code="verified_before_period_end",
                )
            presented = present_mrv(store, row)
            if not presented["within_tolerance"]:
                raise errors.ConflictError(
                    f"MRV report {code} variance {presented['variance_bp']} bp"
                    f" exceeds tolerance {row['tolerance_bp']} bp",
                    code="mrv_variance_exceeds_tolerance",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ccus_mrv_reports",
            label="MRV report",
            row=row,
            target=target,
            transitions=MRV_TRANSITIONS,
            audit_action="ccusmrv.status",
            entity="ccus_mrv_report",
            extra=extra,
        )
        return get_mrv(store, code)
