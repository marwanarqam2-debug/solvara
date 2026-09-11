"""Grid-forming inverters and synthetic-inertia tuning.

A grid-forming unit sets its own voltage and frequency reference
instead of following the grid, so its control law -- droop, a virtual
synchronous machine, a virtual oscillator or matching control --
decides how much synthetic inertia it can honestly promise.  The
register therefore stores the tuned inertia constant ``H`` (seconds,
as milli-seconds), the frequency droop and the operating point, and
derives everything else: headroom is rating less operating power,
the stored-energy equivalent is ``H`` times rating, and the droop
response to a half-hertz excursion follows from the droop slope.
Nothing derived is stored, so a retune can never leave a stale
promise behind.  A unit may only activate once a tuning test has
been verified by a second person and its measured inertia and droop
sit within tolerance of the settings it will be sold on; retirement
is refused while service contracts are still live.
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import errors, validate
from solvara.entity import SPEC_TAIL, create_row, presenting_lister, row_lookup
from solvara.entity_decisions import DatedDecision, dated_status_setter, status_setter
from solvara.entity_present import Spec, bp_field, derived_presenter, milli_field, present
from solvara.render import Payload
from solvara.sites import require_open_site
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

from solvara.gridforming_records import (
    CONTROL_MODES as CONTROL_MODES,
    UNIT_STATUSES as UNIT_STATUSES,
    UNIT_TRANSITIONS as UNIT_TRANSITIONS,
    TEST_KINDS as TEST_KINDS,
    TEST_STATUSES as TEST_STATUSES,
    TEST_TRANSITIONS as TEST_TRANSITIONS,
    TOLERANCE_BP as TOLERANCE_BP,
    MAX_TEST_RESPONSE_MS as MAX_TEST_RESPONSE_MS,
    kinetic_energy_ws as kinetic_energy_ws,
    droop_response_w as droop_response_w,
    expected_inertia_w as expected_inertia_w,
    _UNIT_SELECT as _UNIT_SELECT,
    _UNIT_SPEC as _UNIT_SPEC,
    unit_row as unit_row,
    present_unit as present_unit,
    get_unit as get_unit,
    list_units as list_units,
)


def add_unit(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    control_mode: str,
    rated_w: int,
    operating_w: int,
    inertia_milli_s: int,
    droop_bp: int,
    nominal_freq_milli_hz: int,
    fault_current_milli_pu: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    control_mode = validate.require_choice(control_mode, CONTROL_MODES, "control_mode")
    require_positive(rated_w, "rated")
    require_non_negative(operating_w, "operating")
    if operating_w > rated_w:
        raise errors.ValidationError(
            "operating power may not exceed the rating; headroom would be negative",
            code="operating_above_rated",
        )
    if not 500 <= inertia_milli_s <= 20_000:
        raise errors.ValidationError(
            "inertia constant must be between 0.5 s and 20 s", code="inertia_out_of_range"
        )
    if not 100 <= droop_bp <= 1000:
        raise errors.ValidationError("droop must be between 1% and 10%", code="droop_out_of_range")
    if nominal_freq_milli_hz not in (50_000, 60_000):
        raise errors.ValidationError(
            "nominal frequency must be 50 Hz or 60 Hz", code="nominal_freq_out_of_range"
        )
    if not 1000 <= fault_current_milli_pu <= 4000:
        raise errors.ValidationError(
            "fault-current capability must be between 1.0 and 4.0 per unit",
            code="fault_current_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = require_open_site(store, site_code)
        return create_row(
            store,
            actor,
            table="gf_units",
            label="grid-forming unit",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "control_mode": control_mode,
                "rated_w": rated_w,
                "operating_w": operating_w,
                "inertia_milli_s": inertia_milli_s,
                "droop_bp": droop_bp,
                "nominal_freq_milli_hz": nominal_freq_milli_hz,
                "fault_current_milli_pu": fault_current_milli_pu,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="gfunit.add",
            entity="gf_unit",
            detail=f"{control_mode} at {site_code}",
            present_row=lambda s, c: get_unit(s, c),
        )


def _within_tolerance(measured: int, declared: int) -> bool:
    return abs(measured - declared) * 10_000 <= declared * TOLERANCE_BP


def tuning_proven(store: Store, unit_id: object) -> bool:
    """A verified test whose measurements match the declared tuning."""
    unit = store.fetch_one("SELECT * FROM gf_units WHERE id = ?", (unit_id,))
    if unit is None:  # pragma: no cover - caller resolved the unit
        return False
    rows = store.fetch_all(
        "SELECT * FROM gf_tests WHERE unit_id = ? AND status = 'verified'" " AND response_ms <= ?",
        (unit_id, MAX_TEST_RESPONSE_MS),
    )
    return any(
        _within_tolerance(int(row["measured_inertia_milli_s"]), int(unit["inertia_milli_s"]))
        and _within_tolerance(int(row["measured_droop_bp"]), int(unit["droop_bp"]))
        for row in rows
    )


def _unit_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["status"] == "draft" and not tuning_proven(store, row["id"]):
            raise errors.ConflictError(
                f"grid-forming unit {code} has no verified tuning test within"
                f" {TOLERANCE_BP // 100}% of its declared inertia and droop",
                code="tuning_unproven",
            )
        if target == "retired":
            live = store.fetch_one(
                "SELECT code FROM gf_contracts WHERE unit_id = ?"
                " AND status IN ('draft','active','suspended') ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise errors.ConflictError(
                    f"grid-forming unit {code} still has live contract {live['code']}",
                    code="unit_contracts_live",
                )

    return guard


set_unit_status = status_setter(
    UNIT_STATUSES,
    table="gf_units",
    label="grid-forming unit",
    lookup=unit_row,
    transitions=UNIT_TRANSITIONS,
    audit_action="gfunit.status",
    entity="gf_unit",
    get_one=get_unit,
    guard_factory=_unit_guard,
)

_TEST_SELECT = (
    "SELECT gf_tests.*, gf_units.code AS unit_code,"
    " gf_units.inertia_milli_s AS declared_inertia_milli_s,"
    " gf_units.droop_bp AS declared_droop_bp"
    " FROM gf_tests JOIN gf_units ON gf_units.id = gf_tests.unit_id"
)
_TEST_SPEC: Spec = (
    "code",
    ("unit", "unit_code"),
    "kind",
    "tested_on",
    "measured_inertia_milli_s",
    milli_field("measured_inertia_s", "measured_inertia_milli_s"),
    "measured_droop_bp",
    bp_field("measured_droop_percent", "measured_droop_bp"),
    "response_ms",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *SPEC_TAIL,
)
test_row = row_lookup(_TEST_SELECT, "gf_tests", "tuning test")


def present_test(store: Store, row: Row) -> Payload:
    del store  # derivations read only the joined row
    presented = present(row, _TEST_SPEC)
    inertia_bp = ratio_bp(
        int(row["measured_inertia_milli_s"]) - int(row["declared_inertia_milli_s"]),
        int(row["declared_inertia_milli_s"]),
    )
    droop_bp = ratio_bp(
        int(row["measured_droop_bp"]) - int(row["declared_droop_bp"]),
        int(row["declared_droop_bp"]),
    )
    presented["inertia_variance_bp"] = inertia_bp
    presented["droop_variance_bp"] = droop_bp
    presented["within_tolerance"] = bool(
        inertia_bp is not None
        and droop_bp is not None
        and abs(inertia_bp) <= TOLERANCE_BP
        and abs(droop_bp) <= TOLERANCE_BP
        and int(row["response_ms"]) <= MAX_TEST_RESPONSE_MS
    )
    return presented


get_test = derived_presenter(test_row, present_test)
list_tests = presenting_lister(
    "list_tests",
    _TEST_SELECT,
    _TEST_SPEC,
    "gf_tests.code",
    (
        ("unit_code", "gf_units.code", validate.optional_code),
        ("status", "gf_tests.status", validate.choice_filter(TEST_STATUSES, "status")),
        ("kind", "gf_tests.kind", validate.choice_filter(TEST_KINDS, "kind")),
    ),
    get_test,
)


def add_test(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    kind: str,
    tested_on: str,
    measured_inertia_milli_s: int,
    measured_droop_bp: int,
    response_ms: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, TEST_KINDS, "kind")
    tested = parse_day(tested_on, "tested_on").isoformat()
    if not 1 <= measured_inertia_milli_s <= 30_000:
        raise errors.ValidationError(
            "measured inertia must be between 0.001 s and 30 s",
            code="measured_inertia_out_of_range",
        )
    if not 1 <= measured_droop_bp <= 2000:
        raise errors.ValidationError(
            "measured droop must be between 0.01% and 20%", code="measured_droop_out_of_range"
        )
    require_non_negative(response_ms, "response_ms")
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = unit_row(store, unit_code)
        if unit["status"] == "retired":
            raise errors.ConflictError(
                f"grid-forming unit {unit_code} is retired", code="unit_retired"
            )
        return create_row(
            store,
            actor,
            table="gf_tests",
            label="tuning test",
            values={
                "code": code,
                "unit_id": unit["id"],
                "kind": kind,
                "tested_on": tested,
                "measured_inertia_milli_s": measured_inertia_milli_s,
                "measured_droop_bp": measured_droop_bp,
                "response_ms": response_ms,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="gftest.add",
            entity="gf_test",
            detail=f"{kind} for {unit_code}",
            present_row=lambda s, c: get_test(s, c),
        )


_TEST_DECISION = DatedDecision(
    anchor_column="tested_on",
    audit_action="gftest.status",
    before_code="verified_before_test",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="gf_test",
    label="tuning test",
    message="tuning test {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="gf_tests",
    transitions=TEST_TRANSITIONS,
)


set_test_status = dated_status_setter(
    TEST_STATUSES, lookup=test_row, get_one=get_test, decision=_TEST_DECISION
)
