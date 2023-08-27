"""Response measurement: what a dispatched load actually did.

A measurement records a load's average metered demand during a
completed event and derives delivery against the frozen baseline,
direction-aware: a reduce/shift load delivers baseline minus
actual, an increase load delivers actual minus baseline. Delivery
may be negative — demand that rose during a reduction event is
reported as such, never floored at zero — and performance is
delivered over instructed in basis points, uncapped, so
over-delivery is visible even though settlement pays only up to
the instruction. Delivered energy is exact watts times event
minutes over sixty, half-up to whole watt-hours, the one rounding
rule in ``units``.

Only an acknowledged dispatch can be measured: an instruction
nobody accepted, an opt-out and a failure all deliver zero by
definition and need no meter reading to prove it. For
meter-before/after portfolios the baseline is created here, as
the mean of the metered demand either side of the event, and
frozen with the measurement in the same transaction.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.flex_baseline import baseline_for
from solvara.flex_events import duration_minutes, event_row
from solvara.flex_loads import load_row
from solvara.render import Payload
from solvara.store import Store
from solvara.units import format_kw, format_kwh, half_up_div, mean_int, ratio_bp

_SELECT = (
    "SELECT flex_measurements.*, flex_events.code AS event_code,"
    " flex_events.direction AS direction,"
    " flex_loads.code AS load_code FROM flex_measurements"
    " JOIN flex_events ON flex_events.id = flex_measurements.event_id"
    " JOIN flex_loads ON flex_loads.id = flex_measurements.load_id"
)
_SPEC: entity.Spec = (
    "code",
    ("event", "event_code"),
    ("load", "load_code"),
    "direction",
    "actual_w",
    entity.kw_field("actual_kw", "actual_w"),
    "baseline_w",
    entity.kw_field("baseline_kw", "baseline_w"),
    "instructed_w",
    entity.kw_field("instructed_kw", "instructed_w"),
    "delivered_w",
    entity.kw_field("delivered_kw", "delivered_w"),
    "delivered_wh",
    entity.kwh_field("delivered_kwh", "delivered_wh"),
    "performance_bp",
    entity.bp_field("performance_percent", "performance_bp"),
    "created_by",
    *entity.SPEC_TAIL,
)
measurement_row = entity.row_lookup(_SELECT, "flex_measurements", "flex measurement")
get_measurement = entity.presenter(measurement_row, _SPEC)
list_measurements = entity.lister(
    "list_measurements",
    _SELECT,
    _SPEC,
    "flex_measurements.code",
    (
        ("event_code", "flex_events.code", validate.optional_code),
        ("load_code", "flex_loads.code", validate.optional_code),
    ),
)


def delivered_w(direction: str, baseline_w: int, actual_w: int) -> int:
    """Signed delivery against baseline, direction-aware."""
    if direction == "increase":
        return actual_w - baseline_w
    return baseline_w - actual_w


def add_measurement(
    store: Store,
    actor: str,
    *,
    code: str,
    event_code: str,
    load_code: str,
    actual_w: int,
    before_w: int | None = None,
    after_w: int | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    if actual_w < 0:
        raise ValidationError("actual_kw must not be negative", code="negative_value")
    for value, field in ((before_w, "before_kw"), (after_w, "after_kw")):
        if value is not None and value < 0:
            raise ValidationError(f"{field} must not be negative", code="negative_value")
    note = validate.optional_text(note, "note")
    with store.transaction():
        event = event_row(store, event_code)
        if event["status"] != "completed":
            raise ConflictError(
                f"flex event {event_code} is {event['status']}; measurements"
                " are recorded once the event has completed",
                code="event_not_completed",
            )
        load = load_row(store, load_code)
        dispatch = store.fetch_one(
            "SELECT * FROM flex_dispatches WHERE event_id = ? AND load_id = ?",
            (event["id"], load["id"]),
        )
        if dispatch is None:
            raise ConflictError(
                f"load {load_code} was not dispatched for event {event_code}",
                code="load_not_dispatched",
            )
        if dispatch["status"] != "acknowledged":
            raise ConflictError(
                f"dispatch {dispatch['code']} is {dispatch['status']}; only an"
                " acknowledged dispatch can be measured",
                code="dispatch_not_acknowledged",
            )
        taken = store.fetch_one(
            "SELECT code FROM flex_measurements WHERE event_id = ? AND load_id = ?",
            (event["id"], load["id"]),
        )
        if taken is not None:
            raise ConflictError(
                f"load {load_code} already measured for event {event_code}" f" as {taken['code']}",
                code="duplicate_measurement",
            )
        baseline = baseline_for(store, event["id"], load["id"])
        if event["baseline_method"] == "meter_before_after":
            if before_w is None or after_w is None:
                raise ValidationError(
                    "meter_before_after measurement requires before_kw and after_kw",
                    code="before_after_required",
                )
            if baseline is not None:
                raise ConflictError(
                    f"baseline {baseline['code']} already frozen for load {load_code}",
                    code="baseline_already_computed",
                )
            baseline_w = mean_int([before_w, after_w])
            if baseline_w is None:  # pragma: no cover - two values given
                raise ValidationError("before/after missing", code="before_after_required")
            entity.insert_coded_row(
                store,
                actor,
                table="flex_baselines",
                values={
                    "code": f"{code}-B",
                    "event_id": event["id"],
                    "load_id": load["id"],
                    "method": "meter_before_after",
                    "baseline_w": baseline_w,
                    "sample_count": 2,
                    "adjustment_bp": 0,
                    "created_by": actor,
                    "note": "",
                },
                audit_action="flexbaseline.compute",
                entity="flex_baseline",
                detail=(
                    f"{load_code} baseline {format_kw(baseline_w)} kW" " from meter before/after"
                ),
            )
        else:
            if before_w is not None or after_w is not None:
                raise ValidationError(
                    f"before_kw/after_kw apply only to meter_before_after,"
                    f" not {event['baseline_method']}",
                    code="before_after_not_applicable",
                )
            if baseline is None:
                raise ConflictError(
                    f"event {event_code} has no frozen baseline for load"
                    f" {load_code}; compute baselines before measuring",
                    code="baseline_missing",
                )
            baseline_w = int(baseline["baseline_w"])
        instructed_w = int(dispatch["instructed_w"])
        delivered = delivered_w(str(event["direction"]), baseline_w, actual_w)
        minutes = duration_minutes(event)
        energy_wh = half_up_div(delivered * minutes, 60)
        performance = ratio_bp(delivered, instructed_w)
        if performance is None:  # pragma: no cover - instructed > 0 by schema
            raise ValidationError("instructed watts must be positive", code="non_positive_value")
        return entity.create_row(
            store,
            actor,
            table="flex_measurements",
            label="flex measurement",
            values={
                "code": code,
                "event_id": event["id"],
                "load_id": load["id"],
                "actual_w": actual_w,
                "baseline_w": baseline_w,
                "instructed_w": instructed_w,
                "delivered_w": delivered,
                "delivered_wh": energy_wh,
                "performance_bp": performance,
                "created_by": actor,
                "note": note,
            },
            audit_action="flexmeasure.add",
            entity="flex_measurement",
            detail=(
                f"{load_code} delivered {format_kw(delivered)} kW"
                f" ({format_kwh(energy_wh)} kWh) against"
                f" {format_kw(baseline_w)} kW baseline for {event_code}"
            ),
            lookup=measurement_row,
            spec=_SPEC,
        )
