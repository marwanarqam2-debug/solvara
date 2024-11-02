"""Supplier quality scorecards for PV module supply.

A scorecard grades one supplier for one month from lots received
and rejected, defect parts-per-million and on-time delivery. The
grade is derived from those exact inputs — A needs no rejected
lots, at most 500 ppm and at least 98% on time; D is a reject rate
above 10%, above 5000 ppm or below 80% on time — and confirmation
is second-person before the card locks. One card per supplier per
month, so a period can never be graded twice.
"""

from __future__ import annotations

from solvara import entity, errors, suppliers, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_month
from solvara.units import ratio_bp, require_bp, require_non_negative, require_positive

SCORECARD_STATUSES = entity.CONFIRMED_LOCKED_STATUSES
SCORECARD_TRANSITIONS = entity.CONFIRMED_LOCKED_LIFECYCLE
MAX_DEFECT_PPM = 1_000_000

_SCORECARD_SELECT = (
    "SELECT pvm_scorecards.*, suppliers.code AS supplier_code,"
    " suppliers.name AS supplier_name FROM pvm_scorecards"
    " JOIN suppliers ON suppliers.id = pvm_scorecards.supplier_id"
)
_SCORECARD_SPEC: entity.Spec = (
    "code",
    ("supplier", "supplier_code"),
    "supplier_name",
    "period",
    "lots_received",
    "lots_rejected",
    "defect_ppm",
    "on_time_bp",
    entity.bp_field("on_time_percent", "on_time_bp"),
    "status",
    "confirmed_by",
    "confirmed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
scorecard_row = entity.row_lookup(_SCORECARD_SELECT, "pvm_scorecards", "scorecard")


def scorecard_grade(row: Row) -> str:
    """A-D grade from reject rate, defect ppm and on-time delivery."""
    reject_bp = ratio_bp(int(row["lots_rejected"]), int(row["lots_received"])) or 0
    ppm = int(row["defect_ppm"])
    on_time = int(row["on_time_bp"])
    if reject_bp == 0 and ppm <= 500 and on_time >= 9800:
        return "A"
    if reject_bp <= 200 and ppm <= 1500 and on_time >= 9500:
        return "B"
    if reject_bp <= 1000 and ppm <= 5000 and on_time >= 8000:
        return "C"
    return "D"


def present_scorecard(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SCORECARD_SPEC)
    presented["reject_bp"] = ratio_bp(int(row["lots_rejected"]), int(row["lots_received"]))
    presented["grade"] = scorecard_grade(row)
    presented["below_standard"] = presented["grade"] in ("C", "D")
    return presented


get_scorecard = entity.derived_presenter(scorecard_row, present_scorecard)
list_scorecards = entity.presenting_lister(
    "list_scorecards",
    _SCORECARD_SELECT,
    _SCORECARD_SPEC,
    "pvm_scorecards.period, suppliers.code",
    (
        ("supplier_code", "suppliers.code", validate.optional_code),
        ("period", "pvm_scorecards.period", validate.name_filter("period", max_len=7)),
        (
            "status",
            "pvm_scorecards.status",
            validate.choice_filter(SCORECARD_STATUSES, "status"),
        ),
    ),
    get_scorecard,
)


def add_scorecard(
    store: Store,
    actor: str,
    *,
    code: str,
    supplier_code: str,
    period: str,
    lots_received: int,
    lots_rejected: int,
    defect_ppm: int,
    on_time_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    parse_month(period, "period")
    require_positive(lots_received, "lots_received")
    require_non_negative(lots_rejected, "lots_rejected")
    if lots_rejected > lots_received:
        raise errors.ValidationError(
            f"rejected lots {lots_rejected} exceed received {lots_received}",
            code="rejected_over_received",
        )
    require_non_negative(defect_ppm, "defect_ppm")
    if defect_ppm > MAX_DEFECT_PPM:
        raise errors.ValidationError(
            f"defect_ppm must not exceed {MAX_DEFECT_PPM}",
            code="ppm_out_of_range",
        )
    require_bp(on_time_bp, "on_time")
    note = validate.optional_text(note, "note")
    with store.transaction():
        supplier = suppliers.supplier_row(store, supplier_code)
        clash = store.fetch_one(
            "SELECT code FROM pvm_scorecards WHERE supplier_id = ?" " AND period = ?",
            (supplier["id"], period),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"supplier {supplier_code} already has a {period}" f" scorecard {clash['code']}",
                code="scorecard_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="pvm_scorecards",
            label="scorecard",
            values={
                "code": code,
                "supplier_id": supplier["id"],
                "period": period,
                "lots_received": lots_received,
                "lots_rejected": lots_rejected,
                "defect_ppm": defect_ppm,
                "on_time_bp": on_time_bp,
                "status": "draft",
                "confirmed_by": None,
                "confirmed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="pvscorecard.add",
            entity="pvm_scorecard",
            detail=f"{supplier_code} {period}: {lots_rejected}/"
            f"{lots_received} lots rejected, {defect_ppm} ppm",
            present_row=lambda s, c: get_scorecard(s, c),
        )


def set_scorecard_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person, dated) -> locked."""
    target = validate.require_choice(status, SCORECARD_STATUSES, "status")
    return entity.confirmed_lifecycle(
        store,
        actor,
        lookup=scorecard_row,
        code=code,
        target=target,
        transitions=SCORECARD_TRANSITIONS,
        table="pvm_scorecards",
        label="scorecard",
        entity="pvm_scorecard",
        audit_action="pvscorecard.status",
        present_row=lambda s, c: get_scorecard(s, c),
        period_column="period",
        period_label="period",
        on=on,
    )
