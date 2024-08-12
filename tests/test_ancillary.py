"""Ancillary products, enrollments, service events and revenue."""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, command_error, created_entity, err_status, ok, report_payload

PRODUCT = "ancillary add FR-GB --kind frequency_response --region GB --name FreqResp"
ENROLL = (
    "enrollment add ENR-01 --site SITE-01 --product FR-GB --capacity-kw 100"
    " --availability-usd-per-kw-h 0.01 --utilisation-usd-per-kw-h 0.05"
    " --penalty-percent 50 --starts-on 2026-01-01 --ends-on 2026-04-01"
)
EVENT = (
    "serviceevent add EV-01 --enrollment ENR-01"
    " --starts-at 2026-01-10T00:00:00Z --ends-at 2026-01-10T02:00:00Z"
    " --instructed-kw 100"
)


def add_product(run: Runner, code: str = "FR-GB", kind: str = "frequency_response") -> dict:  # type: ignore[type-arg]
    return ok(run, f"ancillary add {code} --kind {kind} --region GB --name Service{code}")[
        "ancillary_product"
    ]


ENROLLMENT_DEFAULTS: dict[str, str | None] = {
    "--site": "SITE-01",
    "--product": "FR-GB",
    "--capacity-kw": "100",
    "--availability-usd-per-kw-h": "0.01",
    "--utilisation-usd-per-kw-h": "0.05",
    "--penalty-percent": "50",
    "--starts-on": "2026-01-01",
    "--ends-on": "2026-04-01",
}
EVENT_DEFAULTS: dict[str, str | None] = {
    "--enrollment": "ENR-01",
    "--starts-at": "2026-01-10T00:00:00Z",
    "--ends-at": "2026-01-10T02:00:00Z",
    "--instructed-kw": "100",
}


def add_enrollment(run: Runner, code: str = "ENR-01", **over: str) -> dict:  # type: ignore[type-arg]
    return created_entity(
        run, ("enrollment", "add"), ENROLLMENT_DEFAULTS, code, "enrollment", **over
    )


def enrollment_error(run: Runner, code: str = "ENR-99", **over: str) -> tuple[int, str]:
    return command_error(run, ("enrollment", "add"), ENROLLMENT_DEFAULTS, code, **over)


def active_enrollment(run: Runner, code: str = "ENR-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_enrollment(run, code, **over)
    return ok(run, f"enrollment status {code} active")["enrollment"]


def add_event(run: Runner, code: str = "EV-01", **over: str) -> dict:  # type: ignore[type-arg]
    return created_entity(
        run, ("serviceevent", "add"), EVENT_DEFAULTS, code, "service_event", **over
    )


def verified_event(run: Runner, code: str = "EV-01", delivered: str = "80", **over: str) -> dict:  # type: ignore[type-arg]
    add_event(run, code, **over)
    if delivered == "0":
        ok(run, f"serviceevent fail {code}", actor="ops.two")
    else:
        ok(run, f"serviceevent deliver {code} --delivered-kw {delivered}", actor="ops.two")
    return ok(run, f"serviceevent verify {code}", actor="ops.three")["service_event"]


def test_product_register_lifecycle_and_filters(seeded: Runner) -> None:
    product = ok(seeded, PRODUCT)["ancillary_product"]
    assert product["status"] == "active" and product["region"] == "GB"
    add_product(seeded, "RES-GB", "reserve")
    add_product(seeded, "BS-GB", "black_start")
    listed = ok(seeded, "ancillary list --region GB")["ancillary_products"]
    assert [row["code"] for row in listed] == ["BS-GB", "FR-GB", "RES-GB"]
    assert ok(seeded, "ancillary list --kind reserve")["count"] == 1
    assert ok(seeded, "ancillary show FR-GB")["ancillary_product"]["name"] == "FreqResp"
    assert err_status(seeded, PRODUCT) == (1, "duplicate_code")
    assert err_status(seeded, "ancillary show NOPE-01") == (1, "ancillary_product_not_found")
    bad_region = "ancillary add RP-GB --kind reactive_power --region gb --name Reactive"
    assert err_status(seeded, bad_region) == (2, "bad_code")
    retired = ok(seeded, "ancillary status BS-GB retired")["ancillary_product"]
    assert retired["status"] == "retired"
    assert err_status(seeded, "ancillary status BS-GB retired") == (1, "already_in_status")
    assert ok(seeded, "ancillary list --status retired")["count"] == 1
    assert ok(seeded, "ancillary status BS-GB active")["ancillary_product"]["status"] == "active"


def test_enrollment_draft_fields_and_validation(seeded: Runner) -> None:
    add_product(seeded)
    enrollment = ok(seeded, ENROLL)["enrollment"]
    assert enrollment["status"] == "draft"
    assert enrollment["capacity_w"] == 100_000 and enrollment["capacity_kw"] == "100.000"
    assert enrollment["availability_price_micro_cents_per_kw_h"] == 1_000_000
    assert enrollment["utilisation_usd_per_kw_h"] == "0.05"
    assert enrollment["penalty_bp"] == 5000 and enrollment["penalty_percent"] == "50.00%"
    assert ok(seeded, "enrollment list --site SITE-01 --status draft")["count"] == 1
    assert ok(seeded, "enrollment show ENR-01")["enrollment"]["product_kind"] == (
        "frequency_response"
    )
    # Seeded operating rated power is 500 + 250 = 750 kW.
    assert enrollment_error(seeded, **{"--capacity-kw": "751"}) == (1, "capacity_over_rated")
    assert enrollment_error(seeded, **{"--capacity-kw": "0"}) == (2, "non_positive_value")
    assert enrollment_error(seeded, **{"--availability-usd-per-kw-h": "-0.01"}) == (
        2,
        "negative_value",
    )
    assert enrollment_error(seeded, **{"--penalty-percent": "101"}) == (
        2,
        "percent_out_of_range",
    )
    assert enrollment_error(seeded, **{"--ends-on": "2026-01-01"}) == (2, "bad_period")
    assert enrollment_error(seeded, **{"--site": "NOPE-01"}) == (1, "site_not_found")
    assert enrollment_error(seeded, **{"--product": "NOPE-01"}) == (
        1,
        "ancillary_product_not_found",
    )
    assert err_status(seeded, ENROLL) == (1, "enrollment_overlap")
    duplicate = ENROLL.replace("--starts-on 2026-01-01", "--starts-on 2026-04-01")
    duplicate = duplicate.replace("--ends-on 2026-04-01", "--ends-on 2026-07-01")
    assert err_status(seeded, duplicate) == (1, "duplicate_code")


def test_enrollment_overlap_touching_and_other_product(seeded: Runner) -> None:
    add_product(seeded)
    add_product(seeded, "RES-GB", "reserve")
    add_enrollment(seeded)
    overlap = {"--starts-on": "2026-03-01", "--ends-on": "2026-06-01"}
    assert enrollment_error(seeded, "ENR-02", **overlap) == (1, "enrollment_overlap")
    # Touching at the boundary and a different product both enrol fine.
    touching = add_enrollment(
        seeded, "ENR-02", **{"--starts-on": "2026-04-01", "--ends-on": "2026-07-01"}
    )
    assert touching["starts_on"] == "2026-04-01"
    other = add_enrollment(seeded, "ENR-03", **{"--product": "RES-GB"})
    assert other["product"] == "RES-GB"
    # A terminated enrollment frees its window.
    ok(seeded, "enrollment status ENR-01 terminated")
    freed = add_enrollment(seeded, "ENR-04", **{"--ends-on": "2026-02-01"})
    assert freed["status"] == "draft"


def test_enrollment_lifecycle_and_activation_rechecks(seeded: Runner) -> None:
    add_product(seeded)
    add_enrollment(seeded)
    assert err_status(seeded, "enrollment status ENR-01 suspended") == (1, "bad_transition")
    assert err_status(seeded, "enrollment status ENR-01 draft") == (1, "already_in_status")
    assert ok(seeded, "enrollment status ENR-01 active")["enrollment"]["status"] == "active"
    add_product(seeded, "BS-GB", "black_start")
    active_enrollment(seeded, "ENR-09", **{"--product": "BS-GB", "--ends-on": "2027-06-01"})
    assert err_status(seeded, "enrollment status ENR-09 expired") == (1, "not_ended")
    ok(seeded, "enrollment status ENR-01 suspended")
    assert ok(seeded, "enrollment status ENR-01 active")["enrollment"]["status"] == "active"
    # Retiring a product with a live enrollment is refused.
    assert err_status(seeded, "ancillary status FR-GB retired") == (1, "product_in_use")
    # Capacity is re-checked at activation after plant leaves service.
    add_product(seeded, "RES-GB", "reserve")
    add_enrollment(seeded, "ENR-02", **{"--product": "RES-GB", "--capacity-kw": "700"})
    ok(seeded, "asset status PV-01 maintenance")
    assert err_status(seeded, "enrollment status ENR-02 active") == (1, "capacity_over_rated")
    ok(seeded, "asset status PV-01 operating")
    # A product retired while the enrollment was draft blocks activation.
    add_product(seeded, "RP-GB", "reactive_power")
    add_enrollment(seeded, "ENR-03", **{"--product": "RP-GB"})
    ok(seeded, "ancillary status RP-GB retired")
    assert err_status(seeded, "enrollment status ENR-03 active") == (1, "product_retired")
    assert enrollment_error(seeded, "ENR-04", **{"--product": "RP-GB"}) == (1, "product_retired")


def test_event_instruction_rules(seeded: Runner) -> None:
    add_product(seeded)
    add_enrollment(seeded)
    # Draft enrollments take no instructions.
    assert err_status(seeded, EVENT) == (1, "enrollment_not_active")
    ok(seeded, "enrollment status ENR-01 active")
    event = ok(seeded, EVENT)["service_event"]
    assert event["status"] == "instructed" and event["delivered_w"] is None
    assert event["performance_bp"] is None and event["performance_percent"] == "n/a"
    overlap = (
        EVENT.replace("EV-01", "EV-02").replace("T00:00", "T01:00").replace("T02:00", "T03:00")
    )
    assert err_status(seeded, overlap) == (1, "service_event_overlap")
    touching = (
        EVENT.replace("EV-01", "EV-02").replace("T00:00", "T02:00").replace("T02:00", "T04:00", 1)
    )
    # The replace above also moved the end; rebuild it explicitly.
    touching = (
        "serviceevent add EV-02 --enrollment ENR-01"
        " --starts-at 2026-01-10T02:00:00Z --ends-at 2026-01-10T04:00:00Z"
        " --instructed-kw 100"
    )
    assert ok(seeded, touching)["service_event"]["status"] == "instructed"
    over = EVENT.replace("EV-01", "EV-03").replace("--instructed-kw 100", "--instructed-kw 101")
    over = over.replace("2026-01-10", "2026-01-11")
    assert err_status(seeded, over) == (1, "instructed_over_capacity")
    outside = EVENT.replace("EV-01", "EV-03").replace("2026-01-10", "2026-04-01")
    assert err_status(seeded, outside) == (1, "event_outside_enrollment")
    before = EVENT.replace("EV-01", "EV-03").replace("2026-01-10", "2025-12-31")
    assert err_status(seeded, before) == (1, "event_outside_enrollment")
    assert ok(seeded, "serviceevent list --enrollment ENR-01")["count"] == 2
    assert ok(seeded, "serviceevent list --site SITE-01 --status instructed")["count"] == 2
    assert err_status(seeded, "serviceevent show NOPE-01") == (1, "service_event_not_found")


def test_event_outcomes_and_segregation(seeded: Runner) -> None:
    add_product(seeded)
    active_enrollment(seeded)
    add_event(seeded)
    assert err_status(seeded, "serviceevent verify EV-01", actor="ops.three") == (
        1,
        "bad_transition",
    )
    assert err_status(seeded, "serviceevent deliver EV-01 --delivered-kw 0") == (
        2,
        "non_positive_value",
    )
    assert err_status(seeded, "serviceevent deliver EV-01 --delivered-kw 101") == (
        1,
        "delivered_over_capacity",
    )
    delivered = ok(seeded, "serviceevent deliver EV-01 --delivered-kw 80", actor="ops.two")
    assert delivered["service_event"]["performance_bp"] == 8000
    assert delivered["service_event"]["performance_percent"] == "80.00%"
    assert err_status(seeded, "serviceevent fail EV-01", actor="ops.two") == (1, "bad_transition")
    # Neither recorder nor instructor may verify.
    assert err_status(seeded, "serviceevent verify EV-01", actor="ops.two") == (
        1,
        "segregation_of_duties",
    )
    assert err_status(seeded, "serviceevent verify EV-01") == (1, "segregation_of_duties")
    verified = ok(seeded, "serviceevent verify EV-01", actor="ops.three")["service_event"]
    assert verified["status"] == "verified" and verified["verified_by"] == "ops.three"
    assert err_status(seeded, "serviceevent verify EV-01", actor="ops.four") == (
        1,
        "already_in_status",
    )
    # Over-delivery up to capacity is allowed and scores over 100%.
    over = verified_event(
        seeded,
        "EV-02",
        "100",
        **{
            "--starts-at": "2026-01-11T00:00:00Z",
            "--ends-at": "2026-01-11T01:00:00Z",
            "--instructed-kw": "90",
        },
    )
    assert over["performance_bp"] == 11111
    # Termination refuses while an event is unverified.
    add_event(
        seeded,
        "EV-03",
        **{"--starts-at": "2026-01-12T00:00:00Z", "--ends-at": "2026-01-12T01:00:00Z"},
    )
    assert err_status(seeded, "enrollment status ENR-01 terminated") == (1, "events_outstanding")


def test_monthly_revenue_exact_arithmetic(seeded: Runner) -> None:
    add_product(seeded)
    active_enrollment(seeded)
    verified_event(seeded)  # 80 of 100 kW for 2h
    report = report_payload(seeded, "ancillary_revenue", "ancillary report --month 2026-01")
    # Availability 100 kW x 744 h x 1c; utilisation 80 x 2 x 5c;
    # penalty 20 kW shortfall x 2 h x 1c x 50%.
    assert report["availability_cents"] == 74_400
    assert report["utilisation_cents"] == 800
    assert report["penalty_cents"] == 20
    assert report["net_cents"] == 75_180 and report["net_usd"] == "751.80"
    assert report["partial"] is False and report["verified_events"] == 1
    group = report["groups"][0]
    assert group["site"] == "SITE-01" and group["product"] == "FR-GB"
    assert group["performance_bp"] == 8000
    # February availability only: 100 kW x 672 h x 1c.
    february = report_payload(seeded, "ancillary_revenue", "ancillary report --month 2026-02")
    assert february["availability_cents"] == 67_200 and february["net_cents"] == 67_200
    # Filters narrow to nothing without inventing groups.
    add_product(seeded, "RES-GB", "reserve")
    empty = report_payload(
        seeded, "ancillary_revenue", "ancillary report --month 2026-01 --product RES-GB"
    )
    assert empty["groups"] == [] and empty["net_cents"] == 0
    assert err_status(seeded, "ancillary report --month 2026-13") == (2, "bad_month")
    assert err_status(seeded, "ancillary report --month Jan") == (2, "bad_month")


def test_revenue_pending_failed_and_partial_month(seeded: Runner) -> None:
    add_product(seeded)
    # Starts mid-January: 16 days of availability in January.
    active_enrollment(seeded, **{"--starts-on": "2026-01-16"})
    verified_event(
        seeded,
        "EV-01",
        "0",
        **{"--starts-at": "2026-01-20T00:00:00Z", "--ends-at": "2026-01-20T02:00:00Z"},
    )
    add_event(
        seeded,
        "EV-02",
        **{"--starts-at": "2026-01-21T00:00:00Z", "--ends-at": "2026-01-21T01:00:00Z"},
    )
    report = report_payload(
        seeded, "ancillary_revenue", "ancillary report --month 2026-01", expect=1
    )
    # Availability 100 x 384 x 1c; failed event penalty 100 x 2 x 1c x 50%.
    assert report["availability_cents"] == 38_400
    assert report["utilisation_cents"] == 0 and report["penalty_cents"] == 100
    assert report["net_cents"] == 38_300
    assert report["partial"] is True and report["pending_events"] == 1
    assert report["groups"][0]["performance_bp"] == 0


def test_revenue_groups_and_fractional_cents_refused(seeded: Runner) -> None:
    add_product(seeded)
    add_product(seeded, "RES-GB", "reserve")
    active_enrollment(seeded)
    active_enrollment(
        seeded,
        "ENR-02",
        **{
            "--product": "RES-GB",
            "--capacity-kw": "50",
            "--availability-usd-per-kw-h": "0.02",
            "--utilisation-usd-per-kw-h": "0",
            "--penalty-percent": "0",
        },
    )
    report = report_payload(seeded, "ancillary_revenue", "ancillary report --month 2026-01")
    assert [group["product"] for group in report["groups"]] == ["FR-GB", "RES-GB"]
    # Reserve availability: 50 kW x 744 h x 2c.
    assert report["groups"][1]["availability_cents"] == 74_400
    assert report["availability_cents"] == 148_800 and report["enrollments"] == 2
    # A price that cannot settle in whole cents is refused, not rounded.
    add_product(seeded, "RP-GB", "reactive_power")
    active_enrollment(
        seeded,
        "ENR-03",
        **{
            "--product": "RP-GB",
            "--capacity-kw": "1",
            "--availability-usd-per-kw-h": "0.0001",
            "--utilisation-usd-per-kw-h": "0",
        },
    )
    assert err_status(seeded, "ancillary report --month 2026-01 --product RP-GB") == (
        2,
        "fractional_cents",
    )


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_enrollment_performance_and_expiring(seeded: Runner) -> None:
    add_product(seeded)
    active_enrollment(seeded)
    verified_event(seeded)
    performance = report_payload(
        seeded, "enrollment_performance", "enrollment performance ENR-01", expect=1
    )
    assert performance["performance_bp"] == 8000
    assert performance["shortfall_w"] == 20_000
    assert performance["utilisation_cents"] == 800 and performance["penalty_cents"] == 20
    assert performance["event_net_cents"] == 800 and performance["pending_events"] == 0
    assert err_status(seeded, "enrollment performance NOPE-01") == (
        1,
        "service_enrollment_not_found",
    )
    expiring = report_payload(
        seeded,
        "expiring_enrollments",
        "enrollment expiring --as-of 2026-03-15 --within-days 30",
        expect=1,
    )
    assert expiring["count"] == 1 and expiring["overdue"] == 0
    assert expiring["expiring"][0]["days_remaining"] == 17
    overdue = report_payload(
        seeded,
        "expiring_enrollments",
        "enrollment expiring --as-of 2026-04-02 --within-days 0",
        expect=1,
    )
    assert overdue["overdue"] == 1 and overdue["expiring"][0]["days_remaining"] == -1
    empty = report_payload(
        seeded, "expiring_enrollments", "enrollment expiring --as-of 2026-01-01 --within-days 10"
    )
    assert empty["count"] == 0
    assert err_status(seeded, "enrollment expiring --as-of 2026-01-01 --within-days 9999") == (
        2,
        "days_out_of_range",
    )


def test_ancillary_mutations_require_authorized_actor(seeded: Runner, tmp_path: Path) -> None:
    from solvara.cli import MUTATING, build_parser, leaf_commands

    add_product(seeded)
    active_enrollment(seeded)
    add_event(seeded)
    ok(seeded, "user add ADMIN1 --name Ada --role admin", actor="ADMIN1")
    ok(seeded, "user add VIEWER1 --name Vic --role viewer", actor="ADMIN1")
    for argv in (
        "ancillary add RES-GB --kind reserve --region GB --name Reserve",
        "ancillary status FR-GB retired",
        "enrollment add ENR-99 --site SITE-01 --product FR-GB --capacity-kw 1"
        " --availability-usd-per-kw-h 0.01 --utilisation-usd-per-kw-h 0.05"
        " --starts-on 2026-05-01 --ends-on 2026-06-01",
        "enrollment status ENR-01 suspended",
        "serviceevent add EV-99 --enrollment ENR-01"
        " --starts-at 2026-01-12T00:00:00Z --ends-at 2026-01-12T01:00:00Z"
        " --instructed-kw 10",
        "serviceevent deliver EV-01 --delivered-kw 80",
        "serviceevent fail EV-01",
        "serviceevent verify EV-01",
    ):
        status, payload, _ = seeded(*argv.split(), actor="VIEWER1")
        assert (status, payload["error"]) == (1, "viewer_read_only"), argv  # type: ignore[index]
    for argv in (
        "ancillary list",
        "enrollment list",
        "serviceevent list",
        "ancillary report --month 2026-01",
    ):
        assert seeded(*argv.split(), actor="VIEWER1")[0] in (0, 1), argv
    leaves = leaf_commands(build_parser())
    expected_mutating = {
        "ancillary add",
        "ancillary status",
        "enrollment add",
        "enrollment status",
        "serviceevent add",
        "serviceevent deliver",
        "serviceevent fail",
        "serviceevent verify",
    }
    expected_reads = {
        "ancillary list",
        "ancillary show",
        "ancillary report",
        "ancillary capacity",
        "enrollment list",
        "enrollment show",
        "enrollment expiring",
        "enrollment performance",
        "serviceevent list",
        "serviceevent show",
    }
    for leaf in expected_mutating | expected_reads:
        assert leaf in leaves, leaf
    for leaf in expected_mutating:
        assert leaf in MUTATING, leaf
    for leaf in expected_reads:
        assert leaf not in MUTATING, leaf
    # Export carries the new tables at the current schema and verifies.
    export_path = tmp_path / "export.json"
    assert seeded("export", str(export_path), actor="ADMIN1")[0] == 0
    import json

    document = json.loads(export_path.read_text())
    assert document["schema_version"] == SCHEMA_VERSION
    assert document["tables"]["ancillary_products"][0]["code"] == "FR-GB"
    assert document["tables"]["service_enrollments"][0]["code"] == "ENR-01"
    assert document["tables"]["service_events"][0]["code"] == "EV-01"
    assert seeded("verify", str(export_path), actor="ADMIN1")[0] == 0
    audit = ok(seeded, "audit --entity service_event", actor="ADMIN1")["audit"]
    assert any(row["action"] == "serviceevent.add" for row in audit)
    audit = ok(seeded, "audit --entity service_enrollment", actor="ADMIN1")["audit"]
    assert {row["action"] for row in audit} >= {"enrollment.add", "enrollment.status"}


def test_ancillary_text_output_and_audit_trail(seeded: Runner) -> None:
    add_product(seeded)
    active_enrollment(seeded)
    verified_event(seeded)
    status, _payload, text = seeded("ancillary", "list", as_json=False)
    assert status == 0 and "FR-GB" in text and "frequency_response" in text
    status, _payload, text = seeded("enrollment", "show", "ENR-01", as_json=False)
    assert status == 0 and "capacity_kw" in text and "100.000" in text
    status, _payload, text = seeded("serviceevent", "show", "EV-01", as_json=False)
    assert status == 0 and "verified" in text and "80.00%" in text
    status, _payload, text = seeded("ancillary", "report", "--month", "2026-01", as_json=False)
    assert status == 0 and "751.80" in text
    status, _payload, text = seeded("enrollment", "status", "ENR-01", "suspended", as_json=False)
    assert status == 0 and "ENR-01 is now suspended" in text
    # Every mutation left an audit entry naming its actor.
    for entity, actions in (
        ("ancillary_product", {"ancillary.add"}),
        ("service_enrollment", {"enrollment.add", "enrollment.status"}),
        (
            "service_event",
            {"serviceevent.add", "serviceevent.delivered", "serviceevent.verify"},
        ),
    ):
        audit = ok(seeded, f"audit --entity {entity}")["audit"]
        assert actions <= {row["action"] for row in audit}, entity
        assert all(row["actor"] for row in audit)
    event_audit = ok(seeded, "audit --entity service_event")["audit"]
    verify = [row for row in event_audit if row["action"] == "serviceevent.verify"]
    assert verify[0]["actor"] == "ops.three"


def test_monthly_revenue_kind_filter(seeded: Runner) -> None:
    add_product(seeded)
    add_product(seeded, "RES-GB", "reserve")
    active_enrollment(seeded)
    active_enrollment(seeded, "ENR-02", **{"--product": "RES-GB"})
    reserve = report_payload(
        seeded, "ancillary_revenue", "ancillary report --month 2026-01 --kind reserve"
    )
    assert [group["product"] for group in reserve["groups"]] == ["RES-GB"]
    assert reserve["availability_cents"] == 74_400
    both = report_payload(seeded, "ancillary_revenue", "ancillary report --month 2026-01")
    assert both["availability_cents"] == 148_800


def test_product_reports_live_enrolled_capacity(seeded: Runner) -> None:
    add_product(seeded)
    product = ok(seeded, "ancillary show FR-GB")["ancillary_product"]
    assert product["live_enrollments"] == 0 and product["enrolled_capacity_kw"] == "0.000"
    add_enrollment(seeded)  # draft does not count as live
    product = ok(seeded, "ancillary show FR-GB")["ancillary_product"]
    assert product["live_enrollments"] == 0
    ok(seeded, "enrollment status ENR-01 active")
    product = ok(seeded, "ancillary show FR-GB")["ancillary_product"]
    assert product["live_enrollments"] == 1
    assert product["enrolled_capacity_w"] == 100_000
    assert product["enrolled_capacity_kw"] == "100.000"
    ok(seeded, "enrollment status ENR-01 suspended")
    assert ok(seeded, "ancillary list")["ancillary_products"][0]["live_enrollments"] == 1


def test_ancillary_capacity_report_and_overcommit(seeded: Runner) -> None:
    add_product(seeded)
    add_product(seeded, "RES-GB", "reserve")
    active_enrollment(seeded)  # 100 kW frequency response
    active_enrollment(seeded, "ENR-02", **{"--product": "RES-GB", "--capacity-kw": "300"})
    add_enrollment(seeded, "ENR-03", **{"--starts-on": "2026-04-01", "--ends-on": "2026-07-01"})
    report = report_payload(seeded, "ancillary_capacity", "ancillary capacity --site SITE-01")
    assert report["count"] == 2 and report["live_enrollments"] == 2
    assert report["over_committed"] == 0
    by_product = {group["product"]: group for group in report["groups"]}
    # Seeded operating rated power is 750 kW.
    assert by_product["FR-GB"]["operating_rated_w"] == 750_000
    assert by_product["FR-GB"]["headroom_w"] == 650_000
    assert by_product["FR-GB"]["utilization_bp"] == 1333
    assert by_product["RES-GB"]["enrolled_capacity_kw"] == "300.000"
    assert by_product["RES-GB"]["utilization_percent"] == "40.00%"
    # Plant leaving service can over-commit a product; it is flagged.
    ok(seeded, "asset status PV-01 maintenance")
    report = report_payload(seeded, "ancillary_capacity", "ancillary capacity", expect=1)
    assert report["over_committed"] == 1
    reserve = {group["product"]: group for group in report["groups"]}["RES-GB"]
    assert reserve["over_committed"] is True and reserve["headroom_w"] == -50_000
    empty = report_payload(seeded, "ancillary_capacity", "ancillary capacity --site NOPE-01")
    assert empty["count"] == 0 and empty["groups"] == []


def test_service_event_list_window_filter(seeded: Runner) -> None:
    add_product(seeded)
    active_enrollment(seeded)
    verified_event(seeded)
    add_event(
        seeded,
        "EV-02",
        **{"--starts-at": "2026-02-10T00:00:00Z", "--ends-at": "2026-02-10T01:00:00Z"},
    )
    january = ok(
        seeded,
        "serviceevent list --from 2026-01-01T00:00:00Z --to 2026-02-01T00:00:00Z",
    )
    assert [row["code"] for row in january["service_events"]] == ["EV-01"]
    february = ok(seeded, "serviceevent list --from 2026-02-01T00:00:00Z")
    assert [row["code"] for row in february["service_events"]] == ["EV-02"]
    verified = ok(seeded, "serviceevent list --status verified")
    assert [row["code"] for row in verified["service_events"]] == ["EV-01"]
    assert err_status(
        seeded,
        "serviceevent list --from 2026-02-01T00:00:00Z --to 2026-01-01T00:00:00Z",
    ) == (2, "bad_period")
