"""Blackstart sequence guard tests, split from test_blackstart."""

from __future__ import annotations

from tests.conftest import Runner, add_second_site, err, ok
from tests.test_blackstart import _step, add_sequence, add_zone, approved_sequence, islandable_zone


def test_sequence_add_guards(seeded: Runner) -> None:
    islandable_zone(seeded)
    assert (
        err(
            seeded,
            "sequence add SEQ-01 --site SITE-01 --name ColdStart"
            " --trigger-kind total_blackout --target-minutes 0",
        )
        == "target_duration_out_of_range"
    )
    add_second_site(seeded)
    assert (
        err(
            seeded,
            "sequence add SEQ-01 --site SITE-02 --zone ZONE-01 --name ColdStart"
            " --trigger-kind total_blackout --target-minutes 120",
        )
        == "zone_site_mismatch"
    )
    # A sequence need not name a zone at all.
    sequence = ok(
        seeded,
        "sequence add SEQ-01 --site SITE-01 --name ColdStart"
        " --trigger-kind total_blackout --target-minutes 120",
    )["restoration_sequence"]
    assert sequence["zone"] is None and sequence["status"] == "draft"


def test_sequence_approval_content_gates(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_sequence(seeded)
    _step(seeded, "ST-01", 1, "switching")
    _step(seeded, "ST-02", 2, "pickup_load", "--load-tier 1")
    assert (
        err(seeded, "sequence status SEQ-01 approved", actor="second.lead")
        == "sequence_without_unit_start"
    )


def test_sequence_approval_no_pickup(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_sequence(seeded)
    _step(seeded, "ST-01", 1, "start_unit", "--unit BS-01")
    _step(seeded, "ST-02", 2, "switching")
    assert (
        err(seeded, "sequence status SEQ-01 approved", actor="second.lead")
        == "sequence_without_load_pickup"
    )


def test_sequence_approval_pickup_before_start(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_sequence(seeded)
    _step(seeded, "ST-01", 1, "pickup_load", "--load-tier 1")
    _step(seeded, "ST-02", 2, "start_unit", "--unit BS-01")
    assert (
        err(seeded, "sequence status SEQ-01 approved", actor="second.lead")
        == "sequence_pickup_before_start"
    )


def test_sequence_approval_retired_unit_step(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_sequence(seeded)
    _step(seeded, "ST-01", 1, "start_unit", "--unit BS-01")
    _step(seeded, "ST-02", 2, "pickup_load", "--load-tier 1")
    ok(seeded, "crankpath status CP-01 retired")
    ok(seeded, "blackstart status BS-01 retired")
    assert err(seeded, "sequence status SEQ-01 approved", actor="second.lead") == "unit_retired"


def test_sequence_approval_retired_zone_step(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_sequence(seeded, **{"--zone": ""})
    _step(seeded, "ST-01", 1, "start_unit", "--unit BS-01 --zone ZONE-01")
    _step(seeded, "ST-02", 2, "pickup_load", "--load-tier 1")
    ok(seeded, "islandzone status ZONE-01 retired")
    assert err(seeded, "sequence status SEQ-01 approved", actor="second.lead") == "zone_retired"


def test_step_add_guards(seeded: Runner) -> None:
    islandable_zone(seeded)
    add_sequence(seeded)
    base = "seqstep add ST-01 --sequence SEQ-01"
    assert err(seeded, f"{base} --order 0 --action-kind verify --estimated-minutes 5") == (
        "step_order_out_of_range"
    )
    assert err(seeded, f"{base} --order 1 --action-kind verify --estimated-minutes 0") == (
        "estimated_minutes_out_of_range"
    )
    assert (
        err(
            seeded,
            f"{base} --order 1 --action-kind verify --estimated-minutes 5 --load-tier 1",
        )
        == "step_tier_not_applicable"
    )
    add_second_site(seeded)
    add_zone(seeded, "ZONE-02", **{"--site": "SITE-02", "--name": "South"})
    assert (
        err(
            seeded,
            f"{base} --order 1 --action-kind verify --estimated-minutes 5 --zone ZONE-02",
        )
        == "zone_site_mismatch"
    )
    step = ok(
        seeded,
        f"{base} --order 1 --action-kind verify --estimated-minutes 5 --zone ZONE-01",
    )["restoration_step"]
    assert step["zone"] == "ZONE-01"


def test_sequence_completion_before_start_time(seeded: Runner) -> None:
    approved_sequence(seeded)
    ok(seeded, "sequence status SEQ-01 active --at 2026-02-01T00:00:00Z")
    for code in ("ST-01", "ST-02", "ST-03"):
        ok(seeded, f"seqstep status {code} in_progress")
        ok(seeded, f"seqstep status {code} done --at 2026-02-01T00:10:00Z")
    assert err(seeded, "sequence status SEQ-01 completed --at 2026-02-01T00:00:00Z") == "bad_period"
