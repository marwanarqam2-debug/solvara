"""Ancillary products, enrollments, service events and revenue."""

from __future__ import annotations

from pathlib import Path

from tests.conftest import Runner, err_status, ok, report_payload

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


def add_enrollment(run: Runner, code: str = "ENR-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "--site": "SITE-01",
        "--product": "FR-GB",
        "--capacity-kw": "100",
        "--availability-usd-per-kw-h": "0.01",
        "--utilisation-usd-per-kw-h": "0.05",
        "--penalty-percent": "50",
        "--starts-on": "2026-01-01",
        "--ends-on": "2026-04-01",
    }
    fields.update(over)
    argv = ["enrollment", "add", code]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    return payload["enrollment"]  # type: ignore[index,return-value]


def enrollment_error(run: Runner, code: str = "ENR-99", **over: str) -> tuple[int, str]:
    fields = {
        "--site": "SITE-01",
        "--product": "FR-GB",
        "--capacity-kw": "100",
        "--availability-usd-per-kw-h": "0.01",
        "--utilisation-usd-per-kw-h": "0.05",
        "--starts-on": "2026-01-01",
        "--ends-on": "2026-04-01",
    }
    fields.update(over)
    argv = ["enrollment", "add", code]
    for flag, value in fields.items():
        argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status in (1, 2), payload
    return status, payload["error"]  # type: ignore[index,return-value]


def active_enrollment(run: Runner, code: str = "ENR-01", **over: str) -> dict:  # type: ignore[type-arg]
    add_enrollment(run, code, **over)
    return ok(run, f"enrollment status {code} active")["enrollment"]


def add_event(run: Runner, code: str = "EV-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "--enrollment": "ENR-01",
        "--starts-at": "2026-01-10T00:00:00Z",
        "--ends-at": "2026-01-10T02:00:00Z",
        "--instructed-kw": "100",
    }
    fields.update(over)
    argv = ["serviceevent", "add", code]
    for flag, value in fields.items():
        argv += [flag, value]
    status, payload, _ = run(*argv)
    assert status == 0, payload
    return payload["service_event"]  # type: ignore[index,return-value]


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
