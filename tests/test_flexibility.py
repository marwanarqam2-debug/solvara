"""Flexible portfolios, enrolled loads, aggregator contracts, samples."""

from __future__ import annotations

from solvara.schema import SCHEMA_VERSION
from solvara.tables import TABLE_ORDER
from tests.conftest import Runner, assert_cli_surface, entity_factory, err, err_status, ok

add_portfolio = entity_factory(
    ("flexportfolio", "add"),
    {
        "--site": "SITE-01",
        "--name": "CityFlex",
        "--aggregator": "AggCo",
        "--baseline-method": "x_of_y",
        "--baseline-days": "5",
        "--baseline-x-days": "3",
    },
    "flex_portfolio",
    "FP-01",
)
add_load = entity_factory(
    ("flexload", "add"),
    {
        "--portfolio": "FP-01",
        "--load-name": "HVAC1",
        "--load-kind": "hvac",
        "--direction": "reduce",
        "--enrolled-kw": "100",
        "--baseline-kw": "150",
        "--enrolled-on": "2026-01-01",
    },
    "flex_load",
    "FL-01",
)
add_contract = entity_factory(
    ("flexcontract", "add"),
    {
        "--portfolio": "FP-01",
        "--counterparty": "GridOp",
        "--market": "balancing",
        "--starts-on": "2026-02-01",
        "--ends-on": "2026-12-31",
        "--committed-kw": "150",
        "--availability-usd-per-kw-hour": "0.02",
        "--utilisation-usd-per-kwh": "0.50",
    },
    "flex_contract",
    "FC-01",
)

_TABLES = {
    "flex_portfolios",
    "flex_loads",
    "flex_contracts",
    "flex_events",
    "flex_dispatches",
    "flex_baseline_samples",
    "flex_baselines",
    "flex_measurements",
    "flex_settlements",
}

MUTATING = {
    "flexportfolio add",
    "flexportfolio status",
    "flexload add",
    "flexload status",
    "flexcontract add",
    "flexcontract status",
    "flexevent add",
    "flexevent status",
    "flexevent baseline",
    "flexdispatch status",
    "flexsample add",
    "flexmeasure add",
    "flexsettle add",
    "flexsettle status",
}
READS = {
    "flexportfolio list",
    "flexportfolio show",
    "flexportfolio report",
    "flexload list",
    "flexload show",
    "flexcontract list",
    "flexcontract show",
    "flexevent list",
    "flexevent show",
    "flexdispatch list",
    "flexdispatch show",
    "flexsample list",
    "flexsample show",
    "flexbaseline list",
    "flexbaseline show",
    "flexmeasure list",
    "flexmeasure show",
    "flexsettle list",
    "flexsettle show",
    "flexreport summary",
}


def show(run: Runner, text: str, key: str) -> dict:  # type: ignore[type-arg]
    return ok(run, text)[key]


def active_portfolio(run: Runner) -> dict:  # type: ignore[type-arg]
    add_portfolio(run)
    add_load(run)
    add_load(
        run,
        "FL-02",
        **{
            "--load-name": "ColdStore",
            "--load-kind": "refrigeration",
            "--enrolled-kw": "80",
            "--baseline-kw": "120",
            "--ramp-minutes": "30",
        },
    )
    ok(run, "flexload status FL-01 active")
    ok(run, "flexload status FL-02 active")
    return show(run, "flexportfolio status FP-01 active", "flex_portfolio")


def active_contract(run: Runner) -> dict:  # type: ignore[type-arg]
    active_portfolio(run)
    add_contract(run)
    status, payload, _ = run(
        "flexcontract",
        "status",
        "FC-01",
        "active",
        "--on",
        "2026-01-15",
        actor="second.lead",
    )
    assert status == 0, payload
    return payload["flex_contract"]  # type: ignore[index,return-value]


def test_schema_and_surface(seeded: Runner, tmp_path) -> None:  # type: ignore[no-untyped-def]
    assert SCHEMA_VERSION >= 36
    assert set(TABLE_ORDER) >= _TABLES
    assert_cli_surface(MUTATING, READS)
    active_portfolio(seeded)
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == SCHEMA_VERSION  # type: ignore[index]
    target = tmp_path / "export.json"
    assert seeded("export", str(target))[0] == 0
    import json

    document = json.loads(target.read_text())
    assert document["schema_version"] == SCHEMA_VERSION
    assert set(document["tables"]) >= _TABLES
    assert document["tables"]["flex_portfolios"][0]["code"] == "FP-01"


def test_portfolio_creation_and_rollups(seeded: Runner) -> None:
    portfolio = active_portfolio(seeded)
    assert portfolio["status"] == "active"
    assert portfolio["active_capacity_w"] == 180_000
    assert portfolio["active_capacity_kw"] == "180.000"
    assert portfolio["capacity_by_direction_w"] == {
        "reduce": 180_000,
        "increase": 0,
        "shift": 0,
    }
    assert portfolio["active_load_count"] == 2
    assert portfolio["baseline_method"] == "x_of_y"
    listed = ok(seeded, "flexportfolio list --site SITE-01 --status active")
    assert listed["count"] == 1
    assert err(seeded, "flexportfolio show FP-99") == "flex_portfolio_not_found"
    assert err_status(seeded, "flexportfolio show FP-99")[0] == 1


def test_portfolio_validation(seeded: Runner) -> None:
    # x_of_y without X, X above Y, X on a rolling baseline.
    assert (
        err(
            seeded,
            "flexportfolio add FP-01 --site SITE-01 --name CityFlex"
            " --aggregator AggCo --baseline-method x_of_y --baseline-days 5",
        )
        == "baseline_x_required"
    )
    assert (
        err(
            seeded,
            "flexportfolio add FP-01 --site SITE-01 --name CityFlex"
            " --aggregator AggCo --baseline-method x_of_y"
            " --baseline-days 5 --baseline-x-days 6",
        )
        == "baseline_x_out_of_range"
    )
    assert (
        err(
            seeded,
            "flexportfolio add FP-01 --site SITE-01 --name CityFlex"
            " --aggregator AggCo --baseline-method rolling_average"
            " --baseline-days 5 --baseline-x-days 3",
        )
        == "baseline_x_not_applicable"
    )
    status, code = err_status(
        seeded,
        "flexportfolio add FP-01 --site SITE-99 --name CityFlex --aggregator AggCo"
        " --baseline-method rolling_average",
    )
    assert status == 1 and code == "site_not_found"
    # Nothing was created by the failed attempts.
    assert ok(seeded, "flexportfolio list")["count"] == 0
    add_portfolio(seeded)
    assert (
        err(
            seeded,
            "flexportfolio add FP-01 --site SITE-01 --name Again"
            " --aggregator AggCo --baseline-method rolling_average",
        )
        == "duplicate_code"
    )


def test_portfolio_activation_needs_capacity(seeded: Runner) -> None:
    add_portfolio(seeded)
    assert err(seeded, "flexportfolio status FP-01 active") == "no_active_capacity"
    add_load(seeded)
    # Enrolled but not active load is not sellable capacity.
    assert err(seeded, "flexportfolio status FP-01 active") == "no_active_capacity"
    ok(seeded, "flexload status FL-01 active")
    ok(seeded, "flexportfolio status FP-01 active")
    assert err(seeded, "flexportfolio status FP-01 active") == "already_in_status"
    assert err(seeded, "flexportfolio status FP-01 draft") == "bad_transition"
    ok(seeded, "flexportfolio status FP-01 suspended")
    # Loads cannot activate under a suspended portfolio.
    add_load(seeded, "FL-02", **{"--load-name": "Other"})
    assert err(seeded, "flexload status FL-02 active") == "portfolio_not_open"
    ok(seeded, "flexportfolio status FP-01 active")
    ok(seeded, "flexload status FL-02 active")


def test_load_validation(seeded: Runner) -> None:
    add_portfolio(seeded)
    # A reduce load cannot enrol more than its baseline demand.
    status, payload, _ = seeded(
        "flexload",
        "add",
        "FL-01",
        "--portfolio",
        "FP-01",
        "--load-name",
        "HVAC1",
        "--load-kind",
        "hvac",
        "--direction",
        "reduce",
        "--enrolled-kw",
        "200",
        "--baseline-kw",
        "150",
        "--enrolled-on",
        "2026-01-01",
    )
    assert status == 2 and payload["error"] == "enrolled_above_baseline"  # type: ignore[index]
    # An increase load may enrol above baseline (absorbing surplus).
    load = add_load(
        seeded,
        **{"--direction": "increase", "--enrolled-kw": "200", "--customer-ref": "CUST-1"},
    )
    assert load["enrolled_w"] == 200_000
    assert load["flexible_share_of_baseline_bp"] == 13333
    # Same customer twice in one portfolio is refused.
    status, payload, _ = seeded(
        "flexload",
        "add",
        "FL-02",
        "--portfolio",
        "FP-01",
        "--load-name",
        "HVAC2",
        "--load-kind",
        "hvac",
        "--direction",
        "reduce",
        "--enrolled-kw",
        "10",
        "--baseline-kw",
        "20",
        "--enrolled-on",
        "2026-01-01",
        "--customer-ref",
        "CUST-1",
    )
    assert status == 1 and payload["error"] == "customer_already_enrolled"  # type: ignore[index]
    # Overnight / inverted availability windows are refused, not wrapped.
    status, payload, _ = seeded(
        "flexload",
        "add",
        "FL-03",
        "--portfolio",
        "FP-01",
        "--load-name",
        "Night",
        "--load-kind",
        "lighting",
        "--direction",
        "reduce",
        "--enrolled-kw",
        "10",
        "--baseline-kw",
        "20",
        "--enrolled-on",
        "2026-01-01",
        "--window-start-minute",
        "1200",
        "--window-end-minute",
        "360",
    )
    assert status == 2 and payload["error"] == "bad_availability_window"  # type: ignore[index]
    # Fractional watts are refused exactly, never rounded.
    status, payload, _ = seeded(
        "flexload",
        "add",
        "FL-04",
        "--portfolio",
        "FP-01",
        "--load-name",
        "Tiny",
        "--load-kind",
        "other",
        "--direction",
        "reduce",
        "--enrolled-kw",
        "0.0001",
        "--baseline-kw",
        "1",
        "--enrolled-on",
        "2026-01-01",
    )
    assert status == 2 and payload["error"] == "fractional_unit"  # type: ignore[index]
    assert ok(seeded, "flexload list --portfolio FP-01")["count"] == 1


def test_load_lifecycle(seeded: Runner) -> None:
    add_portfolio(seeded)
    add_load(seeded)
    assert err(seeded, "flexload status FL-01 suspended") == "bad_transition"
    ok(seeded, "flexload status FL-01 active")
    ok(seeded, "flexload status FL-01 suspended")
    ok(seeded, "flexload status FL-01 active")
    ok(seeded, "flexload status FL-01 withdrawn")
    assert err(seeded, "flexload status FL-01 active") == "bad_transition"
    listed = ok(seeded, "flexload list --status withdrawn")
    assert listed["count"] == 1


def test_contract_approval_segregation(seeded: Runner) -> None:
    active_portfolio(seeded)
    contract = add_contract(seeded)
    assert contract["status"] == "draft"
    assert contract["committed_share_of_capacity_bp"] == 8333
    # The drafter cannot approve their own contract.
    status, code = err_status(seeded, "flexcontract status FC-01 active --on 2026-01-15")
    assert status == 1 and code == "segregation_of_duties"
    status, payload, _ = seeded(
        "flexcontract",
        "status",
        "FC-01",
        "active",
        "--on",
        "2026-01-15",
        actor="second.lead",
    )
    assert status == 0
    approved = payload["flex_contract"]  # type: ignore[index]
    assert approved["approved_by"] == "second.lead"
    assert approved["approved_on"] == "2026-01-15"


def test_contract_capacity_and_overlap(seeded: Runner) -> None:
    active_portfolio(seeded)
    add_contract(seeded, "FC-BIG", **{"--committed-kw": "500"})
    status, payload, _ = seeded("flexcontract", "status", "FC-BIG", "active", actor="second.lead")
    assert status == 1 and payload["error"] == "committed_above_capacity"  # type: ignore[index]
    add_contract(seeded)
    ok(seeded, "flexcontract status FC-01 active", actor="second.lead")
    # Same portfolio, same market, overlapping dates: refused.
    add_contract(seeded, "FC-02", **{"--starts-on": "2026-06-01", "--ends-on": "2027-05-31"})
    status, payload, _ = seeded("flexcontract", "status", "FC-02", "active", actor="second.lead")
    assert status == 1 and payload["error"] == "contract_overlap"  # type: ignore[index]
    # A different market may overlap; a later balancing contract may not
    # overlap either, but one starting after FC-01 ends is fine.
    add_contract(seeded, "FC-03", **{"--market": "capacity"})
    ok(seeded, "flexcontract status FC-03 active", actor="second.lead")
    add_contract(seeded, "FC-04", **{"--starts-on": "2027-01-01", "--ends-on": "2027-12-31"})
    ok(seeded, "flexcontract status FC-04 active", actor="second.lead")


def test_contract_validation_and_expiry(seeded: Runner) -> None:
    active_portfolio(seeded)
    status, payload, _ = seeded(
        "flexcontract",
        "add",
        "FC-01",
        "--portfolio",
        "FP-01",
        "--counterparty",
        "GridOp",
        "--market",
        "balancing",
        "--starts-on",
        "2026-12-31",
        "--ends-on",
        "2026-02-01",
        "--committed-kw",
        "10",
        "--availability-usd-per-kw-hour",
        "0.02",
        "--utilisation-usd-per-kwh",
        "0.50",
    )
    assert status == 2 and payload["error"] == "bad_period"  # type: ignore[index]
    add_contract(seeded)
    ok(seeded, "flexcontract status FC-01 active", actor="second.lead")
    # Cannot expire before the end date has passed (real clock is
    # before 2026-12-31 in the test world only if run earlier; the
    # guard compares against today, so use a far-future contract).
    add_contract(
        seeded,
        "FC-FAR",
        **{"--market": "wholesale", "--starts-on": "2026-02-01", "--ends-on": "2999-12-31"},
    )
    ok(seeded, "flexcontract status FC-FAR active", actor="second.lead")
    assert err(seeded, "flexcontract status FC-FAR expired") == "not_ended"
    ok(seeded, "flexcontract status FC-FAR suspended")
    ok(seeded, "flexcontract status FC-FAR terminated")
    assert err(seeded, "flexcontract status FC-FAR active") == "bad_transition"


def test_baseline_samples(seeded: Runner) -> None:
    active_portfolio(seeded)
    sample = ok(
        seeded,
        "flexsample add S-01 --load FL-01 --sample-on 2026-02-01 --avg-kw 140",
    )["flex_baseline_sample"]
    assert sample["avg_w"] == 140_000 and sample["excluded"] is False
    # One sample per load per day.
    assert (
        err(seeded, "flexsample add S-02 --load FL-01 --sample-on 2026-02-01 --avg-kw 141")
        == "duplicate_sample_day"
    )
    # Exclusion needs a reason; a reason without exclusion is refused.
    assert (
        err(
            seeded,
            "flexsample add S-03 --load FL-01 --sample-on 2026-02-02" " --avg-kw 90 --excluded",
        )
        == "exclusion_reason_required"
    )
    assert (
        err(
            seeded,
            "flexsample add S-03 --load FL-01 --sample-on 2026-02-02"
            " --avg-kw 90 --exclusion-reason Holiday",
        )
        == "exclusion_reason_not_applicable"
    )
    ok(
        seeded,
        "flexsample add S-03 --load FL-01 --sample-on 2026-02-02"
        " --avg-kw 90 --excluded --exclusion-reason Holiday",
    )
    assert ok(seeded, "flexsample list --load FL-01 --excluded yes")["count"] == 1
    assert ok(seeded, "flexsample list --load FL-01 --excluded no")["count"] == 1
    load = show(seeded, "flexload show FL-01", "flex_load")
    assert load["usable_sample_count"] == 1
    assert err(seeded, "flexsample show S-99") == "baseline_sample_not_found"


def test_audit_trail(seeded: Runner) -> None:
    active_contract(seeded)
    status, payload, _ = seeded("audit", "--limit", "200")
    assert status == 0
    actions = [row["action"] for row in payload["audit"]]  # type: ignore[index]
    for expected in (
        "flexportfolio.add",
        "flexload.add",
        "flexload.status",
        "flexportfolio.status",
        "flexcontract.add",
        "flexcontract.status",
    ):
        assert expected in actions
