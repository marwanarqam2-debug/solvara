"""Demand-response aggregators: the settlement counterparty register.

An aggregator pools flexible customer load and sells its reduction
to a grid operator in one market. The register fixes the envelope
every later record prices against: the maximum capacity the
aggregator may commit across overlapping programs, and the share of
a positive settlement that passes through to participants (the
aggregator keeps the remainder, and absorbs a negative net whole).
Activation needs a registration date; retiring is refused while a
program is still active, so committed capacity never outlives the
counterparty that sold it.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import optional_day
from solvara.units import require_bp, require_positive

MARKETS = ("capacity", "energy", "ancillary", "emergency")
AGGREGATOR_STATUSES = ("draft", "active", "suspended", "retired")
AGGREGATOR_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}

_SELECT = (
    "SELECT dra_aggregators.*, sites.code AS site_code"
    " FROM dra_aggregators JOIN sites ON sites.id = dra_aggregators.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "market",
    "grid_operator",
    "license_ref",
    "max_capacity_w",
    entity.kw_field("max_capacity_kw", "max_capacity_w"),
    "participant_share_bp",
    entity.bp_field("participant_share_percent", "participant_share_bp"),
    "status",
    "registered_on",
    "created_by",
    *entity.SPEC_TAIL,
)
aggregator_row = entity.row_lookup(
    _SELECT, "dra_aggregators", "demand-response aggregator", "dra_aggregator_not_found"
)
get_aggregator = entity.presenter(aggregator_row, _SPEC)
list_aggregators = entity.lister(
    "list_aggregators",
    _SELECT,
    _SPEC,
    "dra_aggregators.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "dra_aggregators.status",
            validate.choice_filter(AGGREGATOR_STATUSES, "status"),
        ),
        ("market", "dra_aggregators.market", validate.choice_filter(MARKETS, "market")),
    ),
)


def require_aggregator(store: Store, code: str, *, active: bool = False) -> Row:
    """Aggregator row for a child record; optionally only an active one."""
    row = aggregator_row(store, code)
    if active and row["status"] != "active":
        raise errors.ConflictError(
            f"demand-response aggregator {code} is {row['status']}, not active",
            code="dra_aggregator_not_active",
        )
    if row["status"] == "retired":
        raise errors.ConflictError(
            f"demand-response aggregator {code} is retired",
            code="dra_aggregator_retired",
        )
    return row


def add_aggregator(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    market: str,
    grid_operator: str,
    license_ref: str,
    max_capacity_w: int,
    participant_share_bp: int,
    registered_on: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    market = validate.require_choice(market, MARKETS, "market")
    grid_operator = validate.require_name(grid_operator, "grid_operator")
    license_ref = validate.require_name(license_ref, "license_ref")
    require_positive(max_capacity_w, "max_capacity")
    require_bp(participant_share_bp, "participant_share", positive=True)
    registered = optional_day(registered_on, "registered_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="dra_aggregators",
            label="demand-response aggregator",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "market": market,
                "grid_operator": grid_operator,
                "license_ref": license_ref,
                "max_capacity_w": max_capacity_w,
                "participant_share_bp": participant_share_bp,
                "status": "draft",
                "registered_on": registered,
                "created_by": actor,
                "note": note,
            },
            audit_action="draagg.add",
            entity="dra_aggregator",
            detail=f"{name} {market} max {max_capacity_w}W for {grid_operator}",
            lookup=aggregator_row,
            spec=_SPEC,
        )


def set_aggregator_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, AGGREGATOR_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "active" and row["registered_on"] is None:
            raise errors.ConflictError(
                f"demand-response aggregator {code} has no registered_on date",
                code="dra_aggregator_not_registered",
            )
        if target == "retired":
            open_programs = store.fetch_one(
                "SELECT COUNT(*) AS n FROM dra_programs"
                " WHERE aggregator_id = ? AND status = 'active'",
                (row["id"],),
            )
            if open_programs is not None and int(open_programs["n"]):
                raise errors.ConflictError(
                    f"demand-response aggregator {code} still has active programs",
                    code="dra_aggregator_programs_open",
                )

    return entity.lifecycle_status(
        store,
        actor,
        table="dra_aggregators",
        label="demand-response aggregator",
        lookup=aggregator_row,
        code=code,
        target=target,
        transitions=AGGREGATOR_TRANSITIONS,
        audit_action="draagg.status",
        entity="dra_aggregator",
        spec=_SPEC,
        guard=guard,
    )
