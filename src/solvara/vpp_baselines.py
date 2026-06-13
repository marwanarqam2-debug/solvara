"""Performance baselines: what the portfolio would have done anyway.

A baseline estimates one portfolio's counterfactual power for one
day by a named method, from a counted sample at a stated
confidence. One live baseline per portfolio per day: a second
estimate for the same day is refused while the first stands, so
performance against baseline can never pick its favourite after
the fact. Verification is second-person and dated no earlier than
the baseline day; only verified baselines are shown against
dispatch signals and portfolio position. Baseline power is bounded
by the portfolio maximum, and a low-confidence baseline is flagged
in presentation rather than refused, because it is evidence about
the estimate, not an instruction.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_decisions import second_person_dated_status
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_bp, require_non_negative, require_positive
from solvara.vpp_portfolios import require_live_portfolio

BASELINE_METHODS = (
    "average_10_day",
    "weather_adjusted",
    "meter_before_after",
    "control_group",
)
BASELINE_STATUSES = entity.RECORDED_VERIFIED_STATUSES
BASELINE_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE
# Below this confidence a verified baseline is flagged, not hidden.
LOW_CONFIDENCE_BP = 7000

_SELECT = (
    "SELECT vpp_baselines.*, vpp_portfolios.code AS portfolio_code,"
    " vpp_portfolios.status AS portfolio_status,"
    " vpp_portfolios.max_capacity_w AS portfolio_max_w"
    " FROM vpp_baselines"
    " JOIN vpp_portfolios ON vpp_portfolios.id = vpp_baselines.portfolio_id"
)
_SPEC: entity.Spec = (
    "code",
    ("portfolio", "portfolio_code"),
    "baseline_on",
    "method",
    "baseline_power_w",
    entity.kw_field("baseline_power_kw", "baseline_power_w"),
    "sample_count",
    "confidence_bp",
    entity.bp_field("confidence_percent", "confidence_bp"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
baseline_row = entity.row_lookup(_SELECT, "vpp_baselines", "performance baseline")


def present_baseline(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["portfolio_share_bp"] = ratio_bp(
        int(row["baseline_power_w"]), int(row["portfolio_max_w"])
    )
    presented["low_confidence"] = int(row["confidence_bp"]) < LOW_CONFIDENCE_BP
    signals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS completed,"
            " COALESCE(SUM(delivered_power_w), 0) AS delivered"
            " FROM vpp_dispatch_signals WHERE portfolio_id = ?"
            " AND dispatch_on = ? AND status = 'completed'",
            (row["portfolio_id"], row["baseline_on"]),
        )
    )
    completed = int(signals["completed"])
    presented["completed_signals_on_day"] = completed
    presented["delivered_power_w_on_day"] = int(signals["delivered"])
    presented["response_vs_baseline_w"] = (
        int(signals["delivered"]) - int(row["baseline_power_w"]) if completed else None
    )
    return presented


get_baseline = entity.derived_presenter(baseline_row, present_baseline)
list_baselines = entity.presenting_lister(
    "list_baselines",
    _SELECT,
    _SPEC,
    "vpp_baselines.baseline_on, vpp_baselines.code",
    (
        ("portfolio_code", "vpp_portfolios.code", validate.optional_code),
        ("status", "vpp_baselines.status", validate.choice_filter(BASELINE_STATUSES, "status")),
        ("method", "vpp_baselines.method", validate.choice_filter(BASELINE_METHODS, "method")),
    ),
    get_baseline,
)


def add_baseline(
    store: Store,
    actor: str,
    *,
    code: str,
    portfolio_code: str,
    baseline_on: str,
    method: str,
    baseline_power_w: int,
    sample_count: int,
    confidence_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(baseline_on, "baseline_on").isoformat()
    method = validate.require_choice(method, BASELINE_METHODS, "method")
    require_non_negative(baseline_power_w, "baseline_power")
    require_positive(sample_count, "sample_count")
    require_bp(confidence_bp, "confidence", code="confidence_out_of_range", positive=True)
    if method == "average_10_day" and sample_count < 10:
        raise errors.ValidationError(
            f"average_10_day baseline needs at least 10 samples, not {sample_count}",
            code="baseline_sample_too_small",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        portfolio = require_live_portfolio(store, portfolio_code)
        if baseline_power_w > int(portfolio["max_capacity_w"]):
            raise errors.ValidationError(
                f"baseline_power {baseline_power_w} W exceeds portfolio"
                f" {portfolio_code} maximum {portfolio['max_capacity_w']} W",
                code="baseline_exceeds_portfolio_max",
            )
        existing = store.fetch_one(
            "SELECT code FROM vpp_baselines WHERE portfolio_id = ?"
            " AND baseline_on = ? AND status != 'void'",
            (portfolio["id"], day),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"portfolio {portfolio_code} already has baseline" f" {existing['code']} on {day}",
                code="baseline_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="vpp_baselines",
            label="performance baseline",
            values={
                "code": code,
                "portfolio_id": portfolio["id"],
                "baseline_on": day,
                "method": method,
                "baseline_power_w": baseline_power_w,
                "sample_count": sample_count,
                "confidence_bp": confidence_bp,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="vppbaseline.add",
            entity="vpp_baseline",
            detail=f"{method} baseline for {portfolio_code} on {day}",
            present_row=lambda s, c: get_baseline(s, c),
        )


_DECISION = entity.DatedDecision(
    anchor_column="baseline_on",
    audit_action="vppbaseline.status",
    before_code="verified_before_baseline",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="vpp_baseline",
    label="performance baseline",
    message="performance baseline {code} was recorded by {actor};"
    " a second person must verify it",
    on_column="verified_on",
    table="vpp_baselines",
    transitions=BASELINE_TRANSITIONS,
)


def set_baseline_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, BASELINE_STATUSES, "status")
    # Validate the date shape here too, so a bad --on fails before
    # the transaction opens, like every other dated decision.
    day_or_today(on, "on")
    return second_person_dated_status(
        store,
        actor,
        lookup=baseline_row,
        get_one=get_baseline,
        code=code,
        target=target,
        on=on,
        decision=_DECISION,
    )
