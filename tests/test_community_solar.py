"""Community solar gardens, subscribers, subscriptions and waitlist."""

from __future__ import annotations

import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from solvara.tables import TABLE_ORDER
from tests.conftest import (
    Runner,
    assert_cli_surface,
    cs_active_subscription,
    cs_add_period,
    cs_add_subscriber,
    cs_add_subscription,
    cs_open_garden,
    cs_verified_subscriber,
    err,
    err_status,
    ok,
)

_CS_TABLES = {
    "cs_gardens",
    "cs_subscribers",
    "cs_subscriptions",
    "cs_waitlist",
    "cs_periods",
    "cs_bill_credits",
}


def test_garden_and_subscriber_lifecycle(seeded: Runner) -> None:
    garden = cs_open_garden(seeded)
    assert garden["carveout_shares"] == 40 and garden["general_available_shares"] == 60
    assert garden["opened_on"] == "2026-01-01" and garden["carveout_met"] is False
    # Capacity must divide into whole shares; percents are exact.
    assert (
        err(
            seeded,
            "csgarden add GD-02 --site SITE-01 --name Bad --capacity-kw 100"
            " --share-unit-kw 3 --low-income-carveout-percent 40"
            " --max-subscriber-percent 50 --credit-rate-usd-per-kwh 0.10"
            " --fee-usd-per-share-month 1",
        )
        == "capacity_not_divisible"
    )
    assert (
        err(
            seeded,
            "csgarden add GD-02 --site SITE-99 --name Bad --capacity-kw 100"
            " --share-unit-kw 1 --low-income-carveout-percent 40"
            " --max-subscriber-percent 50 --credit-rate-usd-per-kwh 0.10"
            " --fee-usd-per-share-month 1",
        )
        == "site_not_found"
    )
    # Subscriber registration: bad email, duplicate account, income flag misuse.
    assert (
        err_status(
            seeded,
            "cssubscriber add SUB-09 --name X --kind residential"
            " --utility-account A-9 --email not-an-email"
            " --service-address Home",
        )[1]
        == "bad_email"
    )
    pending = cs_add_subscriber(seeded)
    assert pending["status"] == "pending" and pending["income_verified"] is False
    assert (
        err(
            seeded,
            "cssubscriber add SUB-02 --name Y --kind residential"
            " --utility-account ACCT-SUB-01 --email y@example.com"
            " --service-address Home",
        )
        == "utility_account_duplicate"
    )
    assert (
        err(
            seeded,
            "cssubscriber add SUB-02 --name Y --kind residential"
            " --utility-account A-2 --email y@example.com --service-address Home"
            " --income-verified",
        )
        == "income_verification_kind"
    )
    # Verification is second-person; a pending subscriber cannot enrol.
    assert err_status(seeded, "cssubscriber status SUB-01 verified")[1] == ("segregation_of_duties")
    assert err_status(
        seeded,
        "cssubscription add SS-01 --garden GD-01"
        " --subscriber SUB-01 --shares 10 --starts-on 2026-01-01",
    )[1] == ("subscriber_not_verified")
    verified = ok(seeded, "cssubscriber status SUB-01 verified --on 2026-01-01", actor="qa.lead")[
        "cs_subscriber"
    ]
    assert verified["verified_by"] == "qa.lead"
    # Garden suspend/close/retire guards.
    assert ok(seeded, "csgarden status GD-01 suspended")["cs_garden"]["status"] == "suspended"
    assert err_status(
        seeded,
        "cssubscription add SS-01 --garden GD-01"
        " --subscriber SUB-01 --shares 10 --starts-on 2026-01-01",
    )[1] == ("garden_not_open")
    assert ok(seeded, "csgarden status GD-01 open")["cs_garden"]["status"] == "open"
    assert err_status(seeded, "csgarden status GD-01 retired")[1] == "bad_transition"


def test_subscription_capacity_carveout_and_cap(seeded: Runner) -> None:
    cs_open_garden(seeded)
    cs_verified_subscriber(seeded, "SUB-01")
    cs_verified_subscriber(seeded, "SUB-02")
    cs_verified_subscriber(seeded, "SUB-03", "low_income")
    # Concentration cap: 51 of 100 shares exceeds the 50% cap.
    assert err_status(
        seeded,
        "cssubscription add SS-09 --garden GD-01"
        " --subscriber SUB-01 --shares 51 --starts-on 2026-01-01",
    )[1] == ("share_cap_exceeded")
    first = cs_add_subscription(seeded, "SS-01", **{"--shares": "50"})
    assert first["status"] == "pending" and first["allocated_kw"] == "50.000"
    assert first["share_bp"] == 5000
    # Pending shares already reserve: only 10 general shares remain.
    assert err_status(
        seeded,
        "cssubscription add SS-02 --garden GD-01"
        " --subscriber SUB-02 --shares 11 --starts-on 2026-01-01",
    )[1] == ("insufficient_shares")
    # Duplicate live subscription for one subscriber in one garden.
    assert (
        err(
            seeded,
            "cssubscription add SS-02 --garden GD-01 --subscriber SUB-01"
            " --shares 1 --starts-on 2026-01-01",
        )
        == "subscription_duplicate"
    )
    # Low-income shares draw on the carve-out pool.
    low = cs_add_subscription(seeded, "SS-03", **{"--subscriber": "SUB-03", "--shares": "50"})
    assert low["is_low_income"] is True
    garden = ok(seeded, "csgarden show GD-01")["cs_garden"]
    assert garden["reserved_shares"] == 100 and garden["available_shares"] == 0
    assert garden["carveout_met"] is True and garden["subscribed_bp"] == 10000
    # Activation is second-person and dated no earlier than the start.
    assert err_status(seeded, "cssubscription status SS-01 active --on 2026-01-01")[1] == (
        "segregation_of_duties"
    )
    assert (
        err_status(seeded, "cssubscription status SS-01 active --on 2025-12-31", actor="qa.lead")[1]
        == "activated_before_start"
    )
    active = ok(seeded, "cssubscription status SS-01 active --on 2026-01-01", actor="qa.lead")[
        "cs_subscription"
    ]
    assert active["activated_by"] == "qa.lead"
    assert ok(seeded, "cssubscription list --garden GD-01")["count"] == 2
    assert ok(seeded, "cssubscriber show SUB-03")["cs_subscriber"]["live_subscriptions"] == 1


def test_low_income_income_verification_gate(seeded: Runner) -> None:
    cs_open_garden(seeded)
    # Registered low-income without verified income: enrolment refused.
    cs_add_subscriber(seeded, "SUB-01", "low_income", **{"--income-verified": ""})
    ok(seeded, "cssubscriber status SUB-01 verified --on 2026-01-01", actor="qa.lead")
    assert err_status(
        seeded,
        "cssubscription add SS-01 --garden GD-01"
        " --subscriber SUB-01 --shares 10 --starts-on 2026-01-01",
    )[1] == ("income_not_verified")
    # Suspend and re-verify with income evidence recorded.
    ok(seeded, "cssubscriber status SUB-01 suspended")
    reverified = ok(
        seeded, "cssubscriber status SUB-01 verified --income-verified", actor="qa.lead"
    )["cs_subscriber"]
    assert reverified["income_verified"] is True
    assert cs_add_subscription(seeded)["is_low_income"] is True


def _waitlist(run: Runner, code: str, subscriber: str, shares: str, joined: str) -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"cswaitlist add {code} --garden GD-01 --subscriber {subscriber}"
        f" --requested-shares {shares} --joined-on {joined}",
    )["cs_waitlist_entry"]


def test_waitlist_priority_offer_and_accept(seeded: Runner) -> None:
    cs_open_garden(seeded)
    for code in ("SUB-01", "SUB-02", "SUB-03"):
        cs_verified_subscriber(seeded, code)
    cs_verified_subscriber(seeded, "SUB-04", "low_income")
    # Fill the general pool; low-income shares remain available.
    cs_active_subscription(seeded, "SS-01", **{"--shares": "50"})
    cs_active_subscription(seeded, "SS-02", **{"--subscriber": "SUB-02", "--shares": "10"})
    _waitlist(seeded, "WL-01", "SUB-03", "5", "2026-01-02")
    _waitlist(seeded, "WL-02", "SUB-04", "5", "2026-01-03")
    assert (
        err(
            seeded,
            "cswaitlist add WL-03 --garden GD-01 --subscriber SUB-03"
            " --requested-shares 1 --joined-on 2026-01-04",
        )
        == "waitlist_duplicate"
    )
    # The residential entry cannot be offered carve-out shares.
    assert (
        err_status(
            seeded,
            "cswaitlist status WL-01 offered --on 2026-01-05" " --offer-expires-on 2026-01-12",
        )[1]
        == "insufficient_shares"
    )
    offered = ok(
        seeded, "cswaitlist status WL-02 offered --on 2026-01-05" " --offer-expires-on 2026-01-12"
    )["cs_waitlist_entry"]
    assert offered["status"] == "offered" and offered["is_low_income"] is True
    # Acceptance after expiry is refused and leaves the offer standing.
    assert (
        err_status(
            seeded,
            "cswaitlist accept WL-02 --subscription SS-04"
            " --starts-on 2026-01-13 --on 2026-01-13",
        )[1]
        == "offer_expired"
    )
    assert ok(seeded, "cswaitlist show WL-02")["cs_waitlist_entry"]["status"] == "offered"
    accepted = ok(
        seeded,
        "cswaitlist accept WL-02 --subscription SS-04" " --starts-on 2026-01-10 --on 2026-01-10",
    )["cs_subscription"]
    assert accepted["status"] == "pending" and accepted["shares"] == 5
    entry = ok(seeded, "cswaitlist show WL-02")["cs_waitlist_entry"]
    assert entry["status"] == "accepted" and entry["subscription_code"] == "SS-04"
    # Service order lists low-income entries first.
    listed = ok(seeded, "cswaitlist list --garden GD-01")["cs_waitlist"]
    assert [row["code"] for row in listed] == ["WL-02", "WL-01"]


def test_waitlist_queue_cannot_be_jumped(seeded: Runner) -> None:
    cs_open_garden(seeded)
    cs_verified_subscriber(seeded, "SUB-01", "low_income")
    cs_verified_subscriber(seeded, "SUB-02")
    _waitlist(seeded, "WL-01", "SUB-01", "5", "2026-01-02")
    _waitlist(seeded, "WL-02", "SUB-02", "5", "2026-01-03")
    # An earlier low-income entry that fits blocks a later offer.
    assert (
        err_status(
            seeded,
            "cswaitlist status WL-02 offered --on 2026-01-05" " --offer-expires-on 2026-01-12",
        )[1]
        == "waitlist_queue"
    )
    ok(seeded, "cswaitlist status WL-01 offered --on 2026-01-05 --offer-expires-on 2026-01-12")
    # Offered shares are held back from the next offer's pool check is
    # exercised via decline freeing the queue head.
    ok(seeded, "cswaitlist status WL-01 declined --on 2026-01-06")
    assert (
        ok(
            seeded,
            "cswaitlist status WL-02 offered --on 2026-01-07" " --offer-expires-on 2026-01-14",
        )["cs_waitlist_entry"]["status"]
        == "offered"
    )
    assert err_status(seeded, "cswaitlist status WL-02 accepted")[1] == "use_accept_command"
    ok(seeded, "cswaitlist status WL-02 withdrawn --on 2026-01-08")


def test_churn_transfer_and_cancel(seeded: Runner) -> None:
    cs_open_garden(seeded)
    cs_verified_subscriber(seeded, "SUB-01")
    cs_verified_subscriber(seeded, "SUB-02")
    cs_verified_subscriber(seeded, "SUB-03")
    cs_active_subscription(seeded, "SS-01", **{"--shares": "20", "--ends-on": "2026-12-31"})
    # Transfer is second-person; the new row keeps shares and terms.
    assert (
        err_status(
            seeded,
            "cssubscription transfer SS-01 --new-code SS-02"
            " --to-subscriber SUB-02 --on 2026-06-01",
        )[1]
        == "segregation_of_duties"
    )
    moved = ok(
        seeded,
        "cssubscription transfer SS-01 --new-code SS-02" " --to-subscriber SUB-02 --on 2026-06-01",
        actor="qa.lead",
    )["cs_subscription"]
    assert moved["status"] == "active" and moved["shares"] == 20
    assert moved["transferred_from_code"] == "SS-01" and moved["ends_on"] == "2026-12-31"
    old = ok(seeded, "cssubscription show SS-01")["cs_subscription"]
    assert old["status"] == "transferred" and old["ended_on"] == "2026-06-01"
    # Churn needs a reason, inside the term, and frees the shares.
    assert err_status(seeded, "cssubscription status SS-02 churned --on 2026-07-01")[1] == (
        "reason_required"
    )
    assert (
        err_status(seeded, "cssubscription status SS-02 churned --on 2027-01-02" " --reason moved")[
            1
        ]
        == "churn_after_term"
    )
    churned = ok(
        seeded, "cssubscription status SS-02 churned --on 2026-07-01" " --reason moved-away"
    )["cs_subscription"]
    assert churned["end_reason"] == "moved-away"
    assert ok(seeded, "csgarden show GD-01")["cs_garden"]["reserved_shares"] == 0
    # Pending subscriptions cancel with a reason; terminal rows stay put.
    cs_add_subscription(seeded, "SS-03", **{"--subscriber": "SUB-03"})
    cancelled = ok(
        seeded, "cssubscription status SS-03 cancelled --on 2026-01-02" " --reason changed-mind"
    )["cs_subscription"]
    assert cancelled["status"] == "cancelled"
    assert err_status(seeded, "cssubscription status SS-03 active")[1] == "bad_transition"
    # Closing a subscriber with a live subscription is refused.
    cs_active_subscription(seeded, "SS-04", **{"--subscriber": "SUB-03"})
    assert err_status(seeded, "cssubscriber status SUB-03 closed")[1] == (
        "subscriber_subscriptions_live"
    )


def test_reports_and_exit_codes(seeded: Runner) -> None:
    cs_open_garden(seeded)
    cs_verified_subscriber(seeded, "SUB-01")
    cs_verified_subscriber(seeded, "SUB-02")
    cs_active_subscription(seeded, "SS-01", **{"--shares": "50"})
    cs_active_subscription(seeded, "SS-02", **{"--subscriber": "SUB-02", "--shares": "10"})
    # General pool full, carve-out untouched: report exits 1.
    status, payload, _ = seeded("csgarden", "report", "--as-of", "2026-02-01")
    assert status == 1
    report = payload["cs_garden_report"]  # type: ignore[index]
    assert report["has_carveout_shortfall"] is True
    assert report["carveout_shortfall_gardens"] == ["GD-01"]
    # Subscription report: churn rate and expired offers.
    ok(seeded, "cssubscription status SS-02 churned --on 2026-03-01 --reason moved")
    cs_verified_subscriber(seeded, "SUB-03", "low_income")
    _waitlist(seeded, "WL-01", "SUB-03", "5", "2026-03-02")
    ok(seeded, "cswaitlist status WL-01 offered --on 2026-03-03 --offer-expires-on 2026-03-10")
    status, payload, _ = seeded("cssubscription", "report", "--as-of", "2026-03-15")
    assert status == 1
    sub_report = payload["cs_subscription_report"]  # type: ignore[index]
    assert sub_report["churned_count"] == 1 and sub_report["churn_rate_bp"] == 5000
    assert sub_report["expired_offers"] == ["WL-01"]
    # Not found is 1, unusable input is 2, text renders.
    assert err_status(seeded, "csgarden show GD-99")[0] == 1
    assert (
        err_status(
            seeded,
            "csgarden add GD-02 --site SITE-01 --name X --capacity-kw -5"
            " --share-unit-kw 1 --low-income-carveout-percent 40"
            " --max-subscriber-percent 50 --credit-rate-usd-per-kwh 0.10"
            " --fee-usd-per-share-month 1",
        )[0]
        == 2
    )
    status, _, text = seeded("csgarden", "list", as_json=False)
    assert status == 0 and "GD-01" in text


def test_export_health_and_surface(seeded: Runner, tmp_path: Path) -> None:
    cs_open_garden(seeded)
    cs_verified_subscriber(seeded)
    cs_active_subscription(seeded)
    cs_add_period(seeded)
    assert SCHEMA_VERSION == 78
    assert SCHEMA_VERSION == 78
    assert SCHEMA_VERSION == 78
    assert SCHEMA_VERSION == 78
    status, payload, _ = seeded("status")
    assert status == 0 and payload["schema_version"] == SCHEMA_VERSION  # type: ignore[index]
    path = tmp_path / "export.json"
    assert seeded("export", str(path))[0] == 0
    document = json.loads(path.read_text())
    assert document["schema_version"] == SCHEMA_VERSION
    assert set(document["tables"]) >= _CS_TABLES
    assert [t for t in TABLE_ORDER if t in _CS_TABLES] == [
        "cs_gardens",
        "cs_subscribers",
        "cs_subscriptions",
        "cs_waitlist",
        "cs_periods",
        "cs_bill_credits",
    ]
    assert_cli_surface(
        {
            "csgarden add",
            "csgarden status",
            "cssubscriber add",
            "cssubscriber status",
            "cssubscription add",
            "cssubscription status",
            "cssubscription transfer",
            "cswaitlist add",
            "cswaitlist status",
            "cswaitlist accept",
            "csperiod add",
            "csperiod status",
            "cscredit apply",
            "cscredit void",
        },
        {
            "csgarden list",
            "csgarden show",
            "csgarden report",
            "cssubscriber list",
            "cssubscriber show",
            "cssubscription list",
            "cssubscription show",
            "cssubscription report",
            "cswaitlist list",
            "cswaitlist show",
            "csperiod list",
            "csperiod show",
            "cscredit list",
            "cscredit show",
            "cscredit ledger",
        },
    )
