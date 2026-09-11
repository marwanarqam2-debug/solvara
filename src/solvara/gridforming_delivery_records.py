"""Grid-forming response events and availability settlements.

Split from ``gridforming_delivery`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``gridforming_delivery``, which
import surface.
"""

from __future__ import annotations

from solvara import errors, gridforming, validate
from solvara.entity import SPEC_TAIL, create_row, presenting_lister, row_lookup
from solvara.entity_lifecycle import (
    CONFIRMED_SETTLED_LIFECYCLE,
    RECORDED_VERIFIED_LIFECYCLE,
    RECORDED_VERIFIED_STATUSES,
)
from solvara.entity_present import Spec, derived_presenter, kw_field, present
from solvara.gridforming_services import contract_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ceil_div, ratio_bp, require_non_negative, require_positive

EVENT_KINDS = ("frequency_drop", "frequency_rise", "voltage_dip", "islanding", "test")
EVENT_STATUSES = RECORDED_VERIFIED_STATUSES
EVENT_TRANSITIONS = RECORDED_VERIFIED_LIFECYCLE
SETTLEMENT_STATUSES = tuple(CONFIRMED_SETTLED_LIFECYCLE)
SETTLEMENT_TRANSITIONS = CONFIRMED_SETTLED_LIFECYCLE
# An event answering at least this share of the swing-equation
# expectation, inside its deadline, counts as compliant.
COMPLIANCE_FLOOR_BP = 8000
DEFAULT_DEADLINE_MS = 500

_EVENT_SELECT = (
    "SELECT gf_events.*, gf_units.code AS unit_code,"
    " gf_units.rated_w AS unit_rated_w,"
    " gf_units.inertia_milli_s AS unit_inertia_milli_s,"
    " gf_units.nominal_freq_milli_hz AS unit_nominal_freq_milli_hz,"
    " gf_contracts.code AS contract_code,"
    " gf_contracts.response_deadline_ms AS contract_deadline_ms,"
    " gf_contracts.committed_w AS contract_committed_w"
    " FROM gf_events JOIN gf_units ON gf_units.id = gf_events.unit_id"
    " LEFT JOIN gf_contracts ON gf_contracts.id = gf_events.contract_id"
)
_EVENT_SPEC: Spec = (
    "code",
    ("unit", "unit_code"),
    ("contract", "contract_code"),
    "kind",
    "occurred_on",
    "rocof_milli_hz_per_s",
    "freq_deviation_milli_hz",
    "response_w",
    kw_field("response_kw", "response_w"),
    "response_ms",
    "duration_s",
    "energy_wh",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *SPEC_TAIL,
)
event_row = row_lookup(_EVENT_SELECT, "gf_events", "response event")


def present_event(store: Store, row: Row) -> Payload:
    del store
    presented = present(row, _EVENT_SPEC)
    expected = gridforming.expected_inertia_w(
        int(row["unit_rated_w"]),
        int(row["unit_inertia_milli_s"]),
        int(row["unit_nominal_freq_milli_hz"]),
        int(row["rocof_milli_hz_per_s"]),
    )
    deadline = (
        int(row["contract_deadline_ms"])
        if row["contract_deadline_ms"] is not None
        else DEFAULT_DEADLINE_MS
    )
    ratio = ratio_bp(int(row["response_w"]), expected) if expected else None
    presented["expected_inertia_w"] = expected
    presented["response_ratio_bp"] = ratio
    presented["deadline_ms"] = deadline
    presented["within_deadline"] = int(row["response_ms"]) <= deadline
    presented["compliant"] = bool(
        presented["within_deadline"] and (ratio is None or ratio >= COMPLIANCE_FLOOR_BP)
    )
    return presented


get_event = derived_presenter(event_row, present_event)
list_events = presenting_lister(
    "list_events",
    _EVENT_SELECT,
    _EVENT_SPEC,
    "gf_events.code",
    (
        ("unit_code", "gf_units.code", validate.optional_code),
        ("contract_code", "gf_contracts.code", validate.optional_code),
        ("status", "gf_events.status", validate.choice_filter(EVENT_STATUSES, "status")),
        ("kind", "gf_events.kind", validate.choice_filter(EVENT_KINDS, "kind")),
    ),
    get_event,
)


def add_event(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    kind: str,
    occurred_on: str,
    rocof_milli_hz_per_s: int,
    freq_deviation_milli_hz: int,
    response_w: int,
    response_ms: int,
    duration_s: int,
    energy_wh: int,
    contract_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, EVENT_KINDS, "kind")
    occurred = parse_day(occurred_on, "occurred_on")
    for value, field in (
        (rocof_milli_hz_per_s, "rocof"),
        (freq_deviation_milli_hz, "freq_deviation"),
        (response_w, "response"),
        (response_ms, "response_ms"),
        (energy_wh, "energy"),
    ):
        require_non_negative(value, field)
    require_positive(duration_s, "duration_s")
    if kind in ("frequency_drop", "frequency_rise") and (
        rocof_milli_hz_per_s == 0 or freq_deviation_milli_hz == 0
    ):
        raise errors.ValidationError(
            "a frequency event needs a non-zero RoCoF and deviation",
            code="frequency_event_flat",
        )
    if energy_wh > ceil_div(response_w * duration_s, 3600):
        raise errors.ValidationError(
            "delivered energy exceeds response power held for the whole duration",
            code="energy_above_response",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = gridforming.unit_row(store, unit_code)
        if unit["status"] == "retired":
            raise errors.ConflictError(
                f"grid-forming unit {unit_code} is retired", code="unit_retired"
            )
        # Upward response comes from headroom, downward from the
        # operating point; neither may invent watts.
        limit = (
            int(unit["rated_w"]) - int(unit["operating_w"])
            if kind == "frequency_drop"
            else int(unit["operating_w"])
            if kind == "frequency_rise"
            else int(unit["rated_w"])
        )
        if response_w > limit:
            raise errors.ValidationError(
                f"response exceeds the {limit} W available for a {kind}",
                code="response_above_available",
            )
        contract_id: object = None
        if contract_code:
            contract = contract_row(store, contract_code)
            if int(contract["unit_id"]) != int(unit["id"]):
                raise errors.ValidationError(
                    f"contract {contract_code} belongs to another unit",
                    code="contract_unit_mismatch",
                )
            if contract["status"] in ("draft", "terminated"):
                raise errors.ConflictError(
                    f"contract {contract_code} is {contract['status']}",
                    code="contract_not_live",
                )
            if not str(contract["starts_on"]) <= occurred.isoformat() <= str(contract["ends_on"]):
                raise errors.ValidationError(
                    "event date falls outside the contract term", code="event_outside_term"
                )
            contract_id = contract["id"]
        return create_row(
            store,
            actor,
            table="gf_events",
            label="response event",
            values={
                "code": code,
                "unit_id": unit["id"],
                "contract_id": contract_id,
                "kind": kind,
                "occurred_on": occurred.isoformat(),
                "rocof_milli_hz_per_s": rocof_milli_hz_per_s,
                "freq_deviation_milli_hz": freq_deviation_milli_hz,
                "response_w": response_w,
                "response_ms": response_ms,
                "duration_s": duration_s,
                "energy_wh": energy_wh,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="gfevent.add",
            entity="gf_event",
            detail=f"{kind} on {unit_code}",
            present_row=lambda s, c: get_event(s, c),
        )
