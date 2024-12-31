"""VPP export, audit trail, health and backup behaviour."""

from __future__ import annotations

import json
from pathlib import Path

from tests.conftest import (
    Runner,
    ok,
    vpp_add_availability,
    vpp_add_baseline,
    vpp_add_bid,
    vpp_add_settlement,
    vpp_completed_signal,
    vpp_ready,
)


def _full_chain(seeded: Runner) -> None:
    """One settled VPP month: every register populated exactly once."""
    vpp_ready(seeded)
    vpp_add_availability(seeded)
    ok(seeded, "vppavailability status AVL-01 verified --on 2026-02-01", actor="qa.lead")
    vpp_completed_signal(seeded)
    vpp_add_baseline(seeded)
    ok(seeded, "vppbaseline status BASE-01 verified --on 2026-02-02", actor="qa.lead")
    vpp_add_bid(seeded)
    ok(seeded, "vppbid status BID-01 submitted")
    ok(
        seeded,
        "vppbid status BID-01 accepted --on 2026-02-09 --accepted-power-kw 80",
        actor="trader.lead",
    )
    vpp_add_settlement(seeded)
    ok(seeded, "vppsettlement status SET-01 confirmed --on 2026-03-01", actor="finance.lead")
    ok(seeded, "vppsettlement status SET-01 settled --on 2026-03-05")


def test_export_carries_every_vpp_table(seeded: Runner, tmp_path: Path) -> None:
    _full_chain(seeded)
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 65
    assert document["schema_version"] == 65
    assert document["schema_version"] == 65
    assert document["schema_version"] == 65
    tables = document["tables"]
    expected = {
        "vpp_portfolios": ["VPP-01"],
        "vpp_enrollments": ["ENR-01"],
        "vpp_dispatch_signals": ["SIG-01"],
        "vpp_market_bids": ["BID-01"],
        "vpp_baselines": ["BASE-01"],
        "vpp_settlements": ["SET-01"],
        "vpp_availability": ["AVL-01"],
    }
    for table, codes in expected.items():
        assert [row["code"] for row in tables[table]] == codes, table
    # Foreign keys in the export point at the exported parents, so
    # a fresh import can rebuild the chain in table order.
    portfolio_id = tables["vpp_portfolios"][0]["id"]
    assert tables["vpp_enrollments"][0]["portfolio_id"] == portfolio_id
    assert tables["vpp_dispatch_signals"][0]["portfolio_id"] == portfolio_id
    assert tables["vpp_market_bids"][0]["portfolio_id"] == portfolio_id
    assert tables["vpp_baselines"][0]["portfolio_id"] == portfolio_id
    assert tables["vpp_settlements"][0]["portfolio_id"] == portfolio_id
    enrollment_id = tables["vpp_enrollments"][0]["id"]
    assert tables["vpp_availability"][0]["enrollment_id"] == enrollment_id
    # The settled figures survive export exactly, in integer units.
    settlement = tables["vpp_settlements"][0]
    assert settlement["delivered_energy_wh"] == 140_000
    assert settlement["capacity_payment_cents"] == 10_000
    assert settlement["penalty_cents"] == 500
    assert settlement["status"] == "settled"
    # Verify accepts the export the tool just wrote.
    status, payload, _ = seeded("verify", str(export))
    assert status == 0 and payload["verify"]["valid"] is True  # type: ignore[index]


def test_audit_trail_records_vpp_mutations(seeded: Runner, tmp_path: Path) -> None:
    _full_chain(seeded)
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    actions = [row["action"] for row in document["tables"]["audit_log"]]
    for action in (
        "vppportfolio.add",
        "vppportfolio.status",
        "vppenrollment.add",
        "vppenrollment.status",
        "vppavailability.add",
        "vppavailability.status",
        "vppdispatch.add",
        "vppdispatch.status",
        "vppbaseline.add",
        "vppbaseline.status",
        "vppbid.add",
        "vppbid.status",
        "vppsettlement.add",
        "vppsettlement.status",
    ):
        assert action in actions, action
    # Second-person decisions are attributed to their deciders.
    audit = document["tables"]["audit_log"]
    bid_decisions = [row for row in audit if row["entity_code"] == "BID-01"]
    assert bid_decisions[-1]["actor"] == "trader.lead"
    settlement_rows = [row for row in audit if row["entity_code"] == "SET-01"]
    assert [row["actor"] for row in settlement_rows] == [
        "ops.lead",
        "finance.lead",
        "ops.lead",
    ]


def test_health_status_and_backup_with_vpp(seeded: Runner, tmp_path: Path) -> None:
    _full_chain(seeded)
    status, payload, _ = seeded("health")
    assert status == 0 and payload["health"]["integrity"] == "ok"  # type: ignore[index]
    assert payload["health"]["schema_version"] == 65  # type: ignore[index]
    assert payload["health"]["schema_version"] == 65  # type: ignore[index]
    assert payload["health"]["schema_version"] == 65  # type: ignore[index]
    assert payload["health"]["schema_version"] == 65  # type: ignore[index]
    status, payload, _ = seeded("status")
    counts = payload["counts"]  # type: ignore[index]
    assert counts["vpp_portfolios"] == 1
    assert counts["vpp_enrollments"] == 1
    assert counts["vpp_dispatch_signals"] == 1
    assert counts["vpp_market_bids"] == 1
    assert counts["vpp_baselines"] == 1
    assert counts["vpp_settlements"] == 1
    assert counts["vpp_availability"] == 1
    # Backup and restore keep the VPP chain intact and private.
    backup = tmp_path / "backup.db"
    assert seeded("backup", str(backup))[0] == 0
    assert oct(backup.stat().st_mode & 0o777) == "0o600"
    target = tmp_path / "restored.db"
    assert seeded("restore", str(backup), "--to", str(target))[0] == 0
    assert target.exists()


def test_import_into_same_database_is_partial(seeded: Runner, tmp_path: Path) -> None:
    _full_chain(seeded)
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    # Re-importing over live rows conflicts row by row and reports
    # partial failure instead of overwriting the settled chain.
    status, payload, _ = seeded("import", str(export))
    assert status == 1
    assert payload["import"]["partial"] is True  # type: ignore[index]
    assert payload["import"]["failures"]  # type: ignore[index]
    portfolio = ok(seeded, "vppportfolio show VPP-01")["vpp_portfolio"]
    assert portfolio["active_capacity_w"] == 200_000
    settlement = ok(seeded, "vppsettlement show SET-01")["vpp_settlement"]
    assert settlement["status"] == "settled"
    assert settlement["net_cents"] == 12_300
