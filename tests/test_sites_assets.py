from tests.conftest import Runner


def test_site_and_asset_happy_path(seeded: Runner) -> None:
    status, payload, _ = seeded("site", "show", "SITE-01")
    assert status == 0
    assert payload["site"]["status"] == "operating"  # type: ignore[index]
    assert payload["site"]["grid_limit_kw"] == "1000.000"  # type: ignore[index]
    status, payload, _ = seeded("site", "capacity", "SITE-01")
    assert status == 0
    capacity = payload["capacity"]  # type: ignore[index]
    assert capacity["operating_rated_w"] == 750_000
    assert capacity["over_grid_limit"] is False


def test_capacity_over_grid_limit_is_negative_answer(run: Runner) -> None:
    run("site", "add", "SITE-01", "--name", "Small", "--kind", "solar", "--grid-limit-kw", "100")
    run(
        "asset",
        "add",
        "PV-01",
        "--site",
        "SITE-01",
        "--kind",
        "solar_array",
        "--name",
        "Array",
        "--rated-kw",
        "500",
    )
    run("asset", "status", "PV-01", "installed")
    run("asset", "status", "PV-01", "operating")
    status, payload, _ = run("site", "capacity", "SITE-01")
    assert status == 1
    assert payload["capacity"]["over_grid_limit"] is True  # type: ignore[index]


def test_duplicate_and_mismatch_refused(run: Runner) -> None:
    assert (
        run(
            "site", "add", "SITE-01", "--name", "Windy", "--kind", "wind", "--grid-limit-kw", "100"
        )[0]
        == 0
    )
    status, payload, _ = run(
        "site", "add", "SITE-01", "--name", "Again", "--kind", "wind", "--grid-limit-kw", "100"
    )
    assert status == 1
    assert payload["error"] == "duplicate_code"  # type: ignore[index]
    status, payload, _ = run(
        "asset",
        "add",
        "PV-01",
        "--site",
        "SITE-01",
        "--kind",
        "solar_array",
        "--name",
        "Wrong",
        "--rated-kw",
        "10",
    )
    assert status == 1
    assert payload["error"] == "asset_site_mismatch"  # type: ignore[index]


def test_battery_capacity_rules(run: Runner) -> None:
    run("site", "add", "SITE-01", "--name", "Store", "--kind", "storage", "--grid-limit-kw", "100")
    status, payload, _ = run(
        "asset",
        "add",
        "BAT-01",
        "--site",
        "SITE-01",
        "--kind",
        "battery",
        "--name",
        "B",
        "--rated-kw",
        "10",
    )
    assert status == 2
    assert payload["error"] == "capacity_required"  # type: ignore[index]
    status, payload, _ = run(
        "asset",
        "add",
        "INV-01",
        "--site",
        "SITE-01",
        "--kind",
        "inverter",
        "--name",
        "I",
        "--rated-kw",
        "10",
        "--capacity-kwh",
        "5",
    )
    assert status == 2
    assert payload["error"] == "capacity_not_applicable"  # type: ignore[index]


def test_lifecycle_transitions_enforced(run: Runner) -> None:
    run("site", "add", "SITE-01", "--name", "North", "--kind", "hybrid", "--grid-limit-kw", "100")
    status, payload, _ = run("site", "status", "SITE-01", "operating")
    assert status == 1
    assert payload["error"] == "bad_transition"  # type: ignore[index]
    run("site", "status", "SITE-01", "commissioning")
    status, payload, _ = run("site", "status", "SITE-01", "operating")
    assert status == 1
    assert payload["error"] == "no_operating_assets"  # type: ignore[index]
    status, payload, _ = run("site", "show", "NOPE-01")
    assert status == 1
    assert payload["error"] == "site_not_found"  # type: ignore[index]


def test_actor_required_for_mutations(run: Runner) -> None:
    status, payload, _ = run(
        "site",
        "add",
        "SITE-01",
        "--name",
        "North",
        "--kind",
        "solar",
        "--grid-limit-kw",
        "100",
        actor="",
    )
    assert status == 2
    assert payload["error"] == "actor_required"  # type: ignore[index]


def test_audit_trail_records_mutations(seeded: Runner) -> None:
    status, payload, _ = seeded("audit", "--entity", "site", "--code", "SITE-01")
    assert status == 0
    actions = [entry["action"] for entry in payload["audit"]]  # type: ignore[index]
    assert actions == ["site.add", "site.status", "site.status"]
    assert all(entry["actor"] == "ops.lead" for entry in payload["audit"])  # type: ignore[index]


def test_text_output_and_status(seeded: Runner) -> None:
    status, _, text = seeded("site", "list", as_json=False)
    assert status == 0
    assert "SITE-01" in text and "operating" in text
    status, payload, _ = seeded("status")
    assert payload["counts"]["sites"] == 1  # type: ignore[index]
    assert payload["counts"]["assets"] == 2  # type: ignore[index]
