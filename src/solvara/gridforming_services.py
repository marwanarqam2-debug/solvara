"""Grid-forming service contracts.

A contract sells one named service -- synthetic inertia, fast
frequency response, voltage support, fault current or islanding
support -- from one unit's headroom.  Headroom is the honest
currency: committed watts across live contracts may never exceed
rating less operating point, a contract may not promise an inertia
constant above the unit's tuned value, and the same service may not
be sold twice over overlapping dates.  Response events record what
the unit actually did when frequency moved; the expected inertial
power derives from the swing equation, so compliance is a ratio,
not an opinion.  Settlements pay the availability rate pro-rata
for the minutes the unit was actually available, derived once at
creation and confirmed by a second person.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import errors, gridforming, validate
from solvara.entity import SPEC_TAIL, create_row, presenting_lister, require_written, row_lookup
from solvara.entity_decisions import status_setter
from solvara.entity_lifecycle import DRAFT_LIFECYCLE, DRAFT_STATUSES
from solvara.entity_present import Spec, cents_field, derived_presenter, kw_field, present
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_positive

SERVICES = (
    "synthetic_inertia",
    "fast_frequency_response",
    "voltage_support",
    "fault_current",
    "islanding_support",
)
CONTRACT_STATUSES = DRAFT_STATUSES
CONTRACT_TRANSITIONS = DRAFT_LIFECYCLE

_CONTRACT_SELECT = (
    "SELECT gf_contracts.*, gf_units.code AS unit_code,"
    " gf_units.status AS unit_status, gf_units.rated_w AS unit_rated_w,"
    " gf_units.operating_w AS unit_operating_w,"
    " gf_units.inertia_milli_s AS unit_inertia_milli_s"
    " FROM gf_contracts JOIN gf_units ON gf_units.id = gf_contracts.unit_id"
)
_CONTRACT_SPEC: Spec = (
    "code",
    ("unit", "unit_code"),
    "buyer",
    "service",
    "starts_on",
    "ends_on",
    "committed_w",
    kw_field("committed_kw", "committed_w"),
    "min_inertia_milli_s",
    "rate_cents_per_kw_month",
    cents_field("rate_usd_per_kw_month", "rate_cents_per_kw_month"),
    "response_deadline_ms",
    "status",
    "created_by",
    *SPEC_TAIL,
)
contract_row = row_lookup(_CONTRACT_SELECT, "gf_contracts", "grid-forming contract")


def present_contract(store: Store, row: Row) -> Payload:
    presented = present(row, _CONTRACT_SPEC)
    totals = require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM gf_events WHERE contract_id = ?"
            "   AND status = 'verified') AS verified_events,"
            " (SELECT COUNT(*) FROM gf_settlements WHERE contract_id = ?"
            "   AND status = 'draft') AS draft_settlements,"
            " (SELECT COALESCE(SUM(amount_cents), 0) FROM gf_settlements"
            "   WHERE contract_id = ? AND status IN ('confirmed','settled'))"
            "   AS confirmed_amount_cents,"
            " (SELECT COALESCE(SUM(delivered_wh), 0) FROM gf_settlements"
            "   WHERE contract_id = ? AND status IN ('confirmed','settled'))"
            "   AS delivered_wh",
            (row["id"],) * 4,
        )
    )
    headroom = int(row["unit_rated_w"]) - int(row["unit_operating_w"])
    presented["headroom_w"] = headroom
    presented["committed_headroom_bp"] = ratio_bp(int(row["committed_w"]), headroom)
    presented["term_days"] = (
        parse_day(str(row["ends_on"])) - parse_day(str(row["starts_on"]))
    ).days
    for key in ("verified_events", "draft_settlements", "confirmed_amount_cents", "delivered_wh"):
        presented[key] = int(totals[key])
    return presented


get_contract = derived_presenter(contract_row, present_contract)
list_contracts = presenting_lister(
    "list_contracts",
    _CONTRACT_SELECT,
    _CONTRACT_SPEC,
    "gf_contracts.code",
    (
        ("unit_code", "gf_units.code", validate.optional_code),
        ("status", "gf_contracts.status", validate.choice_filter(CONTRACT_STATUSES, "status")),
        ("service", "gf_contracts.service", validate.choice_filter(SERVICES, "service")),
    ),
    get_contract,
)


def _overlap(
    store: Store, unit_id: object, service: str, starts: str, ends: str, exclude_id: object = None
) -> Row | None:
    return store.fetch_one(
        "SELECT code FROM gf_contracts WHERE unit_id = ? AND service = ?"
        " AND status IN ('draft','active','suspended')"
        " AND starts_on < ? AND ? < ends_on AND id IS NOT ? ORDER BY code LIMIT 1",
        (unit_id, service, ends, starts, exclude_id),
    )


def _check_promise(
    store: Store, unit: Row, committed_w: int, min_inertia: int, exclude_id: object = None
) -> None:
    if min_inertia > int(unit["inertia_milli_s"]):
        raise errors.ValidationError(
            "contract promises more inertia than the unit is tuned for",
            code="inertia_above_tuning",
        )
    headroom = int(unit["rated_w"]) - int(unit["operating_w"])
    others = require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(committed_w), 0) AS total FROM gf_contracts"
            " WHERE unit_id = ? AND status = 'active' AND id IS NOT ?",
            (unit["id"], exclude_id),
        )
    )
    if int(others["total"]) + committed_w > headroom:
        raise errors.ConflictError(
            f"committed watts exceed the unit headroom of {headroom} W",
            code="headroom_exceeded",
        )


def add_contract(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    buyer: str,
    service: str,
    starts_on: str,
    ends_on: str,
    committed_w: int,
    min_inertia_milli_s: int,
    rate_cents_per_kw_month: int,
    response_deadline_ms: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    buyer = validate.require_name(buyer, "buyer")
    service = validate.require_choice(service, SERVICES, "service")
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    if ends <= starts:
        raise errors.ValidationError("ends_on must be after starts_on", code="bad_term")
    require_positive(committed_w, "committed")
    require_positive(rate_cents_per_kw_month, "rate")
    if not 500 <= min_inertia_milli_s <= 20_000:
        raise errors.ValidationError(
            "minimum inertia must be between 0.5 s and 20 s", code="inertia_out_of_range"
        )
    if not 1 <= response_deadline_ms <= 5000:
        raise errors.ValidationError(
            "response deadline must be between 1 ms and 5000 ms", code="deadline_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = gridforming.unit_row(store, unit_code)
        if unit["status"] == "retired":
            raise errors.ConflictError(
                f"grid-forming unit {unit_code} is retired", code="unit_retired"
            )
        _check_promise(store, unit, committed_w, min_inertia_milli_s)
        clash = _overlap(store, unit["id"], service, starts.isoformat(), ends.isoformat())
        if clash is not None:
            raise errors.ConflictError(
                f"{service} already sold by contract {clash['code']} over those dates",
                code="service_overlap",
            )
        return create_row(
            store,
            actor,
            table="gf_contracts",
            label="grid-forming contract",
            values={
                "code": code,
                "unit_id": unit["id"],
                "buyer": buyer,
                "service": service,
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "committed_w": committed_w,
                "min_inertia_milli_s": min_inertia_milli_s,
                "rate_cents_per_kw_month": rate_cents_per_kw_month,
                "response_deadline_ms": response_deadline_ms,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="gfcontract.add",
            entity="gf_contract",
            detail=f"{service} from {unit_code}",
            present_row=lambda s, c: get_contract(s, c),
        )


def _contract_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active":
            if row["unit_status"] != "active":
                raise errors.ConflictError(
                    f"contract {code} cannot activate while its unit is" f" {row['unit_status']}",
                    code="unit_not_active",
                )
            unit = gridforming.unit_row(store, str(row["unit_code"]))
            _check_promise(
                store, unit, int(row["committed_w"]), int(row["min_inertia_milli_s"]), row["id"]
            )
            clash = _overlap(
                store,
                row["unit_id"],
                str(row["service"]),
                str(row["starts_on"]),
                str(row["ends_on"]),
                row["id"],
            )
            # A suspended sibling is not selling; only a second active
            # sale of the same service over the same dates conflicts.
            if (
                clash is not None
                and store.fetch_one(
                    "SELECT code FROM gf_contracts WHERE code = ? AND status = 'active'",
                    (clash["code"],),
                )
                is not None
            ):
                raise errors.ConflictError(
                    f"{row['service']} already active under contract {clash['code']}",
                    code="service_overlap",
                )
        if target == "terminated":
            draft = store.fetch_one(
                "SELECT code FROM gf_settlements WHERE contract_id = ?"
                " AND status = 'draft' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if draft is not None:
                raise errors.ConflictError(
                    f"contract {code} still has draft settlement {draft['code']}",
                    code="settlements_draft",
                )

    return guard


set_contract_status = status_setter(
    CONTRACT_STATUSES,
    table="gf_contracts",
    label="grid-forming contract",
    lookup=contract_row,
    transitions=CONTRACT_TRANSITIONS,
    audit_action="gfcontract.status",
    entity="gf_contract",
    get_one=get_contract,
    guard_factory=_contract_guard,
    expires_on="ends_on",
)
