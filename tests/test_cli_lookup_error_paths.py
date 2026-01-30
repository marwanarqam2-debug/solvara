"""CLI lookup and validation error paths across core registers.

Every register answers an unknown code, a duplicate code, a bad
parent reference and a malformed value with a stable typed
error and a documented exit status: 1 for not-found/conflict,
2 for validation, and argparse usage errors (also 2) for
unknown commands, verbs and choice values. These pins run
through the real entry point so a register that starts crashing
or answering with the wrong code is caught here.
"""

from __future__ import annotations

import pytest

from tests.conftest import Runner, err_status, ok


@pytest.mark.parametrize(
    ("group", "code"),
    [
        ("site", "site_not_found"),
        ("asset", "asset_not_found"),
        ("meter", "meter_not_found"),
        ("work", "work_order_not_found"),
        ("contractor", "contractor_not_found"),
        ("destank", "storage_tank_not_found"),
        ("destankmove", "tank_move_not_found"),
    ],
)
def test_show_unknown_code_is_typed_not_found(seeded: Runner, group: str, code: str) -> None:
    assert err_status(seeded, f"{group} show NOPE-01") == (1, code)


def test_duplicate_codes_conflict_and_write_nothing(seeded: Runner) -> None:
    assert err_status(
        seeded,
        "site add SITE-01 --name Duplicate --kind hybrid --grid-limit-kw 1",
    ) == (1, "duplicate_code")
    assert err_status(
        seeded,
        "asset add PV-01 --site SITE-01 --kind solar_array" " --name Duplicate --rated-kw 1",
    ) == (1, "duplicate_code")
    counts = ok(seeded, "status")["counts"]
    assert counts["sites"] == 1
    assert counts["assets"] == 2


def test_unknown_parent_references_are_not_found(seeded: Runner) -> None:
    assert err_status(
        seeded,
        "asset add PV-02 --site NOPE-01 --kind solar_array --name A --rated-kw 10",
    ) == (1, "site_not_found")
    assert err_status(seeded, "meter add M-02 --site NOPE-01 --kind export") == (
        1,
        "site_not_found",
    )
    counts = ok(seeded, "status")["counts"]
    assert counts["assets"] == 2


@pytest.mark.parametrize(
    ("command", "code"),
    [
        (
            "site add SITE-02 --name X --kind hybrid --grid-limit-kw -5",
            "negative_value",
        ),
        (
            "site add SITE-02 --name X --kind hybrid --grid-limit-kw abc",
            "not_a_number",
        ),
        ("site add 'bad code!' --name X --kind hybrid --grid-limit-kw 1", "bad_code"),
    ],
)
def test_malformed_values_are_validation_errors(seeded: Runner, command: str, code: str) -> None:
    # The quoted code is passed as one argv entry, not split.
    if "'" in command:
        status, payload, _ = seeded(
            "site",
            "add",
            "bad code!",
            "--name",
            "X",
            "--kind",
            "hybrid",
            "--grid-limit-kw",
            "1",
        )
        assert (status, payload["error"]) == (2, code)  # type: ignore[index]
    else:
        assert err_status(seeded, command) == (2, code)
    assert ok(seeded, "status")["counts"]["sites"] == 1


def test_illegal_status_transition_conflicts(seeded: Runner) -> None:
    ok(
        seeded,
        "site add SITE-02 --name Second --kind solar --grid-limit-kw 100",
    )
    # A planned site cannot jump straight to operating.
    assert err_status(seeded, "site status SITE-02 operating") == (
        1,
        "bad_transition",
    )
    site = ok(seeded, "site show SITE-02")["site"]
    assert site["status"] == "planned"


@pytest.mark.parametrize(
    "argv",
    [
        ("bogus-command",),
        ("site", "bogusverb"),
        ("site", "list", "--status", "bogus"),
        ("asset", "list", "--kind", "bogus"),
        ("site", "status", "SITE-01", "bogus"),
        ("meter", "add", "M-02", "--site", "SITE-01", "--kind", "bogus"),
        ("bulk-import", "bogus", "x.csv"),
        ("site", "add", "SITE-02"),
        ("site", "show"),
    ],
)
def test_usage_errors_exit_two(seeded: Runner, argv: tuple[str, ...]) -> None:
    with pytest.raises(SystemExit) as raised:
        seeded(*argv)
    assert raised.value.code == 2


def test_missing_actor_refuses_mutation_but_not_reads(seeded: Runner) -> None:
    status, payload, _ = seeded("site", "show", "SITE-01", actor="")
    assert status == 0, payload
    status, payload, _ = seeded(
        "site",
        "add",
        "SITE-02",
        "--name",
        "Second",
        "--kind",
        "solar",
        "--grid-limit-kw",
        "100",
        actor="",
    )
    assert status == 2, payload
    assert payload["error"] == "actor_required"  # type: ignore[index]
    assert ok(seeded, "status")["counts"]["sites"] == 1


def test_list_filters_return_only_matches(seeded: Runner) -> None:
    operating = ok(seeded, "asset list --status operating")
    assert {row["code"] for row in operating["assets"]} == {"PV-01", "BAT-01"}
    solar = ok(seeded, "asset list --kind solar_array")
    assert [row["code"] for row in solar["assets"]] == ["PV-01"]
    by_site = ok(seeded, "asset list --site SITE-01")
    assert len(by_site["assets"]) == 2
    sites = ok(seeded, "site list --status operating")
    assert [row["code"] for row in sites["sites"]] == ["SITE-01"]
    assert ok(seeded, "site list --status decommissioned")["sites"] == []
