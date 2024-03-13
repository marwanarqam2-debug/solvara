"""EV roaming, drivers, assignments, cards and battery health."""

from __future__ import annotations

from tests.conftest import Runner, entity_factory, err, err_status, ok
from tests.conftest import report_payload as _report
from tests.test_ev_network import add_vehicle

add_partner = entity_factory(
    ("roaming", "partner-add"),
    {
        "--name": "ChargeNet",
        "--country": "DE",
        "--commission-percent": "10",
        "--starts-on": "2026-01-01",
        "--ends-on": "2027-01-01",
    },
    "roaming_partner",
    "RP-01",
)
add_usage = entity_factory(
    ("roaming", "usage-add"),
    {
        "--partner": "RP-01",
        "--external-ref": "EXT-1",
        "--starts-at": "2026-02-01T08:00:00Z",
        "--ends-at": "2026-02-01T09:00:00Z",
        "--energy-kwh": "40",
        "--amount": "20.00",
        "--vehicle": "EV-01",
    },
    "roaming_usage",
    "RU-01",
)
add_driver = entity_factory(
    ("evdriver", "add"),
    {
        "--name": "MonaDriver",
        "--licence-ref": "LIC-1",
        "--licence-expires-on": "2027-06-01",
        "--fleet": "NorthDepot",
    },
    "ev_driver",
    "DR-01",
)


def report(run: Runner, key: str, text: str, expect: int = 0) -> dict:  # type: ignore[type-arg]
    return _report(run, key, text, expect)


def active_partner(run: Runner) -> None:
    add_partner(run)
    ok(run, "roaming partner-status RP-01 active")
    add_vehicle(run)


def verified_usage(run: Runner, code: str = "RU-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    add_usage(run, code, **over)
    return ok(run, f"roaming usage-status {code} verified --on 2026-02-20", actor="finance.lead")[
        "roaming_usage"
    ]


def test_partner_lifecycle_and_validation(seeded: Runner) -> None:
    partner = add_partner(seeded)
    assert partner["status"] == "draft"
    assert partner["commission_bp"] == 1000
    assert (
        err(
            seeded,
            "roaming partner-add RP-02 --name X --country DEU"
            " --commission-percent 5 --starts-on 2026-01-01",
        )
        == "bad_country_code"
    )
    ok(seeded, "roaming partner-status RP-01 active")
    listed = ok(seeded, "roaming partner-list --country DE")["roaming_partners"]
    assert [row["code"] for row in listed] == ["RP-01"]


def test_usage_commission_duplicate_and_window(seeded: Runner) -> None:
    active_partner(seeded)
    usage = add_usage(seeded)
    # 10% commission on 2000 cents, exact.
    assert usage["commission_cents"] == 200
    assert usage["net_cents"] == 1800
    assert (
        err(
            seeded,
            "roaming usage-add RU-02 --partner RP-01 --external-ref EXT-1"
            " --starts-at 2026-02-03T08:00:00Z --ends-at 2026-02-03T09:00:00Z"
            " --energy-kwh 10 --amount 5.00",
        )
        == "duplicate_external_ref"
    )
    assert (
        err(
            seeded,
            "roaming usage-add RU-03 --partner RP-01 --external-ref EXT-9"
            " --starts-at 2025-12-01T08:00:00Z --ends-at 2025-12-01T09:00:00Z"
            " --energy-kwh 10 --amount 5.00",
        )
        == "usage_outside_agreement"
    )
    # Voiding frees the external reference for a corrected record.
    ok(seeded, "roaming usage-status RU-01 void")
    again = add_usage(seeded, "RU-02")
    assert again["external_ref"] == "EXT-1"


def test_usage_verification_second_person(seeded: Runner) -> None:
    active_partner(seeded)
    add_usage(seeded)
    assert err(seeded, "roaming usage-status RU-01 verified") == "segregation_of_duties"
    verified = ok(
        seeded, "roaming usage-status RU-01 verified --on 2026-02-02", actor="finance.lead"
    )["roaming_usage"]
    assert verified["verified_by"] == "finance.lead"
    partner = ok(seeded, "roaming partner-show RP-01")["roaming_partner"]
    assert partner["verified_count"] == 1
    assert partner["net_cents"] == 1800
    # Termination refuses unsettled usage.
    assert err(seeded, "roaming partner-status RP-01 terminated") == "partner_has_usage"


def test_settlement_gather_confirm_pay(seeded: Runner) -> None:
    active_partner(seeded)
    verified_usage(seeded)
    verified_usage(
        seeded,
        "RU-02",
        **{
            "--external-ref": "EXT-2",
            "--starts-at": "2026-02-10T08:00:00Z",
            "--ends-at": "2026-02-10T09:00:00Z",
            "--energy-kwh": "20",
            "--amount": "10.00",
        },
    )
    # A recorded (unverified) record in the window is not gathered.
    add_usage(
        seeded,
        "RU-03",
        **{
            "--external-ref": "EXT-3",
            "--starts-at": "2026-02-15T08:00:00Z",
            "--ends-at": "2026-02-15T09:00:00Z",
        },
    )
    settlement = ok(
        seeded,
        "roaming settlement-add RS-01 --partner RP-01"
        " --period-start 2026-02-01 --period-end 2026-03-01",
    )["roaming_settlement"]
    assert settlement["usage_count"] == 2
    assert settlement["energy_wh"] == 60_000
    assert settlement["gross_cents"] == 3000
    assert settlement["commission_cents"] == 300
    assert settlement["net_cents"] == 2700
    usage = ok(seeded, "roaming usage-show RU-01")["roaming_usage"]
    assert usage["status"] == "settled"
    assert usage["settlement"] == "RS-01"
    assert err(seeded, "roaming settlement-status RS-01 confirmed --on 2026-03-02") == (
        "segregation_of_duties"
    )
    assert (
        err(
            seeded,
            "roaming settlement-status RS-01 confirmed --on 2026-02-15",
            actor="finance.lead",
        )
        == "confirmed_before_period_end"
    )
    ok(
        seeded,
        "roaming settlement-status RS-01 confirmed --on 2026-03-02",
        actor="finance.lead",
    )
    paid = ok(seeded, "roaming settlement-status RS-01 paid --on 2026-03-10")["roaming_settlement"]
    assert paid["paid_on"] == "2026-03-10"
    # Nothing verified remains in the window for a second settlement.
    assert (
        err(
            seeded,
            "roaming settlement-add RS-02 --partner RP-01"
            " --period-start 2026-02-01 --period-end 2026-03-01",
        )
        == "nothing_to_settle"
    )


def test_settlement_void_returns_usage(seeded: Runner) -> None:
    active_partner(seeded)
    verified_usage(seeded)
    ok(
        seeded,
        "roaming settlement-add RS-01 --partner RP-01"
        " --period-start 2026-02-01 --period-end 2026-03-01",
    )
    ok(seeded, "roaming settlement-status RS-01 void")
    usage = ok(seeded, "roaming usage-show RU-01")["roaming_usage"]
    assert usage["status"] == "verified"
    assert usage["settlement"] is None
    # The same period can be settled again after the void.
    again = ok(
        seeded,
        "roaming settlement-add RS-02 --partner RP-01"
        " --period-start 2026-02-01 --period-end 2026-03-01",
    )["roaming_settlement"]
    assert again["usage_count"] == 1


def test_roaming_report_attention_on_unverified(seeded: Runner) -> None:
    active_partner(seeded)
    add_usage(seeded)
    payload = report(seeded, "roaming_report", "roaming report", expect=1)
    assert payload["recorded"] == 1
    assert payload["net_cents"] == 0
    ok(seeded, "roaming usage-status RU-01 verified --on 2026-02-02", actor="finance.lead")
    payload = report(seeded, "roaming_report", "roaming report --partner RP-01")
    assert payload["net_cents"] == 1800
    assert payload["partners"][0]["partner"] == "RP-01"
    assert payload["attention"] is False


def test_driver_assignment_overlap_and_licence(seeded: Runner) -> None:
    add_vehicle(seeded)
    add_vehicle(seeded, "EV-02")
    driver = add_driver(seeded)
    assert driver["status"] == "active"
    assignment = ok(
        seeded,
        "evdriver assign AS-01 --driver DR-01 --vehicle EV-01"
        " --starts-on 2026-02-01 --ends-on 2026-08-01",
    )["driver_assignment"]
    assert assignment["status"] == "assigned"
    assert (
        err(
            seeded,
            "evdriver assign AS-02 --driver DR-01 --vehicle EV-02 --starts-on 2026-03-01",
        )
        == "assignment_overlap"
    )
    add_driver(seeded, "DR-02", **{"--licence-ref": "LIC-2"})
    assert (
        err(
            seeded,
            "evdriver assign AS-03 --driver DR-02 --vehicle EV-01 --starts-on 2026-03-01",
        )
        == "assignment_overlap"
    )
    # Abutting windows do not overlap.
    ok(
        seeded,
        "evdriver assign AS-04 --driver DR-02 --vehicle EV-01"
        " --starts-on 2026-08-01 --ends-on 2027-01-01",
    )
    assert err(seeded, "evdriver status DR-01 suspended") == "driver_assigned"
    done = ok(seeded, "evdriver assignment-status AS-01 completed --on 2026-07-15")[
        "driver_assignment"
    ]
    assert done["closed_on"] == "2026-07-15"
    ok(seeded, "evdriver status DR-01 suspended")


def test_driver_licence_window_guards(seeded: Runner) -> None:
    add_vehicle(seeded)
    add_driver(seeded, **{"--licence-expires-on": "2026-03-01"})
    assert (
        err(
            seeded,
            "evdriver assign AS-01 --driver DR-01 --vehicle EV-01"
            " --starts-on 2026-02-01 --ends-on 2026-06-01",
        )
        == "licence_expires_in_window"
    )
    assert (
        err(
            seeded,
            "evdriver assign AS-01 --driver DR-01 --vehicle EV-01 --starts-on 2026-04-01",
        )
        == "licence_expired"
    )
    ok(
        seeded,
        "evdriver assign AS-01 --driver DR-01 --vehicle EV-01"
        " --starts-on 2026-02-01 --ends-on 2026-03-01",
    )


def test_charge_cards_token_uniqueness(seeded: Runner) -> None:
    add_driver(seeded)
    card = ok(
        seeded,
        "evdriver card-add CC-01 --driver DR-01 --token-ref TOK-1"
        " --issued-on 2026-01-01 --expires-on 2027-01-01",
    )["charge_card"]
    assert card["status"] == "active"
    assert (
        err(
            seeded,
            "evdriver card-add CC-02 --driver DR-01 --token-ref TOK-1" " --issued-on 2026-01-02",
        )
        == "duplicate_token_ref"
    )
    ok(seeded, "evdriver card-status CC-01 revoked")
    # A revoked token may be reissued.
    ok(
        seeded,
        "evdriver card-add CC-02 --driver DR-01 --token-ref TOK-1" " --issued-on 2026-02-01",
    )
    driver = ok(seeded, "evdriver show DR-01")["ev_driver"]
    assert driver["active_cards"] == 1
    assert err(seeded, "evdriver card-status CC-01 active") == "bad_transition"


def test_driver_report_licence_risk(seeded: Runner) -> None:
    add_driver(seeded, **{"--licence-expires-on": "2026-02-20"})
    payload = report(seeded, "driver_report", "evdriver report --as-of 2026-02-01", expect=1)
    assert payload["expiring_soon_count"] == 1
    assert payload["drivers"][0]["licence_days_left"] == 19
    payload = report(
        seeded,
        "driver_report",
        "evdriver report --as-of 2026-01-01 --within-days 7",
    )
    assert payload["attention"] is False
    payload = report(seeded, "driver_report", "evdriver report --as-of 2026-03-01", expect=1)
    assert payload["expired_count"] == 1


def test_battery_health_lifecycle_and_report(seeded: Runner) -> None:
    add_vehicle(seeded)
    health = ok(
        seeded,
        "evvehicle health-add BH-01 --vehicle EV-01 --measured-on 2026-02-01"
        " --capacity-kwh 54 --cycles 800",
    )["battery_health"]
    assert health["soh_bp"] == 9000
    assert (
        err(
            seeded,
            "evvehicle health-add BH-02 --vehicle EV-01 --measured-on 2026-03-01"
            " --capacity-kwh 61",
        )
        == "capacity_above_nameplate"
    )
    assert (
        err(
            seeded,
            "evvehicle health-add BH-02 --vehicle EV-01 --measured-on 2026-03-01"
            " --capacity-kwh 53 --cycles 700",
        )
        == "cycles_backwards"
    )
    assert err(seeded, "evvehicle health-status BH-01 verified") == "segregation_of_duties"
    ok(
        seeded,
        "evvehicle health-status BH-01 verified --on 2026-02-02",
        actor="workshop.lead",
    )
    payload = report(seeded, "battery_health_report", "evvehicle health-report")
    assert payload["measured_count"] == 1
    assert payload["mean_soh_bp"] == 9000
    assert payload["attention"] is False
    # A later verified reading below the floor flips the report.
    ok(
        seeded,
        "evvehicle health-add BH-02 --vehicle EV-01 --measured-on 2026-06-01"
        " --capacity-kwh 45 --cycles 1200",
    )
    ok(
        seeded,
        "evvehicle health-status BH-02 verified --on 2026-06-02",
        actor="workshop.lead",
    )
    payload = report(seeded, "battery_health_report", "evvehicle health-report", expect=1)
    assert payload["below_floor_count"] == 1
    assert payload["vehicles"][0]["soh_bp"] == 7500
    payload = report(
        seeded,
        "battery_health_report",
        "evvehicle health-report --min-soh-percent 70",
    )
    assert payload["attention"] is False


def test_unknown_driver_and_partner_typed(seeded: Runner) -> None:
    assert err_status(seeded, "evdriver show DR-99")[0] == 1
    assert err_status(seeded, "roaming partner-show RP-99")[0] == 1
    assert (
        err_status(
            seeded,
            "evdriver assign AS-01 --driver DR-99 --vehicle EV-99 --starts-on 2026-02-01",
        )[0]
        == 1
    )
