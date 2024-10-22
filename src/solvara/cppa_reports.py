"""Corporate PPA reporting: portfolio CFE position and contracts.

Reports derive from the same presenters ``show`` uses. The
portfolio report exits 1 when an active buyer has verified hours
below its CFE target or no active contract at all; the contract
report exits 1 on draft settlements awaiting confirmation or an
active contract with no verified hours yet.
"""

from __future__ import annotations

from solvara import cppa, entity
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today


def portfolio_report(store: Store, *, as_of: str | None = None) -> Payload:
    rows: list[Payload] = []
    for buyer in cppa.list_buyers(store):
        cfe_bp = buyer["cfe_bp"]
        below = (
            buyer["status"] == "active"
            and cfe_bp is not None
            and int(cfe_bp) < int(buyer["target_cfe_bp"])
        )
        uncovered = buyer["status"] == "active" and int(buyer["active_contracts"]) == 0
        rows.append(
            {
                "buyer": buyer["code"],
                "region": buyer["region"],
                "status": buyer["status"],
                "target_cfe_bp": buyer["target_cfe_bp"],
                "cfe_bp": cfe_bp,
                "cfe_gap_bp": buyer["cfe_gap_bp"],
                "active_contracts": buyer["active_contracts"],
                "annual_cover_bp": buyer["annual_cover_bp"],
                "recs_retired": buyer["recs_retired"],
                "below_target": below,
                "uncovered": uncovered,
            }
        )
    active = [row for row in rows if row["status"] == "active"]
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "buyer_count": len(rows),
        "active_count": len(active),
        "below_target_count": entity.count_flag(rows, "below_target"),
        "uncovered_count": entity.count_flag(rows, "uncovered"),
        "recs_retired": entity.total_of(rows, "recs_retired"),
        "has_portfolio_concern": any(
            bool(row["below_target"]) or bool(row["uncovered"]) for row in rows
        ),
        "buyers": rows,
    }


def contract_report(
    store: Store, *, buyer_code: str | None = None, as_of: str | None = None
) -> Payload:
    if buyer_code is not None:
        cppa.buyer_row(store, buyer_code)
    rows: list[Payload] = []
    for contract in cppa.list_contracts(store, buyer_code=buyer_code):
        draft = int(contract["draft_settlements"]) > 0
        silent = contract["status"] == "active" and int(contract["verified_hours"]) == 0
        rows.append(
            {
                "contract": contract["code"],
                "buyer": contract["buyer"],
                "kind": contract["kind"],
                "technology": contract["technology"],
                "region": contract["region"],
                "status": contract["status"],
                "cfe_bp": contract["cfe_bp"],
                "verified_hours": contract["verified_hours"],
                "verified_matched_wh": contract["verified_matched_wh"],
                "recs_retired": contract["recs_retired"],
                "verified_evidence": contract["verified_evidence"],
                "draft_settlements": contract["draft_settlements"],
                "confirmed_settlement_cents": contract["confirmed_settlement_cents"],
                "draft_pending": draft,
                "silent": silent,
            }
        )
    load = entity.total_of(rows, "verified_matched_wh")
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "contract_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "physical_count": entity.count_where(rows, "kind", "physical"),
        "virtual_count": entity.count_where(rows, "kind", "virtual"),
        "verified_matched_wh": load,
        "recs_retired": entity.total_of(rows, "recs_retired"),
        "confirmed_settlement_cents": entity.total_of(rows, "confirmed_settlement_cents"),
        "draft_settlement_count": entity.total_of(rows, "draft_settlements"),
        "has_contract_concern": any(
            bool(row["draft_pending"]) or bool(row["silent"]) for row in rows
        ),
        "contracts": rows,
    }
