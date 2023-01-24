"""Portfolio rollups, report packs and audit slices, via the CLI."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import (
    Runner,
    active_lease,
    add_crew_member,
    add_second_site,
    command_factory,
    january_settlement,
)
from tests.conftest import err_status as err

pack = command_factory(
    ("pack", "add"),
    {
        "--title": "JanuaryPack",
        "--period-start": "2026-01-01",
        "--period-end": "2026-02-01",
    },
    "PACK-01",
)


def lines_by_metric(payload: object) -> dict[tuple[str, str], int]:
    return {
        (line["section"], line["metric"]): line["value"]
        for line in payload["pack"]["lines"]  # type: ignore[index]
    }


def test_rollup_capacity_open_items_and_flags(seeded: Runner) -> None:
    add_second_site(seeded)
    seeded(
        "asset",
        "add",
        "PV-02",
        "--site",
        "SITE-02",
        "--kind",
        "solar_array",
        "--name",
        "SouthArray",
        "--rated-kw",
        "200",
    )
    seeded("work", "add", "WO-01", "--asset", "PV-01", "--title", "Inspect")
    seeded(
        "fault",
        "add",
        "FLT-01",
        "--asset",
        "PV-01",
        "--detected-at",
        "2026-01-05T00:00:00Z",
        "--severity",
        "major",
        "--description",
        "StringDown",
    )
    seeded(
        "incident",
        "report",
        "INC-01",
        "--site",
        "SITE-01",
        "--kind",
        "near_miss",
        "--severity",
        "critical",
        "--occurred-at",
        "2026-01-10T00:00:00Z",
        "--description",
        "ArcFlashNearMiss",
    )
    seeded(
        "alarm-rule",
        "add",
        "TEMP-HI",
        "--site",
        "SITE-01",
        "--name",
        "HotPanel",
        "--metric",
        "temperature",
        "--comparator",
        "above",
        "--threshold",
        "60",
        "--severity",
        "critical",
    )
    seeded(
        "alarm",
        "raise",
        "ALM-01",
        "--rule",
        "TEMP-HI",
        "--value",
        "70",
        "--at",
        "2026-01-06T00:00:00Z",
    )
    active_lease(seeded)
    seeded("lease", "schedule", "LSE-01")
    add_crew_member(seeded)
    seeded(
        "competency",
        "requirement-add",
        "REQ-01",
        "--role",
        "electrician",
        "--kind",
        "electrical",
        "--level",
        "3",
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
    text_status, _, text = seeded("portfolio", "rollup", "--as-of", "2026-03-15", as_json=False)
    assert text_status == 1 and "overdue rent 3000.00 USD" in text


def test_rollup_clean_when_linked_and_no_gaps(seeded: Runner) -> None:
    seeded(
        "topology",
        "link",
        "LNK-01",
        "--parent",
        "PV-01",
        "--child",
        "BAT-01",
        "--kind",
        "aux_of",
        "--valid-from",
        "2026-01-01",
    )
    status, payload, _ = seeded("portfolio", "rollup", "--as-of", "2026-02-01")
    rollup = payload["rollup"]  # type: ignore[index]
    assert status == 0 and rollup["negative"] is False
    assert rollup["fleet"]["orphan_count"] == 0
    flag_status, _, text = seeded("portfolio", "flags", "--as-of", "2026-02-01", as_json=False)
    assert flag_status == 0 and "no portfolio flags" in text
    assert err(seeded, "portfolio rollup --as-of 2026-13-01") == (2, "bad_date")


def test_portfolio_audit_slice_counts(seeded: Runner) -> None:
    add_crew_member(seeded)
    seeded("crew", "status", "CR-01", "inactive", actor="hr.lead")
    status, payload, _ = seeded(
        "portfolio",
        "audit",
        "--from",
        "2000-01-01T00:00:00Z",
        "--to",
        "2100-01-01T00:00:00Z",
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
        "portfolio",
        "audit",
        "--from",
        "2000-01-01T00:00:00Z",
        "--to",
        "2000-01-02T00:00:00Z",
    )
    assert empty_status == 0 and empty["audit"]["total"] == 0  # type: ignore[index]
    assert empty["audit"]["first_at"] is None  # type: ignore[index]
    assert err(
        seeded,
        "portfolio audit --from 2026-02-01T00:00:00Z --to 2026-01-01T00:00:00Z",
    ) == (2, "bad_period")


def _january_pack_data(seeded: Runner) -> None:
    january_settlement(seeded)
    active_lease(seeded)
    seeded("lease", "schedule", "LSE-01")
    seeded(
        "incident",
        "report",
        "INC-01",
        "--site",
        "SITE-01",
        "--kind",
        "injury",
        "--severity",
        "critical",
        "--occurred-at",
        "2026-01-10T00:00:00Z",
        "--description",
        "FallFromLadder",
    )
    seeded("budget", "add", "BUD-01", "--year", "2026", "--amount-usd", "250", "--site", "SITE-01")
    seeded(
        "budget",
        "allocate",
        "BUD-01",
        "--category",
        "contractors",
        "--month",
        "1",
        "--amount-usd",
        "250",
    )
    seeded("budget", "approve", "BUD-01", actor="finance.lead")
    add_crew_member(seeded)
    seeded(
        "competency",
        "requirement-add",
        "REQ-01",
        "--role",
        "electrician",
        "--kind",
        "electrical",
        "--level",
        "3",
    )


def test_pack_snapshot_exact_lines(seeded: Runner) -> None:
    _january_pack_data(seeded)
    status, payload, _ = pack(seeded)
    draft = payload["pack"]  # type: ignore[index]
    assert status == 0 and draft["status"] == "draft" and draft["line_count"] == 0
    assert draft["period_days"] == 31
    assert err(seeded, "pack approve PACK-01", actor="finance.lead") == (1, "bad_transition")
    gen_status, generated, _ = seeded("pack", "generate", "PACK-01")
    assert gen_status == 0 and generated["pack"]["status"] == "generated"  # type: ignore[index]
    assert generated["pack"]["generated_by"] == "ops.lead"  # type: ignore[index]
    values = lines_by_metric(generated)
    assert values[("capacity", "installed_rated_w")] == 750_000
    assert values[("capacity", "operating_bp")] == 10000
    assert values[("capacity_solar_array", "operating_w")] == 500_000
    assert values[("capacity_battery", "assets")] == 1
    assert values[("energy", "export_wh")] == 2_400_000
    assert values[("energy", "import_wh")] == 200_000
    assert values[("settlements", "finalized_count")] == 1
    assert values[("settlements", "net_cents")] == 20_000
    assert values[("finance", "overdue_rent_cents")] == 100_000
    assert values[("finance", "budgets_checked")] == 1
    assert values[("finance", "budget_allocated_to_date_cents")] == 25_000
    assert values[("finance", "budget_variance_cents")] == 25_000
    assert values[("safety", "incidents_in_period")] == 1
    assert values[("safety", "critical_incidents_in_period")] == 1
    assert values[("people", "crew_active")] == 1
    assert values[("people", "competency_gaps")] == 1
    assert values[("people", "competency_coverage_bp")] == 0
    assert values[("operations", "orphan_assets")] == 2
    # Audit rows are stamped at generation time, outside January.
    assert values[("audit", "entries_in_period")] == 0
    _, shown, _ = seeded("pack", "show", "PACK-01")
    assert shown["pack"]["line_count"] == len(values)  # type: ignore[index]
    assert "capacity" in shown["pack"]["sections"]  # type: ignore[index]
    _, listed, _ = seeded("pack", "list", "--status", "generated")
    assert [item["code"] for item in listed["packs"]] == ["PACK-01"]  # type: ignore[index]
    text_status, _, text = seeded("pack", "show", "PACK-01", as_json=False)
    assert text_status == 0 and "installed_rated_w" in text


def test_pack_approval_segregation_and_immutability(seeded: Runner) -> None:
    pack(seeded)
    seeded("pack", "generate", "PACK-01", actor="gen.lead")
    assert err(seeded, "pack approve PACK-01") == (1, "segregation_of_duties")
    assert err(seeded, "pack approve PACK-01", actor="gen.lead") == (
        1,
        "segregation_of_duties",
    )
    status, payload, _ = seeded("pack", "approve", "PACK-01", actor="finance.lead")
    assert status == 0 and payload["pack"]["approved_by"] == "finance.lead"  # type: ignore[index]
    assert err(seeded, "pack generate PACK-01", actor="gen.lead") == (1, "pack_approved")
    assert err(seeded, "pack approve PACK-01", actor="other.lead") == (1, "bad_transition")
    for over, expected in (
        ({"--period-end": "2026-01-01"}, (2, "bad_period")),
        ({"--period-start": "2026-02-01"}, (2, "bad_period")),
        ({"--title": " "}, (2, "blank_value")),
        ({}, (1, "duplicate_code")),
    ):
        status, payload, _ = pack(seeded, "PACK-99" if over else "PACK-01", **over)
        assert (status, payload["error"]) == expected, over  # type: ignore[index]
    assert err(seeded, "pack show PACK-99") == (1, "report_pack_not_found")
    assert err(seeded, "pack generate PACK-99") == (1, "report_pack_not_found")


def test_pack_regenerate_replaces_snapshot(seeded: Runner) -> None:
    pack(seeded)
    _, first, _ = seeded("pack", "generate", "PACK-01")
    assert lines_by_metric(first)[("capacity", "assets_total")] == 2
    seeded(
        "asset",
        "add",
        "INV-01",
        "--site",
        "SITE-01",
        "--kind",
        "inverter",
        "--name",
        "Inverter1",
        "--rated-kw",
        "100",
    )
    seeded("asset", "status", "INV-01", "installed")
    _, second, _ = seeded("pack", "generate", "PACK-01", actor="gen.lead")
    values = lines_by_metric(second)
    assert values[("capacity", "assets_total")] == 3
    assert values[("capacity", "installed_rated_w")] == 850_000
    assert second["pack"]["line_count"] == first["pack"]["line_count"]  # type: ignore[index]
    assert second["pack"]["generated_by"] == "gen.lead"  # type: ignore[index]


def test_pack_compare_deltas_and_worsening(seeded: Runner) -> None:
    _january_pack_data(seeded)
    pack(seeded)
    seeded("pack", "generate", "PACK-01")
    seeded("work", "add", "WO-01", "--asset", "PV-01", "--title", "Inspect")
    pack(
        seeded,
        "PACK-02",
        **{"--title": "FebruaryPack", "--period-start": "2026-02-01", "--period-end": "2026-03-01"},
    )
    assert err(seeded, "pack compare PACK-01 PACK-02") == (1, "pack_not_generated")
    seeded("pack", "generate", "PACK-02")
    status, payload, _ = seeded("pack", "compare", "PACK-01", "PACK-02")
    comparison = payload["comparison"]  # type: ignore[index]
    assert status == 1 and comparison["changed_count"] >= 3
    deltas = {(d["section"], d["metric"]): d for d in comparison["deltas"]}
    assert deltas[("operations", "open_work_orders")]["delta"] == 1
    assert deltas[("finance", "overdue_rent_cents")]["delta"] == 100_000
    assert deltas[("energy", "export_wh")]["delta"] == -2_400_000
    assert deltas[("capacity", "installed_rated_w")]["delta"] == 0
    assert "operations.open_work_orders" in comparison["worsened"]
    assert "finance.overdue_rent_cents" in comparison["worsened"]
    same_status, same, _ = seeded("pack", "compare", "PACK-01", "PACK-01")
    assert same_status == 0 and same["comparison"]["changed_count"] == 0  # type: ignore[index]
    text_status, _, text = seeded("pack", "compare", "PACK-01", "PACK-02", as_json=False)
    assert text_status == 1 and "worsened" in text


def test_pack_audit_and_export_round_trip(seeded: Runner, tmp_path: Path) -> None:
    pack(
        seeded,
        "PACK-YEAR",
        **{"--title": "YearPack", "--period-start": "2026-01-01", "--period-end": "2027-01-01"},
    )
    seeded("pack", "generate", "PACK-YEAR")
    status, payload, _ = seeded("pack", "audit", "PACK-YEAR")
    audit = payload["audit"]  # type: ignore[index]
    assert status == 0 and audit["pack"] == "PACK-YEAR" and audit["total"] > 0
    actions = {item["name"]: item["count"] for item in audit["by_action"]}
    assert actions["pack.add"] == 1 and actions["pack.generate"] == 1
    _, status_payload, _ = seeded("status")
    assert status_payload["schema_version"] == SCHEMA_VERSION  # type: ignore[index]
    counts = status_payload["counts"]  # type: ignore[index]
    assert counts["report_packs"] == 1 and counts["pack_lines"] > 40
    assert counts["training_courses"] == 0 and counts["competency_requirements"] == 0
    export_path = tmp_path / "export.json"
    assert seeded("export", str(export_path))[0] == 0
    document = json.loads(export_path.read_text())
    assert document["schema_version"] == SCHEMA_VERSION
    assert document["tables"]["report_packs"][0]["code"] == "PACK-YEAR"
    assert document["tables"]["pack_lines"]
    assert seeded("verify", str(export_path))[0] == 0


def test_new_mutations_require_authorized_actor(seeded: Runner) -> None:
    from solvara.cli import MUTATING, build_parser, leaf_commands

    pack(seeded)
    seeded("user", "add", "ADMIN1", "--name", "Ada", "--role", "admin", actor="ADMIN1")
    seeded("user", "add", "VIEWER1", "--name", "Vic", "--role", "viewer", actor="ADMIN1")
    for argv in (
        "training course-add CRS-01 --title T --provider P --kind electrical" " --duration-hours 2",
        "training course-status CRS-01 retired",
        "training record-add REC-01 --crew CR-01 --course CRS-01"
        " --completed-on 2026-01-01 --assessor a --result pass",
        "competency requirement-add REQ-01 --role operator --kind operations",
        "competency requirement-status REQ-01 retired",
        "pack add PACK-02 --title T --period-start 2026-01-01 --period-end 2026-02-01",
        "pack generate PACK-01",
        "pack approve PACK-01",
    ):
        status, payload, _ = seeded(*argv.split(), actor="VIEWER1")
        assert (status, payload["error"]) == (1, "viewer_read_only"), argv  # type: ignore[index]
    for argv in (
        "training course-list",
        "training expiring --as-of 2026-01-01",
        "training stats --as-of 2026-01-01",
        "competency matrix --as-of 2026-01-01",
        "pack list",
        "pack show PACK-01",
        "portfolio rollup --as-of 2026-01-01",
        "portfolio flags --as-of 2026-01-01",
    ):
        assert seeded(*argv.split(), actor="VIEWER1")[0] in (0, 1), argv
    leaves = leaf_commands(build_parser())
    for leaf in (
        "training course-add",
        "training course-list",
        "training course-show",
        "training course-status",
        "training record-add",
        "training record-list",
        "training record-show",
        "training expiring",
        "training stats",
        "competency requirement-add",
        "competency requirement-list",
        "competency requirement-show",
        "competency requirement-status",
        "competency matrix",
        "competency gaps",
        "competency crew",
        "pack add",
        "pack list",
        "pack show",
        "pack generate",
        "pack approve",
        "pack compare",
        "pack audit",
        "portfolio rollup",
        "portfolio flags",
        "portfolio audit",
    ):
        assert leaf in leaves, leaf
    for leaf in ("training record-add", "pack generate", "pack approve"):
        assert leaf in MUTATING, leaf
    for leaf in ("competency matrix", "pack compare", "portfolio rollup"):
        assert leaf not in MUTATING, leaf


def test_empty_fleet_pack_and_rollup(run: Runner) -> None:
    status, payload, _ = run("portfolio", "rollup", "--as-of", "2026-02-01")
    rollup = payload["rollup"]  # type: ignore[index]
    assert status == 0 and rollup["site_count"] == 0 and rollup["negative"] is False
    assert rollup["fleet"]["operating_bp"] is None
    assert rollup["fleet"]["installed_rated_w"] == 0
    pack(run, "PACK-EMPTY")
    gen_status, generated, _ = run("pack", "generate", "PACK-EMPTY")
    values = lines_by_metric(generated)
    assert gen_status == 0 and values[("capacity", "sites_total")] == 0
    assert ("capacity", "operating_bp") not in values
    assert ("energy", "availability_bp") not in values
    assert values[("people", "competency_cells")] == 0
    assert ("people", "competency_coverage_bp") not in values
    matrix_status, matrix, _ = run("competency", "matrix", "--as-of", "2026-02-01")
    assert matrix_status == 0 and matrix["matrix"]["cell_count"] == 0  # type: ignore[index]
