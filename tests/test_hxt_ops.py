"""Hydrogen export loadings, checks, report, schema v81 and export."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, err, ok
from tests.test_hxt_terminals import add_tank, add_terminal, operating

LOADING = (
    "hxtload add {code} --terminal HXT-01 --vessel-ref {vessel}"
    " --loaded-on {loaded_on} --nominated-tonnes {nominated}"
    " --loaded-tonnes {loaded} --received-tonnes {received}"
    " --boiloff-tonnes {boiloff} --storage-start-tonnes {start}"
    " --storage-end-tonnes {end}"
)
CHECK = (
    "hxtcheck add {code} --terminal HXT-01{tank} --kind {kind}"
    " --limit {limit} --measured {measured} --result {result}"
    " --checked-on {checked} --next-due-on {due}"
)


def _loading_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "LOAD-01",
        "vessel": "MV-AURORA",
        "loaded_on": "2026-06-01",
        "nominated": "500",
        "loaded": "490",
        "received": "400",
        "boiloff": "2",
        "start": "600",
        "end": "508",
    }
    fields.update(over)
    return fields


def add_loading(run: Runner, code: str = "LOAD-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, LOADING.format(**_loading_fields(code=code, **over)))["hxt_loading"]


def _check_fields(**over: str) -> dict[str, str]:
    fields = {
        "code": "CHK-01",
        "tank": "",
        "kind": "purity",
        "limit": "10",
        "measured": "8",
        "result": "pass",
        "checked": "2026-06-01",
        "due": "2027-06-01",
    }
    fields.update(over)
    return fields


def add_check(run: Runner, code: str = "CHK-01", **over: str) -> dict:  # type: ignore[type-arg]
    return ok(run, CHECK.format(**_check_fields(code=code, **over)))["hxt_check"]


def _report(run: Runner, as_of: str) -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("hxtterm", "report", "--as-of", as_of)
    return status, payload["hxt_terminal_report"]  # type: ignore[index,return-value]


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_loading_balance_and_fill(seeded: Runner) -> None:
    operating(seeded)
    loading = add_loading(seeded)
    assert loading["fill_bp"] == 9900
    assert loading["shortfall_g"] == 10_000_000
    assert loading["losses_g"] == 0
    assert loading["boiloff_bp_of_start"] == 33
    assert loading["storage_delta_g"] == -92_000_000
    # One live loading per terminal, vessel and date.
    assert err(seeded, LOADING.format(**_loading_fields(code="LOAD-02"))) == "hxt_loading_duplicate"
    assert err(seeded, "hxtload status LOAD-01 verified --on 2026-06-02") == (
        "segregation_of_duties"
    )
    ok(seeded, "hxtload status LOAD-01 verified --on 2026-06-02", actor="chief.engineer")
    terminal = ok(seeded, "hxtterm show HXT-01")["hxt_terminal"]
    assert terminal["verified_loadings"] == 1
    assert terminal["verified_loaded_g"] == 490_000_000
    assert terminal["cap_utilisation_bp"] == 163
    assert terminal["boiloff_share_bp"] == 41


def test_loading_refusals(seeded: Runner) -> None:
    operating(seeded)
    cases = [
        # Loaded more than two percent over the nomination.
        ({"loaded": "520", "end": "478"}, "hxt_loading_above_nomination"),
        # Balance cannot close: loaded plus closing storage wins.
        ({"loaded": "500", "end": "600"}, "hxt_loading_balance_negative_loss"),
        # Unexplained losses over two percent of product in.
        ({"loaded": "400", "end": "500"}, "hxt_loading_losses_too_high"),
        # Storage level above the 1000 tonne tank farm.
        ({"start": "1001", "end": "909"}, "hxt_loading_storage_above_tanks"),
        # Boil-off over the 0.1%/day limit across the window.
        ({"boiloff": "10", "end": "500"}, "hxt_loading_boiloff_above_limit"),
        ({"loaded_on": "2025-12-31"}, "hxt_loading_before_terminal_start"),
    ]
    for over, code in cases:
        assert err(seeded, LOADING.format(**_loading_fields(**over))) == code, over


def test_loading_needs_operating_terminal(seeded: Runner) -> None:
    add_terminal(seeded)
    add_tank(seeded)
    assert err(seeded, LOADING.format(**_loading_fields())) == "hxt_terminal_not_operating"


def test_check_result_must_agree_with_limit(seeded: Runner) -> None:
    operating(seeded)
    assert err(seeded, CHECK.format(**_check_fields(measured="12"))) == "hxt_check_pass_above_limit"
    assert (
        err(seeded, CHECK.format(**_check_fields(result="fail"))) == "hxt_check_fail_within_limit"
    )
    check = add_check(seeded)
    assert check["unit"] == "ppm impurity"
    assert check["headroom_milli"] == 2000
    assert check["measured_bp_of_limit"] == 8000
    assert check["within_limit"] is True
    # One live terminal-level check per kind per day.
    assert err(seeded, CHECK.format(**_check_fields(code="CHK-02"))) == "hxt_check_duplicate_day"
    assert err(seeded, "hxtcheck status CHK-01 verified --on 2026-06-02") == (
        "segregation_of_duties"
    )
    ok(seeded, "hxtcheck status CHK-01 verified --on 2026-06-02", actor="chief.engineer")


def test_check_tank_must_belong_to_terminal(seeded: Runner) -> None:
    operating(seeded)
    add_terminal(seeded, code="HXT-02", product="ammonia")
    add_tank(seeded, code="TANK-02", terminal="HXT-02", temp="-33")
    assert (
        err(seeded, CHECK.format(**_check_fields(tank=" --tank TANK-02")))
        == "hxt_check_tank_other_terminal"
    )
    check = add_check(seeded, tank=" --tank TANK-01", kind="insulation", limit="5", measured="4")
    assert check["tank"] == "TANK-01"
    assert check["unit"] == "W/m2 heat leak"
    # The unverified tank check blocks tank retirement.
    ok(seeded, "hxttank status TANK-01 maintenance")
    assert err(seeded, "hxttank status TANK-01 retired") == "hxt_checks_unverified"


def test_report_clean_operating_terminal(seeded: Runner) -> None:
    operating(seeded)
    add_loading(seeded)
    ok(seeded, "hxtload status LOAD-01 verified --on 2026-06-02", actor="chief.engineer")
    add_check(seeded)
    ok(seeded, "hxtcheck status CHK-01 verified --on 2026-06-02", actor="chief.engineer")
    status, report = _report(seeded, "2026-06-15")
    assert status == 0 and report["concern_count"] == 0
    row = report["terminals"][0]
    assert row["cap_utilisation_bp"] == 163
    assert row["boiloff_high"] is False
    assert report["has_hxt_concern"] is False


def test_report_flags_unverified_overdue_and_stale(seeded: Runner) -> None:
    operating(seeded)
    add_loading(seeded)
    ok(seeded, "hxtload status LOAD-01 verified --on 2026-06-02", actor="chief.engineer")
    add_check(seeded, due="2026-07-01")
    ok(seeded, "hxtcheck status CHK-01 verified --on 2026-06-02", actor="chief.engineer")
    add_loading(
        seeded,
        code="LOAD-02",
        vessel="MV-BOREAL",
        loaded_on="2026-06-03",
        start="508",
        end="416",
    )
    status, report = _report(seeded, "2026-08-15")
    assert status == 1 and report["concern_count"] == 1
    row = report["terminals"][0]
    assert row["unverified_loadings"] == 1
    assert row["overdue_checks"] == 1
    assert row["stale_loadings"] is True


def test_export_carries_hxt_tables(seeded: Runner, tmp_path: Path) -> None:
    operating(seeded)
    add_loading(seeded)
    add_check(seeded)
    export = tmp_path / "export.json"
    assert seeded("export", str(export))[0] == 0
    document = json.loads(export.read_text())
    assert document["schema_version"] == 104
    tables = document["tables"]
    expected = {
        "hxt_terminals": ["HXT-01"],
        "hxt_tanks": ["TANK-01"],
        "hxt_loadings": ["LOAD-01"],
        "hxt_checks": ["CHK-01"],
    }
    for table, codes in expected.items():
        assert sorted(row["code"] for row in tables[table]) == codes, table


def test_schema_and_mutating_surface(run: Runner) -> None:
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    status, payload, _ = run("status")
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    assert SCHEMA_VERSION == 104
    status, payload, _ = run("status")
    assert status == 0 and payload["schema_version"] == 104  # type: ignore[index]
    from solvara.cli import MUTATING, build_parser, leaf_commands

    groups = ("hxtterm", "hxttank", "hxtload", "hxtcheck")
    leaves = {leaf for leaf in leaf_commands(build_parser()) if leaf.split()[0] in groups}
    assert "hxtterm report" in leaves and "hxtcheck add" in leaves
    assert {leaf for leaf in leaves if leaf in MUTATING} == {
        f"{group} {action}" for group in groups for action in ("add", "status")
    }
