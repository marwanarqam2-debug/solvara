"""Extraction batches: brine in, lithium out, spent brine back.

A batch meters one run at one field: brine volume processed, the
feed grade measured for that run, lithium recovered and spent
brine returned for reinjection. The lithium the feed could have
yielded derives from volume and grade, so a recovery claim above
the feed content is refused outright, and the recovery rate is
judged against the field target. Spent brine may not exceed the
brine taken, and a direct-extraction field is expected to return
nearly all of it -- the report flags a shortfall. Only operating
or suspended fields take batches, never before commissioning, and
verification is second-person: only a verified batch may be
turned into product.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import glith_fields as fields
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative, require_positive

BATCH_STATUSES = ("recorded", "verified", "void")
BATCH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}

_SELECT = (
    "SELECT glith_batches.*, glith_fields.code AS field_code,"
    " glith_fields.technology AS technology,"
    " glith_fields.recovery_target_bp AS recovery_target_bp,"
    " glith_fields.design_flow_litres_day AS design_flow_litres_day"
    " FROM glith_batches"
    " JOIN glith_fields ON glith_fields.id = glith_batches.field_id"
)
_SPEC: entity.Spec = (
    "code",
    ("field", "field_code"),
    "technology",
    "run_on",
    "brine_litres",
    "feed_grade_mg_l",
    "recovered_grams",
    entity.kg_field("recovered_kg", "recovered_grams"),
    "spent_litres",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
batch_row = entity.row_lookup(
    _SELECT, "glith_batches", "extraction batch", "glith_batch_not_found"
)


def theoretical_grams(brine_litres: int, feed_grade_mg_l: int) -> int:
    """Lithium in the feed: litres x mg/L is mg, scaled to grams."""
    return half_up_div(brine_litres * feed_grade_mg_l, 1000)


def present_batch(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    theoretical = theoretical_grams(int(row["brine_litres"]), int(row["feed_grade_mg_l"]))
    recovered = int(row["recovered_grams"])
    presented["theoretical_grams"] = theoretical
    presented["recovery_bp"] = ratio_bp(recovered, theoretical)
    presented["recovery_target_bp"] = int(row["recovery_target_bp"])
    presented["meets_target"] = (
        ratio_bp(recovered, theoretical) is not None
        and int(ratio_bp(recovered, theoretical) or 0)
        >= int(row["recovery_target_bp"])
    )
    presented["reinjection_bp"] = ratio_bp(
        int(row["spent_litres"]), int(row["brine_litres"])
    )
    presented["brine_loss_litres"] = int(row["brine_litres"]) - int(row["spent_litres"])
    presented["flow_share_bp"] = ratio_bp(
        int(row["brine_litres"]), int(row["design_flow_litres_day"])
    )
    return presented


get_batch = entity.derived_presenter(batch_row, present_batch)
list_batches = entity.presenting_lister(
    "list_batches",
    _SELECT,
    _SPEC,
    "glith_batches.run_on, glith_batches.code",
    (
        ("field_code", "glith_fields.code", validate.optional_code),
        (
            "status",
            "glith_batches.status",
            validate.choice_filter(BATCH_STATUSES, "status"),
        ),
    ),
    get_batch,
)


def require_batch(store: Store, code: str) -> Row:
    """Batch row for a product lot; void batches take none."""
    row = batch_row(store, code)
    if row["status"] == "void":
        raise errors.ConflictError(
            f"extraction batch {code} is void", code="glith_batch_void"
        )
    return row


def add_batch(
    store: Store,
    actor: str,
    *,
    code: str,
    field_code: str,
    run_on: str,
    brine_litres: int,
    feed_grade_mg_l: int,
    recovered_grams: int,
    spent_litres: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    run = parse_day(run_on, "run_on").isoformat()
    require_positive(brine_litres, "brine_volume")
    require_positive(feed_grade_mg_l, "feed_grade")
    require_non_negative(recovered_grams, "recovered_mass")
    require_non_negative(spent_litres, "spent_volume")
    if spent_litres > brine_litres:
        raise errors.ValidationError(
            "spent brine exceeds brine processed", code="glith_spent_above_brine"
        )
    theoretical = theoretical_grams(brine_litres, feed_grade_mg_l)
    if recovered_grams > theoretical:
        raise errors.ValidationError(
            f"recovered {recovered_grams}g exceeds feed content {theoretical}g",
            code="glith_recovery_above_feed",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        field = fields.require_field(store, field_code)
        if field["status"] not in ("operating", "suspended"):
            raise errors.ConflictError(
                f"brine field {field_code} is {field['status']};"
                " batches need an operating or suspended field",
                code="glith_field_not_operating",
            )
        if field["commissioned_on"] is not None and run < str(field["commissioned_on"]):
            raise errors.ValidationError(
                "run_on precedes the field commissioned_on date",
                code="glith_run_before_commissioning",
            )
        return entity.create_row(
            store,
            actor,
            table="glith_batches",
            label="extraction batch",
            values={
                "code": code,
                "field_id": field["id"],
                "run_on": run,
                "brine_litres": brine_litres,
                "feed_grade_mg_l": feed_grade_mg_l,
                "recovered_grams": recovered_grams,
                "spent_litres": spent_litres,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="glithbatch.add",
            entity="glith_batch",
            detail=f"{field_code} {brine_litres}L {recovered_grams}g",
            present_row=lambda s, c: get_batch(s, c),
        )


_BATCH_DECISION = entity.DatedDecision(
    anchor_column="run_on",
    audit_action="glithbatch.status",
    before_code="glith_verified_before_run",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="glith_batch",
    label="extraction batch",
    message="extraction batch {code} was recorded by {actor};"
    " a second person must verify it",
    on_column="verified_on",
    table="glith_batches",
    transitions=BATCH_TRANSITIONS,
)


def set_batch_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, BATCH_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=batch_row,
        get_one=get_batch,
        code=code,
        target=target,
        on=on,
        decision=_BATCH_DECISION,
    )
