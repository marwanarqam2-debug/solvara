"""Lifecycle views, portfolio book value, end-of-life exits."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, err_status, ok
from tests.test_valuation import add_pv, value


def test_asset_lifecycle_defaults_and_valuation_life(seeded: Runner) -> None:
    add_pv(seeded)  # installed 2024-01-15
    view = ok(seeded, "lifecycle show PV-02 --as-of 2026-01-15")["lifecycle"]
    assert view["age_months"] == 24
    assert view["useful_life_months"] == 300  # solar default
    assert view["life_source"] == "kind_default"
    assert view["remaining_months"] == 276
    assert view["end_of_life_on"] == "2049-01-15"
    assert view["past_end_of_life"] is False
    assert view["book_value_cents"] is None
    value(seeded)  # life 100 months, book 96000
    view = ok(seeded, "lifecycle show PV-02 --as-of 2026-01-15")["lifecycle"]
    assert view["useful_life_months"] == 100
    assert view["life_source"] == "valuation"
    assert view["remaining_months"] == 76
    assert view["end_of_life_on"] == "2032-05-15"
    assert view["book_value_cents"] == 96_000
    # A valuation after as-of does not leak backwards.
    view = ok(seeded, "lifecycle show PV-02 --as-of 2025-01-15")["lifecycle"]
    assert view["life_source"] == "kind_default" and view["age_months"] == 12
    assert err_status(seeded, "lifecycle show PV-99 --as-of 2026-01-15")[0] == 1


def test_lifecycle_events_merge_registers(seeded: Runner) -> None:
    add_pv(seeded)
    ok(
        seeded,
        "inspection add INS-01 --asset PV-02 --at 2025-06-01T00:00:00Z"
        " --inspector tech --result pass",
    )
    ok(
        seeded,
        "fault add FLT-01 --asset PV-02 --detected-at 2025-07-01T00:00:00Z"
        " --severity minor --description Noise",
    )
    value(seeded)
    events = ok(seeded, "lifecycle events PV-02")["lifecycle_events"]
    assert [(e["at"], e["kind"]) for e in events["events"]] == [
        ("2024-01-15", "installed"),
        ("2025-06-01", "inspection"),
        ("2025-07-01", "fault"),
        ("2026-01-15", "valuation"),
    ]
    view = ok(seeded, "lifecycle show PV-02 --as-of 2026-01-15")["lifecycle"]
    assert view["open_faults"] == 1
    assert view["longest_open_fault_days"] == 198
    assert view["last_inspection"] == "INS-01"
    assert view["last_inspection_result"] == "pass"


def test_portfolio_book_value_by_site_and_kind(seeded: Runner) -> None:
    add_pv(seeded)
    value(seeded)  # PV-02 book 96000
    # Seeded PV-01 and BAT-01 are unvalued: flagged, exit 1.
    status, payload, _ = seeded("lifecycle", "report", "--as-of", "2026-01-15")
    report = payload["portfolio_value"]  # type: ignore[index]
    assert status == 1 and report["flagged"] is True
    assert report["assets"] == 3
    assert report["valued_assets"] == 1 and report["unvalued_assets"] == 2
    assert report["book_value_cents"] == 96_000
    by_kind = {row["kind"]: row for row in report["by_kind"]}
    assert by_kind["solar_array"]["assets"] == 2
    assert by_kind["solar_array"]["book_value_cents"] == 96_000
    assert by_kind["battery"]["valued_assets"] == 0
    assert report["by_site"][0]["site"] == "SITE-01"
    # Value the rest (installed dates needed) and the flag clears.
    for code in ("PV-01", "BAT-01"):
        status, payload, _ = seeded(
            "valuation",
            "add",
            f"VAL-{code}",
            "--asset",
            code,
            "--as-of",
            "2026-01-15",
            "--method",
            "straight_line",
            "--cost-usd",
            "100",
            "--useful-life-months",
            "12",
        )
        assert status == 1  # no installed_on on seeded assets
    status, payload, _ = seeded("lifecycle", "report", "--as-of", "2026-01-15", "--site", "SITE-99")
    report = payload["portfolio_value"]  # type: ignore[index]
    assert status == 0 and report["assets"] == 0 and report["flagged"] is False


def test_end_of_life_report_exits(seeded: Runner) -> None:
    add_pv(seeded, installed="2015-01-15")
    value(seeded, **{"--useful-life-months": "120"})  # age 132 > life
    status, payload, _ = seeded("lifecycle", "end-of-life", "--as-of", "2026-01-15")
    report = payload["end_of_life"]  # type: ignore[index]
    assert status == 1
    assert report["count"] == 1 and report["past_end_of_life"] == 1
    due = report["assets"][0]
    assert due["asset"] == "PV-02" and due["remaining_months"] == -12
    assert due["past_end_of_life"] is True
    # Seeded assets have no installed_on: counted unaged, not guessed.
    assert report["unaged_assets"] == 2
    # Before end of life, with a horizon that reaches it: a 2024
    # valuation (age 108 of 120 months) leaves 12 months remaining.
    value(seeded, "VAL-02", **{"--as-of": "2024-01-15", "--useful-life-months": "120"})
    status, payload, _ = seeded("lifecycle", "end-of-life", "--as-of", "2024-01-15")
    assert status == 0 and payload["end_of_life"]["count"] == 0  # type: ignore[index]
    status, payload, _ = seeded(
        "lifecycle", "end-of-life", "--as-of", "2024-01-15", "--within-months", "12"
    )
    report = payload["end_of_life"]  # type: ignore[index]
    assert status == 1 and report["count"] == 1 and report["past_end_of_life"] == 0
    assert err_status(seeded, "lifecycle end-of-life --as-of 2026-01-15 --within-months -1") == (
        2,
        "negative_value",
    )


def test_asset_life_mutating_leaves_and_docs(seeded: Runner) -> None:
    from solvara.cli import MUTATING, build_parser, leaf_commands

    leaves = leaf_commands(build_parser())
    expected_mutating = {
        "valuation add",
        "repower add",
        "repower asset-add",
        "repower asset-remove",
        "repower approve",
        "repower start",
        "repower complete",
        "repower cancel",
    }
    expected_reads = {
        "valuation list",
        "valuation show",
        "valuation schedule",
        "repower list",
        "repower show",
        "repower payback",
        "lifecycle show",
        "lifecycle events",
        "lifecycle report",
        "lifecycle end-of-life",
    }
    for leaf in expected_mutating:
        assert leaf in leaves and leaf in MUTATING, leaf
    for leaf in expected_reads:
        assert leaf in leaves and leaf not in MUTATING, leaf
    docs = Path("docs/commands.md").read_text()
    for leaf in expected_mutating | expected_reads:
        assert f"`{leaf}" in docs, leaf


def test_new_tables_export_at_current_schema(seeded: Runner, tmp_path: Path) -> None:
    add_pv(seeded)
    value(seeded)
    ok(
        seeded,
        "repower add REP-01 --site SITE-01 --title Repower --capex-usd 60"
        " --expected-uplift-percent 25",
    )
    ok(seeded, "repower asset-add REP-01 --asset PV-02 --action refurbish")
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == SCHEMA_VERSION  # type: ignore[index]
    counts = payload["counts"]  # type: ignore[index]
    assert counts["asset_valuations"] == 1
    assert counts["repowering_projects"] == 1
    assert counts["repowering_assets"] == 1
    export_path = tmp_path / "export.json"
    assert seeded("export", str(export_path))[0] == 0
    document = json.loads(export_path.read_text())
    assert document["schema_version"] == SCHEMA_VERSION
    assert document["tables"]["asset_valuations"][0]["code"] == "VAL-01"
    assert document["tables"]["repowering_assets"][0]["action"] == "refurbish"
    assert seeded("verify", str(export_path))[0] == 0
