"""Portfolio rollups, report packs and audit slices, via the CLI."""

from __future__ import annotations

import json
from pathlib import Path

from tests.conftest import (
    Runner,
    active_lease,
    add_crew_member,
    add_second_site,
    command_factory,
    january_settlement,
)

pack = command_factory(
    ("pack", "add"),
    {
        "--title": "JanuaryPack",
        "--period-start": "2026-01-01",
        "--period-end": "2026-02-01",
    },
    "PACK-01",
)


def err(run: Runner, argv: str, actor: str = "ops.lead") -> tuple[int, str]:
    status, payload, _ = run(*argv.split(), actor=actor)
    assert status in (1, 2), payload
    return status, payload["error"]  # type: ignore[index,return-value]


def lines_by_metric(payload: object) -> dict[tuple[str, str], int]:
    return {
        (line["section"], line["metric"]): line["value"]
        for line in payload["pack"]["lines"]  # type: ignore[index]
    }


def test_rollup_capacity_open_items_and_flags(seeded: Runner) -> None:
    add_second_site(seeded)
    seeded(
        "asset", "add", "PV-02", "--site", "SITE-02", "--kind", "solar_array",
        "--name", "SouthArray", "--rated-kw", "200",
    )
    seeded("work", "add", "WO-01", "--asset", "PV-01", "--title", "Inspect")
    seeded(
        "fault", "add", "FLT-01", "--asset", "PV-01",
        "--detected-at", "2026-01-05T00:00:00Z", "--severity", "major",
        "--description", "StringDown",
    )
    seeded(
        "incident", "report", "INC-01", "--site", "SITE-01", "--kind", "near_miss",
        "--severity", "critical", "--occurred-at", "2026-01-10T00:00:00Z",
        "--description", "ArcFlashNearMiss",
    )
    seeded(
        "alarm-rule", "add", "TEMP-HI", "--site", "SITE-01", "--name", "HotPanel",
        "--metric", "temperature", "--comparator", "above", "--threshold", "60",
        "--severity", "critical",
    )
    seeded(
        "alarm", "raise", "ALM-01", "--rule", "TEMP-HI", "--value", "70",
        "--at", "2026-01-06T00:00:00Z",
    )
    active_lease(seeded)
    seeded("lease", "schedule", "LSE-01")
    add_crew_member(seeded)
    seeded(
        "competency", "requirement-add", "REQ-01", "--role", "electrician",
        "--kind", "electrical", "--level", "3",
    )
    status, payload, _ = seeded("portfolio", "rollup", "--as-of", "2026-03-15")
    rollup = payload["rollup"]  # type: ignore[index]
    assert status == 1 and rollup["negative"] is True and rollup["site_count"] == 2
    north, south = rollup["sites"]
    assert north["installed_rated_w"] == 750_000 and north["operating_bp"] == 3333
    assert north["capacity_by_kind"]["solar_array"]["installed_w"] == 500_000
    # The major fault moved PV-01 to faulted, leaving the battery operating.
    assert north["assets_by_status"] == {"faulted": 1, "operating": 1}
    assert north["orphan_assets"] == ["BAT-01"]
    assert north["capacity_by_kind"]["battery"]["installed_w"] == 250_000
    assert north["storage_capacity_wh"] == 1_000_000
    assert north["open_work_orders"] == 1 and north["open_faults"] == 1
    assert north["open_alarms"] == 1 and north["open_incidents"] == 1
    # Jan/Feb/Mar rent of 100000 cents each is due before 2026-03-15.
    assert north["overdue_rent_count"] == 3 and north["overdue_rent_cents"] == 300_000
    assert north["overdue_rent_usd"] == "3000.00"
    assert north["competency_gap_count"] == 1
    assert north["flags"] == ["overdue_rent", "orphan_assets", "competency_gaps"]
    assert south["assets"] == 1 and south["installed_rated_w"] == 0  # planned
    assert south["operating_bp"] is None and south["flags"] == []
    fleet = rollup["fleet"]
    assert fleet["assets"] == 3 and fleet["operating_sites"] == 1
    assert fleet["orphan_count"] == 1 and fleet["competency_gap_count"] == 1
    assert fleet["capacity_by_kind"]["solar_array"]["assets"] == 2
    flag_status, flag_payload, _ = seeded("portfolio", "flags", "--as-of", "2026-03-15")
    flags = flag_payload["flags"]  # type: ignore[index]
    assert flag_status == 1 and flags["flagged_site_count"] == 1
    assert flags["sites"][0]["site"] == "SITE-01"
    text_status, _, text = seeded(
        "portfolio", "rollup", "--as-of", "2026-03-15", as_json=False
    )
    assert text_status == 1 and "overdue rent 3000.00 USD" in text


def test_rollup_clean_when_linked_and_no_gaps(seeded: Runner) -> None:
    seeded(
        "topology", "link", "LNK-01", "--parent", "PV-01", "--child", "BAT-01",
        "--kind", "aux_of", "--valid-from", "2026-01-01",
    )
    status, payload, _ = seeded("portfolio", "rollup", "--as-of", "2026-02-01")
    rollup = payload["rollup"]  # type: ignore[index]
    assert status == 0 and rollup["negative"] is False
    assert rollup["fleet"]["orphan_count"] == 0
    flag_status, _, text = seeded(
        "portfolio", "flags", "--as-of", "2026-02-01", as_json=False
    )
    assert flag_status == 0 and "no portfolio flags" in text
    assert err(seeded, "portfolio rollup --as-of 2026-13-01") == (2, "bad_date")


def test_portfolio_audit_slice_counts(seeded: Runner) -> None:
    add_crew_member(seeded)
    seeded("crew", "status", "CR-01", "inactive", actor="hr.lead")
    status, payload, _ = seeded(
        "portfolio", "audit",
        "--from", "2000-01-01T00:00:00Z", "--to", "2100-01-01T00:00:00Z",
    )
    audit = payload["audit"]  # type: ignore[index]
    assert status == 0 and audit["total"] >= 10
    by_actor = {item["name"]: item["count"] for item in audit["by_actor"]}
    assert by_actor["hr.lead"] == 1 and by_actor["ops.lead"] == audit["total"] - 1
    by_action = {item["name"]: item["count"] for item in audit["by_action"]}
    assert by_action["crew.add"] == 1 and by_action["crew.status"] == 1
    by_entity = {item["name"]: item["count"] for item in audit["by_entity"]}
    assert by_entity["crew"] == 2
    empty_status, empty, _ = seeded(
        "portfolio", "audit",
        "--from", "2000-01-01T00:00:00Z", "--to", "2000-01-02T00:00:00Z",
    )
    assert empty_status == 0 and empty["audit"]["total"] == 0  # type: ignore[index]
    assert empty["audit"]["first_at"] is None  # type: ignore[index]
    assert err(
        seeded,
        "portfolio audit --from 2026-02-01T00:00:00Z --to 2026-01-01T00:00:00Z",
    ) == (2, "bad_period")
