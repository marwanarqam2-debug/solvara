"""Aggregator contracts selling a portfolio's flexibility.

A contract commits a stated number of watts of a portfolio to one
market counterparty for a date range, at an availability price
(micro-cents per kW-hour of committed capacity), a utilisation
price (micro-cents per kWh actually delivered), a performance
threshold in basis points and a penalty share charged on the
shortfall below that threshold, optionally capped in cents.

Activation is a second-person decision: the person who drafted the
contract cannot approve it, the portfolio must be active, the
committed watts may not exceed the portfolio's active enrolled
capacity, and two live contracts for the same portfolio and market
may not overlap in time — the same flexibility cannot be sold
twice into one market. A contract with open (scheduled or
dispatched) events cannot be suspended, expired or terminated
until those events finish, and expiry is refused before the end
date has passed.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.flexibility import active_capacity_w, portfolio_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_cents, format_kw, ratio_bp, require_bp, require_positive

MARKETS = ("capacity", "balancing", "wholesale", "distribution", "ancillary")
CONTRACT_STATUSES = ("draft", "active", "suspended", "expired", "terminated")
CONTRACT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "terminated"),
    "active": ("suspended", "expired", "terminated"),
    "suspended": ("active", "terminated"),
    "expired": (),
    "terminated": (),
}

_SELECT = (
    "SELECT flex_contracts.*, flex_portfolios.code AS portfolio_code,"
    " flex_portfolios.status AS portfolio_status,"
    " flex_portfolios.baseline_method AS baseline_method,"
    " sites.code AS site_code FROM flex_contracts"
    " JOIN flex_portfolios ON flex_portfolios.id = flex_contracts.portfolio_id"
    " JOIN sites ON sites.id = flex_portfolios.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("portfolio", "portfolio_code"),
    ("site", "site_code"),
    "counterparty",
    "market",
    "starts_on",
    "ends_on",
    "committed_w",
    entity.kw_field("committed_kw", "committed_w"),
    "availability_micro_cents_per_kw_hour",
    entity.price_field("availability_usd_per_kw_hour", "availability_micro_cents_per_kw_hour"),
    "utilisation_micro_cents_per_kwh",
    entity.price_field("utilisation_usd_per_kwh", "utilisation_micro_cents_per_kwh"),
    "penalty_bp",
    entity.bp_field("penalty_percent", "penalty_bp"),
    "threshold_bp",
    entity.bp_field("threshold_percent", "threshold_bp"),
    "penalty_cap_cents",
    entity.cents_field("penalty_cap_usd", "penalty_cap_cents", optional=True),
    "baseline_method",
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
contract_row = entity.row_lookup(_SELECT, "flex_contracts", "flex contract")


def present_contract(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM flex_events WHERE contract_id = ?)"
            "   AS event_count,"
            " (SELECT COUNT(*) FROM flex_events WHERE contract_id = ?"
            "   AND status IN ('scheduled','dispatched')) AS open_event_count,"
            " (SELECT COUNT(*) FROM flex_events WHERE contract_id = ?"
            "   AND status = 'settled') AS settled_event_count,"
            " (SELECT COALESCE(SUM(flex_settlements.net_cents), 0)"
            "   FROM flex_settlements"
            "   JOIN flex_events ON flex_events.id = flex_settlements.event_id"
            "   WHERE flex_events.contract_id = ?"
            "   AND flex_settlements.status IN ('confirmed','paid'))"
            "   AS settled_net_cents,"
            " (SELECT COALESCE(SUM(flex_settlements.penalty_cents), 0)"
            "   FROM flex_settlements"
            "   JOIN flex_events ON flex_events.id = flex_settlements.event_id"
            "   WHERE flex_events.contract_id = ?"
            "   AND flex_settlements.status IN ('confirmed','paid'))"
            "   AS settled_penalty_cents",
            (row["id"],) * 5,
        )
    )
    capacity = active_capacity_w(store, row["portfolio_id"])
    presented["active_capacity_w"] = capacity
    presented["committed_share_of_capacity_bp"] = ratio_bp(int(row["committed_w"]), capacity)
    presented["event_count"] = int(totals["event_count"])
    presented["open_event_count"] = int(totals["open_event_count"])
    presented["settled_event_count"] = int(totals["settled_event_count"])
    presented["settled_net_cents"] = int(totals["settled_net_cents"])
    presented["settled_net_usd"] = format_cents(int(totals["settled_net_cents"]))
    presented["settled_penalty_cents"] = int(totals["settled_penalty_cents"])
    return presented


get_contract = entity.derived_presenter(contract_row, present_contract)
list_contracts = entity.presenting_lister(
    "list_contracts",
    _SELECT,
    _SPEC,
    "flex_contracts.code",
    (
        ("portfolio_code", "flex_portfolios.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "flex_contracts.status", validate.choice_filter(CONTRACT_STATUSES, "status")),
        ("market", "flex_contracts.market", validate.choice_filter(MARKETS, "market")),
        ("counterparty", "flex_contracts.counterparty", validate.name_filter("counterparty")),
    ),
    get_contract,
)


def add_contract(
    store: Store,
    actor: str,
    *,
    code: str,
    portfolio_code: str,
    counterparty: str,
    market: str,
    starts_on: str,
    ends_on: str,
    committed_w: int,
    availability_micro_cents_per_kw_hour: int,
    utilisation_micro_cents_per_kwh: int,
    penalty_bp: int = 5000,
    threshold_bp: int = 8000,
    penalty_cap_cents: int | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    counterparty = validate.require_name(counterparty, "counterparty")
    market = validate.require_choice(market, MARKETS, "market")
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on")
    if end <= start:
        raise ValidationError("ends_on must be after starts_on", code="bad_period")
    require_positive(committed_w, "committed_kw")
    for value, field in (
        (availability_micro_cents_per_kw_hour, "availability price"),
        (utilisation_micro_cents_per_kwh, "utilisation price"),
    ):
        if value < 0:
            raise ValidationError(f"{field} must not be negative", code="negative_value")
    require_bp(penalty_bp, "penalty")
    require_bp(threshold_bp, "threshold", positive=True)
    if penalty_cap_cents is not None and penalty_cap_cents < 0:
        raise ValidationError("penalty cap must not be negative", code="negative_value")
    note = validate.optional_text(note, "note")
    with store.transaction():
        portfolio = portfolio_row(store, portfolio_code)
        if portfolio["status"] == "retired":
            raise ConflictError(
                f"flex portfolio {portfolio_code} is retired", code="portfolio_retired"
            )
        return entity.create_row(
            store,
            actor,
            table="flex_contracts",
            label="flex contract",
            values={
                "code": code,
                "portfolio_id": portfolio["id"],
                "counterparty": counterparty,
                "market": market,
                "starts_on": start.isoformat(),
                "ends_on": end.isoformat(),
                "committed_w": committed_w,
                "availability_micro_cents_per_kw_hour": availability_micro_cents_per_kw_hour,
                "utilisation_micro_cents_per_kwh": utilisation_micro_cents_per_kwh,
                "penalty_bp": penalty_bp,
                "threshold_bp": threshold_bp,
                "penalty_cap_cents": penalty_cap_cents,
                "status": "draft",
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "note": note,
            },
            audit_action="flexcontract.add",
            entity="flex_contract",
            detail=(
                f"{market} {format_kw(committed_w)} kW committed"
                f" to {counterparty} from {portfolio_code}"
            ),
            present_row=lambda s, c: get_contract(s, c),
        )


def require_active_contract(store: Store, code: str) -> Row:
    contract = contract_row(store, code)
    if contract["status"] != "active":
        raise ConflictError(
            f"flex contract {code} is {contract['status']}, not active",
            code="contract_not_active",
        )
    return contract


def _check_activation(store: Store, actor: str, row: Row) -> None:
    entity.require_second_person(
        row["created_by"],
        actor,
        f"flex contract {row['code']} was drafted by {actor};" " a second person must approve it",
    )
    if row["portfolio_status"] != "active":
        raise ConflictError(
            f"portfolio {row['portfolio_code']} is {row['portfolio_status']};"
            " the contract cannot activate",
            code="portfolio_not_active",
        )
    capacity = active_capacity_w(store, row["portfolio_id"])
    if int(row["committed_w"]) > capacity:
        raise ConflictError(
            f"contract {row['code']} commits {format_kw(int(row['committed_w']))} kW"
            f" but portfolio {row['portfolio_code']} has only"
            f" {format_kw(capacity)} kW of active capacity",
            code="committed_above_capacity",
        )
    overlap = entity.overlapping_code(
        store,
        "flex_contracts",
        equals={"portfolio_id": row["portfolio_id"], "market": row["market"]},
        statuses=("active",),
        row=row,
    )
    if overlap is not None:
        raise ConflictError(
            f"contract {row['code']} overlaps active {row['market']} contract"
            f" {overlap} for portfolio {row['portfolio_code']}",
            code="contract_overlap",
        )


def set_contract_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CONTRACT_STATUSES, "status")
    day = parse_day(on, "approved_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = contract_row(store, code)
        entity.check_transition(
            "flex contract", code, str(row["status"]), target, CONTRACT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active":
            _check_activation(store, actor, row)
            if row["approved_by"] is None:
                if day < str(row["starts_on"]):
                    # Approval may precede the start; it may not be
                    # backdated before the contract was drafted into
                    # existence, which created_at records.
                    created_day = str(row["created_at"])[:10]
                    if day < created_day:
                        raise ValidationError(
                            f"approved_on {day} precedes contract creation {created_day}",
                            code="approved_before_creation",
                        )
                extra = {"approved_by": actor, "approved_on": day}
        if target in ("suspended", "expired", "terminated"):
            open_event = store.fetch_one(
                "SELECT code FROM flex_events WHERE contract_id = ?"
                " AND status IN ('scheduled','dispatched') ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if open_event is not None:
                raise ConflictError(
                    f"flex contract {code} has open event {open_event['code']};"
                    " finish or cancel it first",
                    code="contract_has_open_event",
                )
        entity.apply_status_change(
            store,
            actor,
            table="flex_contracts",
            label="flex contract",
            row=row,
            target=target,
            transitions=CONTRACT_TRANSITIONS,
            audit_action="flexcontract.status",
            entity="flex_contract",
            expires_on=str(row["ends_on"]),
            extra=extra,
        )
        return get_contract(store, code)
