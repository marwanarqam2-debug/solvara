"""Peer-to-peer communities, members, meters, pricing and orders."""

from __future__ import annotations

from solvara.schema import SCHEMA_VERSION
from tests.conftest import (
    Runner,
    assert_cli_surface,
    err,
    err_status,
    ok,
    p2p_active_community,
    p2p_active_member,
    p2p_add_bid,
    p2p_add_member,
    p2p_add_offer,
)


def _market(seeded: Runner) -> None:
    p2p_active_community(seeded)
    p2p_active_member(seeded, "MEM-01")
    p2p_active_member(seeded, "MEM-02")


def test_community_band_fee_and_retirement(seeded: Runner) -> None:
    assert SCHEMA_VERSION == 75
    assert SCHEMA_VERSION == 75
    assert SCHEMA_VERSION == 75
    assert SCHEMA_VERSION == 75
    assert (
        err(
            seeded,
            "p2pcommunity add COM-X --site SITE-01 --name Bad --pricing-model midpoint"
            " --floor-price-usd-per-kwh 0.30 --ceiling-price-usd-per-kwh 0.05"
            " --platform-fee-percent 2 --max-members 10",
        )
        == "price_band_inverted"
    )
    assert (
        err(
            seeded,
            "p2pcommunity add COM-X --site SITE-01 --name Bad --pricing-model midpoint"
            " --floor-price-usd-per-kwh 0.05 --ceiling-price-usd-per-kwh 0.30"
            " --platform-fee-percent 25 --max-members 10",
        )
        == "fee_out_of_range"
    )
    community = p2p_active_community(seeded)
    assert community["opened_on"] == "2026-01-01"
    assert community["floor_price_usd_per_kwh"] == "0.05"
    assert community["member_headroom"] == 10
    p2p_add_member(seeded, "MEM-01")
    assert err_status(seeded, "p2pcommunity status COM-01 retired")[1] == ("community_members_live")
    listed = ok(seeded, "p2pcommunity list --status active")["p2p_communities"]
    assert [c["code"] for c in listed] == ["COM-01"]


def test_member_cap_names_roles_and_meters(seeded: Runner) -> None:
    p2p_active_community(seeded, **{"--max-members": "2"})
    p2p_add_member(seeded, "MEM-01")
    # Same display name in one community is refused while live.
    assert (
        err(
            seeded,
            "p2pmember add MEM-02 --community COM-01 --name MemberMEM-01"
            " --kind household --role prosumer --credit-limit-usd 10",
        )
        == "duplicate_member_name"
    )
    # Producer-only members carry no buying credit.
    assert (
        err(
            seeded,
            "p2pmember add MEM-02 --community COM-01 --name Producer"
            " --kind business --role producer --credit-limit-usd 10",
        )
        == "producer_credit_limit"
    )
    p2p_add_member(seeded, "MEM-02", role="consumer")
    assert (
        err(
            seeded,
            "p2pmember add MEM-03 --community COM-01 --name Third"
            " --kind household --role prosumer --credit-limit-usd 10",
        )
        == "community_full"
    )
    ok(seeded, "p2pmember status MEM-02 active --on 2026-01-02")
    # A consumer cannot register an export meter.
    assert (
        err(
            seeded,
            "p2pmeter add MTR-X --member MEM-02 --name Exporter"
            " --direction export --capacity-kw 5",
        )
        == "meter_role_mismatch"
    )
    ok(
        seeded,
        "p2pmeter add MTR-02 --member MEM-02 --name Importer" " --direction import --capacity-kw 5",
    )
    ok(seeded, "p2pmeter status MTR-02 active")
    ok(
        seeded,
        "p2pmeter add MTR-03 --member MEM-02 --name Second"
        " --direction bidirectional --capacity-kw 5",
    )
    # Bidirectional would double-cover the import direction.
    assert err_status(seeded, "p2pmeter status MTR-03 active")[1] == "meter_direction_covered"


def test_reference_price_confirmation_and_deviation(seeded: Runner) -> None:
    _market(seeded)
    assert (
        err(
            seeded,
            "p2pprice add PRC-X --community COM-01 --effective-on 2026-01-15"
            " --reference-price-usd-per-kwh 0.40 --source GridTariff",
        )
        == "reference_outside_band"
    )
    ok(
        seeded,
        "p2pprice add PRC-01 --community COM-01 --effective-on 2026-01-15"
        " --reference-price-usd-per-kwh 0.10 --source GridTariff",
    )
    # Confirmation is second-person and not before the effective day.
    assert (
        err_status(seeded, "p2pprice status PRC-01 confirmed --on 2026-01-15")[1]
        == "segregation_of_duties"
    )
    assert (
        err_status(seeded, "p2pprice status PRC-01 confirmed --on 2026-01-14", actor="qa.lead")[1]
        == "confirmed_before_period"
    )
    price = ok(seeded, "p2pprice status PRC-01 confirmed --on 2026-01-15", actor="qa.lead")[
        "p2p_price_record"
    ]
    assert price["band_position_bp"] == 2000
    assert price["within_band"] is True
    ok(
        seeded,
        "p2pprice add PRC-02 --community COM-01 --effective-on 2026-01-15"
        " --reference-price-usd-per-kwh 0.11 --source Index",
    )
    assert (
        err_status(seeded, "p2pprice status PRC-02 confirmed --on 2026-01-16", actor="qa.lead")[1]
        == "reference_day_taken"
    )
    offer = p2p_add_offer(seeded)
    assert offer["reference_price_micro"] == 10_000_000
    assert offer["deviation_bp"] == 2000  # 12c against a 10c reference


def test_order_open_checks(seeded: Runner) -> None:
    _market(seeded)
    # Price outside the community band is refused at registration.
    assert (
        err(
            seeded,
            "p2poffer add OFF-X --member MEM-01 --delivery-on 2026-02-01"
            " --start-hour 10 --end-hour 14 --quantity-kwh 10"
            " --min-quantity-kwh 1 --price-usd-per-kwh 0.40",
        )
        == "price_outside_band"
    )
    # Window and minimum-quantity shape.
    assert (
        err(
            seeded,
            "p2poffer add OFF-X --member MEM-01 --delivery-on 2026-02-01"
            " --start-hour 14 --end-hour 10 --quantity-kwh 10"
            " --min-quantity-kwh 1 --price-usd-per-kwh 0.12",
        )
        == "window_inverted"
    )
    assert (
        err(
            seeded,
            "p2poffer add OFF-X --member MEM-01 --delivery-on 2026-02-01"
            " --start-hour 10 --end-hour 14 --quantity-kwh 10"
            " --min-quantity-kwh 11 --price-usd-per-kwh 0.12",
        )
        == "min_quantity_exceeds_quantity"
    )
    # 30 kWh in four hours exceeds a 5 kW meter; refused whole on open.
    p2p_add_offer(seeded, "OFF-BIG", **{"--quantity-kwh": "30"})
    assert err_status(seeded, "p2poffer status OFF-BIG open --on 2026-01-20")[1] == (
        "quantity_exceeds_meter_capacity"
    )
    # Opening after the delivery day is refused.
    p2p_add_offer(seeded)
    assert err_status(seeded, "p2poffer status OFF-01 open --on 2026-02-02")[1] == (
        "delivery_day_passed"
    )
    opened = ok(seeded, "p2poffer status OFF-01 open --on 2026-01-20")["p2p_offer"]
    assert opened["remaining_wh"] == 10_000
    assert opened["value_cents"] == 120
    # The backing meter cannot leave service under an open order.
    assert err_status(seeded, "p2pmeter status MTR-MEM-01 maintenance")[1] == ("meter_orders_open")
    # Nor can the member leave.
    assert err_status(seeded, "p2pmember status MEM-01 left")[1] == "member_orders_live"
    # Expiry only once the delivery day arrives.
    assert err_status(seeded, "p2poffer status OFF-01 expired --on 2026-01-31")[1] == ("not_ended")
    expired = ok(seeded, "p2poffer status OFF-01 expired --on 2026-02-01")["p2p_offer"]
    assert expired["remaining_wh"] == 0


def test_bid_credit_limit_and_role(seeded: Runner) -> None:
    p2p_active_community(seeded)
    p2p_active_member(seeded, "MEM-01", role="producer", credit="0", direction="export")
    p2p_active_member(seeded, "MEM-02", role="consumer", credit="1", direction="import")
    # Producer cannot bid, consumer cannot offer.
    assert (
        err(
            seeded,
            "p2pbid add BID-X --member MEM-01 --delivery-on 2026-02-01"
            " --start-hour 10 --end-hour 14 --quantity-kwh 1"
            " --min-quantity-kwh 1 --price-usd-per-kwh 0.16",
        )
        == "order_role_mismatch"
    )
    assert (
        err(
            seeded,
            "p2poffer add OFF-X --member MEM-02 --delivery-on 2026-02-01"
            " --start-hour 10 --end-hour 14 --quantity-kwh 1"
            " --min-quantity-kwh 1 --price-usd-per-kwh 0.12",
        )
        == "order_role_mismatch"
    )
    # 10 kWh at 16c is 160c of exposure against a 100c limit.
    p2p_add_bid(seeded)
    assert err_status(seeded, "p2pbid status BID-01 open --on 2026-01-20")[1] == (
        "credit_limit_exceeded"
    )
    small = p2p_add_bid(seeded, "BID-02", **{"--quantity-kwh": "5"})
    assert small["value_cents"] == 80
    ok(seeded, "p2pbid status BID-02 open --on 2026-01-20")
    # A second open bid stacks exposure over the limit.
    p2p_add_bid(seeded, "BID-03", **{"--quantity-kwh": "5"})
    assert err_status(seeded, "p2pbid status BID-03 open --on 2026-01-20")[1] == (
        "credit_limit_exceeded"
    )


def test_p2p_cli_surface() -> None:
    assert_cli_surface(
        {
            "p2pcommunity add",
            "p2pcommunity status",
            "p2pmember add",
            "p2pmember status",
            "p2pmeter add",
            "p2pmeter status",
            "p2pprice add",
            "p2pprice status",
            "p2poffer add",
            "p2poffer status",
            "p2pbid add",
            "p2pbid status",
            "p2ptrade match",
            "p2ptrade status",
            "p2psettlement add",
            "p2psettlement status",
            "p2pdispute add",
            "p2pdispute status",
        },
        {
            "p2pcommunity list",
            "p2pcommunity show",
            "p2pcommunity report",
            "p2pmember list",
            "p2pmember show",
            "p2pmember statement",
            "p2pmeter list",
            "p2pmeter show",
            "p2pprice list",
            "p2pprice show",
            "p2poffer list",
            "p2poffer show",
            "p2pbid list",
            "p2pbid show",
            "p2ptrade list",
            "p2ptrade show",
            "p2psettlement list",
            "p2psettlement show",
            "p2pdispute list",
            "p2pdispute show",
        },
    )
