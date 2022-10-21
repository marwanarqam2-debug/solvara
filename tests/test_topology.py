"""Asset topology links: hierarchy rules, tree rollups, paths, orphans."""

from __future__ import annotations

from tests.conftest import Runner, add_second_site, command

LINK_DEFAULTS: dict[str, str | None] = {
    "--parent": "INV-01",
    "--child": "PV-01",
    "--kind": "string_of",
    "--valid-from": "2026-01-01",
}


def add_asset(
    run: Runner, code: str, kind: str, kw: str, *, site: str = "SITE-01", operating: bool = False
) -> None:
    argv = ["asset", "add", code, "--site", site, "--kind", kind, "--name", code, "--rated-kw", kw]
    if kind == "battery":
        argv += ["--capacity-kwh", "800"]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    if operating:
        assert run("asset", "status", code, "installed")[0] == 0
        assert run("asset", "status", code, "operating")[0] == 0


def link(run: Runner, code: str = "LNK-01", **over: str | None) -> tuple[int, object, str]:
    return command(run, ("topology", "link"), LINK_DEFAULTS, code, **over)


def linked(run: Runner, code: str = "LNK-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    status, payload, _ = link(run, code, **over)
    assert status == 0, payload
    return payload["link"]  # type: ignore[index,return-value]


def error_of(result: tuple[int, object, str]) -> tuple[int, str]:
    status, payload, _ = result
    return status, payload["error"]  # type: ignore[index,return-value]


def fleet(run: Runner) -> None:
    """Seeded PV-01/BAT-01 plus inverters and a second array."""
    add_asset(run, "INV-01", "inverter", "1000")
    add_asset(run, "INV-02", "inverter", "400")
    add_asset(run, "PV-02", "solar_array", "300", operating=True)


def test_link_create_show_and_list_filters(seeded: Runner) -> None:
    fleet(seeded)
    created = linked(seeded, **{"--note": "string A"})
    assert created["parent"] == "INV-01" and created["parent_kind"] == "inverter"
    assert created["child"] == "PV-01" and created["child_kind"] == "solar_array"
    assert created["site"] == "SITE-01" and created["status"] == "active"
    assert created["valid_from"] == "2026-01-01" and created["valid_to"] is None
    assert created["created_by"] == "ops.lead" and created["note"] == "string A"
    linked(seeded, "LNK-02", **{"--child": "PV-02"})
    status, payload, text = seeded("topology", "show", "LNK-01", as_json=False)
    assert status == 0 and "INV-01" in text and "string_of" in text
    shown = seeded("topology", "show", "LNK-02")[1]["link"]  # type: ignore[index]
    assert shown["child"] == "PV-02"
    for argv, expected in (
        (("topology", "list"), 2),
        (("topology", "list", "--site", "SITE-01"), 2),
        (("topology", "list", "--parent", "INV-01"), 2),
        (("topology", "list", "--child", "PV-01"), 1),
        (("topology", "list", "--kind", "aux_of"), 0),
        (("topology", "list", "--status", "ended"), 0),
        (("topology", "list", "--parent", "INV-02"), 0),
    ):
        status, payload, _ = seeded(*argv)
        assert status == 0 and payload["count"] == expected, argv  # type: ignore[index]
    status, payload, text = seeded("topology", "list", "--kind", "aux_of", as_json=False)
    assert status == 0 and "(none)" in text
    actions = [e["action"] for e in seeded("audit", "--entity", "asset_link")[1]["audit"]]  # type: ignore[index]
    assert actions == ["topology.link", "topology.link"]


def test_link_compatibility_matrix(seeded: Runner) -> None:
    fleet(seeded)
    add_asset(seeded, "WT-01", "wind_turbine", "600")
    # Every electrical kind accepts its documented pairing.
    linked(seeded, "LNK-S", **{"--parent": "PV-02", "--child": "PV-01"})
    linked(seeded, "LNK-I", **{"--parent": "BAT-01", "--child": "INV-01", "--kind": "inverter_of"})
    linked(seeded, "LNK-C", **{"--parent": "INV-02", "--child": "PV-02", "--kind": "combiner_of"})
    linked(seeded, "LNK-T", **{"--child": "WT-01", "--kind": "transformer_of"})
    linked(seeded, "LNK-A", **{"--parent": "PV-01", "--child": "BAT-01", "--kind": "aux_of"})
    # And refuses pairings outside the matrix, naming the rule.
    refused = (
        {"--child": "BAT-01"},  # battery is not a string
        {"--parent": "PV-01", "--child": "INV-02", "--kind": "inverter_of"},
        {"--child": "PV-02", "--kind": "inverter_of"},  # array is not an inverter
        {"--child": "BAT-01", "--kind": "combiner_of"},
        {"--child": "PV-02", "--kind": "transformer_of"},
        {"--parent": "BAT-01", "--child": "WT-01", "--kind": "transformer_of"},
        {"--parent": "WT-01", "--child": "PV-02"},  # strings do not feed turbines
    )
    for index, over in enumerate(refused):
        result = link(seeded, f"LNK-X{index}", **over)
        assert error_of(result) == (1, "incompatible_link"), over


def test_link_input_errors(seeded: Runner) -> None:
    fleet(seeded)
    assert error_of(link(seeded, **{"--parent": "PV-01"})) == (2, "self_link")
    assert error_of(link(seeded, **{"--parent": "NOPE-01"})) == (1, "asset_not_found")
    assert error_of(link(seeded, **{"--child": "NOPE-01"})) == (1, "asset_not_found")
    assert error_of(link(seeded, "bad code")) == (2, "bad_code")
    assert error_of(link(seeded, **{"--valid-from": "Jan 2026"})) == (2, "bad_date")
    linked(seeded)
    assert error_of(link(seeded, **{"--child": "PV-02"})) == (1, "duplicate_code")
    assert error_of(seeded("topology", "show", "LNK-99")) == (1, "asset_link_not_found")
    assert error_of(seeded("topology", "list", "--site", "bad site")) == (2, "bad_code")


def test_link_cross_site_and_decommissioned_refused(seeded: Runner) -> None:
    fleet(seeded)
    add_second_site(seeded)
    add_asset(seeded, "PV-09", "solar_array", "100", site="SITE-02")
    assert error_of(link(seeded, **{"--child": "PV-09"})) == (2, "asset_site_mismatch")
    add_asset(seeded, "PV-OLD", "solar_array", "50")
    assert seeded("asset", "status", "PV-OLD", "decommissioned")[0] == 0
    assert error_of(link(seeded, **{"--child": "PV-OLD"})) == (1, "asset_decommissioned")
    add_asset(seeded, "INV-OLD", "inverter", "50")
    assert seeded("asset", "status", "INV-OLD", "decommissioned")[0] == 0
    result = link(seeded, **{"--parent": "INV-OLD", "--child": "PV-02"})
    assert error_of(result) == (1, "asset_decommissioned")


def test_one_active_parent_per_kind(seeded: Runner) -> None:
    fleet(seeded)
    linked(seeded)
    # A second string parent for the same child conflicts...
    result = link(seeded, "LNK-02", **{"--parent": "INV-02"})
    assert error_of(result) == (1, "link_exists")
    # ...but a parent of another kind is a different feed, allowed.
    aux = linked(seeded, "LNK-03", **{"--parent": "BAT-01", "--kind": "aux_of"})
    assert aux["kind"] == "aux_of"
    combiner = linked(seeded, "LNK-04", **{"--parent": "INV-02", "--kind": "combiner_of"})
    assert combiner["parent"] == "INV-02"
    # The same parent may still take other children of the same kind.
    linked(seeded, "LNK-05", **{"--child": "PV-02"})


def test_cycles_refused_direct_and_indirect(seeded: Runner) -> None:
    fleet(seeded)
    add_asset(seeded, "PV-03", "solar_array", "200")
    linked(seeded, "LNK-01", **{"--parent": "PV-01", "--child": "PV-02"})
    linked(seeded, "LNK-02", **{"--parent": "PV-02", "--child": "PV-03"})
    # Closing PV-01 -> PV-02 -> PV-03 -> PV-01 is a cycle.
    result = link(seeded, "LNK-03", **{"--parent": "PV-03", "--child": "PV-01"})
    assert error_of(result) == (1, "link_cycle")
    # A two-step cycle through a different kind is still a cycle.
    linked(seeded, "LNK-04", **{"--parent": "INV-01", "--child": "BAT-01", "--kind": "aux_of"})
    result = link(
        seeded, "LNK-05", **{"--parent": "BAT-01", "--child": "INV-01", "--kind": "aux_of"}
    )
    assert error_of(result) == (1, "link_cycle")
    # Ending the middle link breaks the chain and frees the closure.
    assert seeded("topology", "unlink", "LNK-02", "--valid-to", "2026-06-01")[0] == 0
    closed = linked(
        seeded, "LNK-06", **{"--parent": "PV-03", "--child": "PV-01", "--valid-from": "2026-06-01"}
    )
    assert closed["status"] == "active"


def test_unlink_frees_child_and_windows_do_not_overlap(seeded: Runner) -> None:
    fleet(seeded)
    linked(seeded)
    assert error_of(seeded("topology", "unlink", "LNK-99", "--valid-to", "2026-03-01")) == (
        1,
        "asset_link_not_found",
    )
    # Ending on or before the start date is unusable input.
    for bad_day in ("2026-01-01", "2025-12-31"):
        result = seeded("topology", "unlink", "LNK-01", "--valid-to", bad_day)
        assert error_of(result) == (2, "bad_period"), bad_day
    status, payload, _ = seeded("topology", "unlink", "LNK-01", "--valid-to", "2026-03-01")
    ended = payload["link"]  # type: ignore[index]
    assert status == 0 and ended["status"] == "ended" and ended["valid_to"] == "2026-03-01"
    result = seeded("topology", "unlink", "LNK-01", "--valid-to", "2026-04-01")
    assert error_of(result) == (1, "already_in_status")
    # Re-linking inside the ended window would double-book history.
    result = link(seeded, "LNK-02", **{"--parent": "INV-02", "--valid-from": "2026-02-15"})
    assert error_of(result) == (1, "link_overlap")
    # From the end date onward the child is free for a new parent.
    relinked = linked(seeded, "LNK-03", **{"--parent": "INV-02", "--valid-from": "2026-03-01"})
    assert relinked["parent"] == "INV-02"
    ended_rows = seeded("topology", "list", "--status", "ended")[1]["links"]  # type: ignore[index]
    assert [row["code"] for row in ended_rows] == ["LNK-01"]
    actions = [e["action"] for e in seeded("audit", "--entity", "asset_link")[1]["audit"]]  # type: ignore[index]
    assert "topology.unlink" in actions


def build_tree(run: Runner) -> None:
    """INV-01 root; strings, a sub-inverter branch, one shared child."""
    fleet(run)
    add_asset(run, "PV-03", "solar_array", "200", operating=True)
    linked(run, "LNK-01")  # PV-01 500k string_of INV-01 1000k
    linked(run, "LNK-02", **{"--child": "PV-02"})  # PV-02 300k string_of INV-01
    linked(run, "LNK-03", **{"--child": "INV-02", "--kind": "inverter_of"})  # 400k
    linked(run, "LNK-04", **{"--parent": "INV-02", "--child": "PV-03"})  # 200k
    linked(run, "LNK-05", **{"--child": "BAT-01", "--kind": "aux_of"})  # 250k
    # PV-02 also hangs off the battery: a shared child in the DAG.
    linked(run, "LNK-06", **{"--parent": "BAT-01", "--child": "PV-02", "--kind": "aux_of"})


def test_tree_rollups_count_shared_children_once(seeded: Runner) -> None:
    build_tree(seeded)
    status, payload, text = seeded("topology", "tree", "--site", "SITE-01", as_json=False)
    assert status == 0 and "subtree 2650000 W" in text and "ORPHAN" not in text
    status, payload, _ = seeded("topology", "tree", "--site", "SITE-01")
    tree = payload["tree"]  # type: ignore[index]
    assert status == 0
    assert tree["asset_count"] == 6 and tree["link_count"] == 6
    assert tree["root_count"] == 1 and tree["max_depth"] == 2
    assert tree["total_rated_w"] == 2_650_000
    assert tree["operating_rated_w"] == 1_250_000  # PV-01+PV-02+PV-03+BAT-01
    assert tree["orphan_count"] == 0 and tree["orphans"] == []
    root = tree["roots"][0]
    assert root["asset"] == "INV-01" and root["depth"] == 0 and root["via_kind"] is None
    # 1000+500+300+400+200+250 kW, PV-02 counted once despite two parents.
    assert root["subtree_rated_w"] == 2_650_000 and root["subtree_assets"] == 6
    assert root["subtree_operating_w"] == 1_250_000
    children = {node["asset"]: node for node in root["children"]}
    assert sorted(children) == ["BAT-01", "INV-02", "PV-01", "PV-02"]
    assert children["PV-01"]["subtree_rated_w"] == 500_000
    assert children["INV-02"]["subtree_rated_w"] == 600_000  # 400+200
    assert children["INV-02"]["children"][0]["asset"] == "PV-03"
    assert children["INV-02"]["children"][0]["depth"] == 2
    # The battery subtree includes its aux child PV-02.
    assert children["BAT-01"]["subtree_rated_w"] == 550_000
    assert children["BAT-01"]["children"][0]["via_kind"] == "aux_of"


def test_orphans_are_isolated_operating_assets(seeded: Runner) -> None:
    # Seeded PV-01 and BAT-01 run but are wired into nothing.
    status, payload, text = seeded("topology", "orphans", "--site", "SITE-01", as_json=False)
    assert status == 1 and "2 orphan" in text
    status, payload, _ = seeded("topology", "orphans", "--site", "SITE-01")
    report = payload["report"]  # type: ignore[index]
    assert status == 1 and report["orphan_count"] == 2
    assert [row["asset"] for row in report["orphans"]] == ["BAT-01", "PV-01"]
    assert report["orphans"][1]["rated_w"] == 500_000
    # The tree agrees and also exits 1.
    status, payload, _ = seeded("topology", "tree", "--site", "SITE-01")
    tree = payload["tree"]  # type: ignore[index]
    assert status == 1 and tree["orphans"] == ["BAT-01", "PV-01"] and tree["root_count"] == 2
    # A planned asset standing alone is not an orphan.
    add_asset(seeded, "INV-01", "inverter", "1000")
    status, payload, _ = seeded("topology", "orphans", "--site", "SITE-01")
    assert payload["report"]["orphan_count"] == 2  # type: ignore[index]
    # Wiring both operating assets clears the report.
    linked(seeded)
    linked(seeded, "LNK-02", **{"--child": "BAT-01", "--kind": "aux_of"})
    status, payload, _ = seeded("topology", "orphans", "--site", "SITE-01")
    assert status == 0 and payload["report"]["orphan_count"] == 0  # type: ignore[index]
    assert error_of(seeded("topology", "orphans", "--site", "NOPE-01")) == (1, "site_not_found")
    assert error_of(seeded("topology", "tree", "--site", "NOPE-01")) == (1, "site_not_found")


def test_path_to_root_and_primary_parent(seeded: Runner) -> None:
    build_tree(seeded)
    status, payload, text = seeded("topology", "path", "PV-03", as_json=False)
    assert status == 0 and "PV-03 (string_of) -> INV-02 (inverter_of) -> INV-01" in text
    status, payload, _ = seeded("topology", "path", "PV-03")
    path = payload["path"]  # type: ignore[index]
    assert status == 0 and path["root"] == "INV-01" and path["depth"] == 2
    assert path["is_root"] is False and path["orphan"] is False
    assert [step["asset"] for step in path["path"]] == ["PV-03", "INV-02", "INV-01"]
    assert path["parents"] == [{"parent": "INV-02", "kind": "string_of", "link": "LNK-04"}]
    # PV-02 has two parents; the electrical string feed is primary,
    # so the path is direct even though the aux route is longer.
    status, payload, _ = seeded("topology", "path", "PV-02")
    shared = payload["path"]  # type: ignore[index]
    assert [step["asset"] for step in shared["path"]] == ["PV-02", "INV-01"]
    assert shared["depth"] == 2  # longest chain runs through BAT-01
    assert {p["kind"] for p in shared["parents"]} == {"string_of", "aux_of"}
    status, payload, _ = seeded("topology", "path", "INV-01")
    root = payload["path"]  # type: ignore[index]
    assert status == 0 and root["is_root"] is True and root["depth"] == 0
    assert root["children_count"] == 4
    assert error_of(seeded("topology", "path", "NOPE-01")) == (1, "asset_not_found")


def test_path_of_orphan_exits_one(seeded: Runner) -> None:
    status, payload, text = seeded("topology", "path", "PV-01", as_json=False)
    assert status == 1 and "ORPHAN" in text
    status, payload, _ = seeded("topology", "path", "PV-01")
    path = payload["path"]  # type: ignore[index]
    assert status == 1 and path["orphan"] is True and path["is_root"] is True
    assert path["path_length"] == 1 and path["parents"] == []


def test_empty_site_tree(seeded: Runner) -> None:
    add_second_site(seeded)
    status, payload, _ = seeded("topology", "tree", "--site", "SITE-02")
    tree = payload["tree"]  # type: ignore[index]
    assert status == 0 and tree["asset_count"] == 0 and tree["roots"] == []
    assert tree["max_depth"] == 0 and tree["total_rated_w"] == 0
    status, payload, _ = seeded("topology", "orphans", "--site", "SITE-02")
    assert status == 0 and payload["report"]["orphan_count"] == 0  # type: ignore[index]


def test_list_as_of_shows_historical_wiring(seeded: Runner) -> None:
    fleet(seeded)
    linked(seeded)  # PV-01 under INV-01 from 2026-01-01
    assert seeded("topology", "unlink", "LNK-01", "--valid-to", "2026-03-01")[0] == 0
    linked(seeded, "LNK-02", **{"--parent": "INV-02", "--valid-from": "2026-03-01"})
    for day, expected in (
        ("2025-12-31", []),
        ("2026-01-01", ["LNK-01"]),
        ("2026-02-28", ["LNK-01"]),
        ("2026-03-01", ["LNK-02"]),
        ("2027-01-01", ["LNK-02"]),
    ):
        rows = seeded("topology", "list", "--as-of", day)[1]["links"]  # type: ignore[index]
        assert [row["code"] for row in rows] == expected, day
    assert error_of(seeded("topology", "list", "--as-of", "soon")) == (2, "bad_date")


def test_orphans_fleet_wide_across_sites(seeded: Runner) -> None:
    add_second_site(seeded)
    add_asset(seeded, "PV-09", "solar_array", "100", site="SITE-02", operating=True)
    status, payload, text = seeded("topology", "orphans", as_json=False)
    assert status == 1 and "fleet: 3 orphan" in text
    status, payload, _ = seeded("topology", "orphans")
    report = payload["report"]  # type: ignore[index]
    assert status == 1 and report["site"] is None and report["sites_checked"] == 2
    assert report["orphan_count"] == 3
    assert report["orphan_rated_w"] == 500_000 + 250_000 + 100_000
    assert {(row["site"], row["asset"]) for row in report["orphans"]} == {
        ("SITE-01", "PV-01"),
        ("SITE-01", "BAT-01"),
        ("SITE-02", "PV-09"),
    }
    # Scoping to the second site sees only its own orphan.
    status, payload, _ = seeded("topology", "orphans", "--site", "SITE-02")
    assert status == 1 and payload["report"]["orphan_count"] == 1  # type: ignore[index]


def test_show_link_subtree_summary(seeded: Runner) -> None:
    build_tree(seeded)
    shown = seeded("topology", "show", "LNK-03")[1]["link"]  # type: ignore[index]
    # INV-02 (400k) carries PV-03 (200k); INV-01 has four children.
    assert shown["child"] == "INV-02"
    assert shown["child_subtree_assets"] == 2
    assert shown["child_subtree_rated_w"] == 600_000
    assert shown["parent_children_count"] == 4
    assert shown["child_parents_count"] == 1
    shared = seeded("topology", "show", "LNK-06")[1]["link"]  # type: ignore[index]
    assert shared["child"] == "PV-02" and shared["child_parents_count"] == 2
    status, _, text = seeded("topology", "show", "LNK-03", as_json=False)
    assert status == 0 and "600000" in text
