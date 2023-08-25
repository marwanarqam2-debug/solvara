"""Baseline samples and baseline computation for flex events.

Response is only meaningful against what demand would have been.
Each load records dated baseline samples — its average demand over
a comparable window on that day — and a sample may be excluded
(event day, outage, holiday) only with a stated reason. When an
event is dispatched or completed, its baseline is computed once,
per dispatched load, by the portfolio's declared methodology and
frozen: recomputation is refused, so settlement can never shop for
a friendlier baseline after seeing the result.

``rolling_average`` means the most recent ``baseline_days``
non-excluded samples before the event day; ``x_of_y`` means the
``baseline_x_days`` highest of those days, the usual demand-response
guard against a few quiet days understating the counterfactual.
Both refuse when fewer than ``baseline_days`` usable samples exist
rather than silently averaging whatever happens to be there. A
same-day adjustment may be applied within the portfolio's cap;
beyond the cap is refused, never clamped. ``meter_before_after``
portfolios defer the baseline to measurement, where the metered
demand either side of the event is averaged instead.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.flex_loads import load_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day, parse_instant
from solvara.units import format_kw, half_up_div, mean_int, require_bp

_SAMPLE_SELECT = (
    "SELECT flex_baseline_samples.*, flex_loads.code AS load_code,"
    " flex_portfolios.code AS portfolio_code"
    " FROM flex_baseline_samples"
    " JOIN flex_loads ON flex_loads.id = flex_baseline_samples.load_id"
    " JOIN flex_portfolios ON flex_portfolios.id = flex_loads.portfolio_id"
)
_SAMPLE_SPEC: entity.Spec = (
    "code",
    ("load", "load_code"),
    ("portfolio", "portfolio_code"),
    "sample_on",
    "avg_w",
    entity.kw_field("avg_kw", "avg_w"),
    entity.bool_field("excluded"),
    "exclusion_reason",
    "created_by",
    *entity.SPEC_TAIL,
)
sample_row = entity.row_lookup(_SAMPLE_SELECT, "flex_baseline_samples", "baseline sample")
get_sample = entity.presenter(sample_row, _SAMPLE_SPEC)
list_samples = entity.lister(
    "list_samples",
    _SAMPLE_SELECT,
    _SAMPLE_SPEC,
    "flex_baseline_samples.sample_on, flex_baseline_samples.code",
    (
        ("load_code", "flex_loads.code", validate.optional_code),
        ("portfolio_code", "flex_portfolios.code", validate.optional_code),
    ),
    # excluded filter is applied by the caller-facing wrapper below
)


def list_baseline_samples(
    store: Store,
    load_code: str | None = None,
    portfolio_code: str | None = None,
    excluded: str | None = None,
) -> list[Payload]:
    rows = list_samples(store, load_code=load_code, portfolio_code=portfolio_code)
    if excluded is not None:
        want = validate.require_choice(excluded, ("yes", "no"), "excluded") == "yes"
        rows = [row for row in rows if row["excluded"] is want]
    return rows


def add_sample(
    store: Store,
    actor: str,
    *,
    code: str,
    load_code: str,
    sample_on: str,
    avg_w: int,
    excluded: bool = False,
    exclusion_reason: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(sample_on, "sample_on").isoformat()
    if avg_w < 0:
        raise ValidationError("avg_kw must not be negative", code="negative_value")
    exclusion_reason = validate.optional_text(exclusion_reason, "exclusion_reason")
    if excluded and not exclusion_reason:
        raise ValidationError(
            "an excluded sample needs an exclusion reason", code="exclusion_reason_required"
        )
    if not excluded and exclusion_reason:
        raise ValidationError(
            "exclusion_reason applies only to excluded samples",
            code="exclusion_reason_not_applicable",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        load = load_row(store, load_code)
        if load["status"] == "withdrawn":
            raise ConflictError(f"flex load {load_code} is withdrawn", code="load_withdrawn")
        taken = store.fetch_one(
            "SELECT code FROM flex_baseline_samples WHERE load_id = ? AND sample_on = ?",
            (load["id"], day),
        )
        if taken is not None:
            raise ConflictError(
                f"load {load_code} already has sample {taken['code']} on {day}",
                code="duplicate_sample_day",
            )
        return entity.create_row(
            store,
            actor,
            table="flex_baseline_samples",
            label="baseline sample",
            values={
                "code": code,
                "load_id": load["id"],
                "sample_on": day,
                "avg_w": avg_w,
                "excluded": 1 if excluded else 0,
                "exclusion_reason": exclusion_reason,
                "created_by": actor,
                "note": note,
            },
            audit_action="flexsample.add",
            entity="flex_baseline_sample",
            detail=f"{load_code} {day} {format_kw(avg_w)} kW" + (" excluded" if excluded else ""),
            lookup=sample_row,
            spec=_SAMPLE_SPEC,
        )


_BASELINE_SELECT = (
    "SELECT flex_baselines.*, flex_events.code AS event_code,"
    " flex_loads.code AS load_code FROM flex_baselines"
    " JOIN flex_events ON flex_events.id = flex_baselines.event_id"
    " JOIN flex_loads ON flex_loads.id = flex_baselines.load_id"
)
_BASELINE_SPEC: entity.Spec = (
    "code",
    ("event", "event_code"),
    ("load", "load_code"),
    "method",
    "baseline_w",
    entity.kw_field("baseline_kw", "baseline_w"),
    "sample_count",
    "adjustment_bp",
    entity.bp_field("adjustment_percent", "adjustment_bp"),
    "created_by",
    *entity.SPEC_TAIL,
)
baseline_row = entity.row_lookup(_BASELINE_SELECT, "flex_baselines", "flex baseline")
get_baseline = entity.presenter(baseline_row, _BASELINE_SPEC)
list_baselines = entity.lister(
    "list_baselines",
    _BASELINE_SELECT,
    _BASELINE_SPEC,
    "flex_baselines.code",
    (
        ("event_code", "flex_events.code", validate.optional_code),
        ("load_code", "flex_loads.code", validate.optional_code),
    ),
)


def baseline_for(store: Store, event_id: object, load_id: object) -> Row | None:
    return store.fetch_one(
        "SELECT * FROM flex_baselines WHERE event_id = ? AND load_id = ?",
        (event_id, load_id),
    )


def _sample_baseline_w(store: Store, load: Row, event_day: str, portfolio: Row) -> tuple[int, int]:
    """(baseline watts before adjustment, days averaged) for one load."""
    days = int(portfolio["baseline_days"])
    rows = store.fetch_all(
        "SELECT avg_w FROM flex_baseline_samples"
        " WHERE load_id = ? AND sample_on < ? AND excluded = 0"
        " ORDER BY sample_on DESC LIMIT ?",
        (load["id"], event_day, days),
    )
    if len(rows) < days:
        raise ConflictError(
            f"load {load['code']} has {len(rows)} usable baseline samples"
            f" before {event_day}; {portfolio['baseline_method']} requires {days}",
            code="insufficient_baseline_samples",
        )
    values = [int(row["avg_w"]) for row in rows]
    if portfolio["baseline_method"] == "x_of_y":
        take = int(portfolio["baseline_x_days"])
        values = sorted(values, reverse=True)[:take]
    mean = mean_int(values)
    if mean is None:  # pragma: no cover - days >= 1 by schema
        raise ConflictError("no baseline samples", code="insufficient_baseline_samples")
    return mean, len(values)


def compute_baselines(store: Store, actor: str, event_code: str, adjustment_bp: int = 0) -> Payload:
    """Freeze per-load baselines for a dispatched/completed event."""
    from solvara.flex_events import event_row, present_event

    require_bp(abs(adjustment_bp), "adjustment")
    with store.transaction():
        event = event_row(store, event_code)
        if event["status"] not in ("dispatched", "completed"):
            raise ConflictError(
                f"flex event {event_code} is {event['status']}; baselines are"
                " computed once dispatched and before measurement",
                code="event_not_dispatched",
            )
        if event["baseline_method"] == "meter_before_after":
            raise ConflictError(
                f"event {event_code} uses meter_before_after; its baseline is"
                " recorded from metered demand at measurement time",
                code="baseline_method_deferred",
            )
        cap = int(event["adjustment_cap_bp"])
        if abs(adjustment_bp) > cap:
            raise ValidationError(
                f"adjustment {adjustment_bp} bp exceeds the portfolio cap"
                f" of {cap} bp; refusing rather than clamping",
                code="adjustment_above_cap",
            )
        existing = store.fetch_one(
            "SELECT code FROM flex_baselines WHERE event_id = ? LIMIT 1", (event["id"],)
        )
        if existing is not None:
            raise ConflictError(
                f"event {event_code} already has frozen baseline {existing['code']}",
                code="baseline_already_computed",
            )
        dispatches = store.fetch_all(
            "SELECT flex_dispatches.*, flex_loads.code AS load_code"
            " FROM flex_dispatches"
            " JOIN flex_loads ON flex_loads.id = flex_dispatches.load_id"
            " WHERE flex_dispatches.event_id = ? ORDER BY flex_loads.code",
            (event["id"],),
        )
        if not dispatches:
            raise ConflictError(
                f"event {event_code} has no dispatches to baseline",
                code="no_dispatches",
            )
        event_day = parse_instant(str(event["starts_at"])).date().isoformat()
        portfolio = {
            "baseline_days": event["baseline_days"],
            "baseline_x_days": event["baseline_x_days"],
            "baseline_method": event["baseline_method"],
        }
        created: list[Payload] = []
        total_w = 0
        for index, dispatch in enumerate(dispatches, start=1):
            load = load_row(store, str(dispatch["load_code"]))
            raw_w, used = _sample_baseline_w(store, load, event_day, portfolio)  # type: ignore[arg-type]
            baseline_w = half_up_div(raw_w * (10_000 + adjustment_bp), 10_000)
            total_w += baseline_w
            code = f"{event_code}-B{index:02d}"
            entity.insert_coded_row(
                store,
                actor,
                table="flex_baselines",
                values={
                    "code": code,
                    "event_id": event["id"],
                    "load_id": load["id"],
                    "method": event["baseline_method"],
                    "baseline_w": baseline_w,
                    "sample_count": used,
                    "adjustment_bp": adjustment_bp,
                    "created_by": actor,
                    "note": "",
                },
                audit_action="flexbaseline.compute",
                entity="flex_baseline",
                detail=(
                    f"{dispatch['load_code']} baseline {format_kw(baseline_w)} kW"
                    f" from {used} days ({event['baseline_method']})"
                ),
            )
            created.append(get_baseline(store, code))
        presented = present_event(store, event_row(store, event_code))
        return {
            "code": event_code,
            "status": presented["status"],
            "method": event["baseline_method"],
            "adjustment_bp": adjustment_bp,
            "baseline_count": len(created),
            "baseline_total_w": total_w,
            "baseline_total_kw": format_kw(total_w),
            "baselines": created,
        }
