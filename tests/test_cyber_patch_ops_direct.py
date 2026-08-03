"""Direct tests for the thin ``cyber_patch_ops`` module.

The CLI drives campaigns end to end elsewhere; these pin the
per-device outcome contract itself: patching advances the device
firmware in the same transaction, a failed line may be retried or
skipped with a reason, outcomes refuse outside a running campaign
or for a device the campaign does not carry, and a second patch
of a patched line is refused rather than re-audited.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import assets, cyber, cyber_firmware, cyber_patch, cyber_patch_ops, sites
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.store import Store

ACTOR = "ops.lead"


@pytest.fixture()
def store(db_path: Path) -> Store:
    with Store(db_path) as opened:
        opened.migrate()
        sites.add_site(
            opened,
            ACTOR,
            code="SITE-01",
            name="North Field",
            kind="hybrid",
            grid_limit_w=10_000_000,
        )
        assets.add_asset(
            opened,
            ACTOR,
            code="INV-01",
            site_code="SITE-01",
            kind="inverter",
            name="Inverter",
            rated_power_w=500_000,
        )
        for code in ("DEV-01", "DEV-02", "DEV-03"):
            cyber.add_device(
                opened,
                ACTOR,
                code=code,
                asset_code="INV-01",
                kind="inverter_controller",
                firmware_version="1.9",
                zone="control",
            )
        cyber_firmware.add_firmware(
            opened,
            ACTOR,
            code="FW-01",
            device_kind="inverter_controller",
            version="1.10",
            released_on="2026-01-01",
        )
        yield opened


def _running(store: Store) -> None:
    cyber_patch.add_campaign(
        store,
        ACTOR,
        code="PC-01",
        title="JanuaryPatch",
        device_kind="inverter_controller",
        target_version="1.10",
    )
    cyber_patch.add_campaign_device(store, ACTOR, "PC-01", device_code="DEV-01")
    cyber_patch.add_campaign_device(store, ACTOR, "PC-01", device_code="DEV-02")
    cyber_patch.approve_campaign(store, "security.lead", "PC-01")
    cyber_patch.start_campaign(store, ACTOR, "PC-01")


def test_patch_advances_firmware_and_audits_both(store: Store) -> None:
    _running(store)
    campaign = cyber_patch_ops.patch_device(store, ACTOR, "PC-01", device_code="DEV-01")
    line = next(row for row in campaign["devices"] if row["device"] == "DEV-01")
    assert line["status"] == "patched"
    assert line["from_version"] == "1.9"
    assert line["to_version"] == "1.10"
    assert cyber.get_device(store, "DEV-01")["firmware_version"] == "1.10"
    actions = [
        row["action"]
        for row in store.fetch_all(
            "SELECT action FROM audit_log WHERE action IN"
            " ('patch.device_patch', 'otdevice.firmware') ORDER BY id"
        )
    ]
    assert actions == ["patch.device_patch", "otdevice.firmware"]
    # A second patch of the same line refuses; it does not re-audit.
    with pytest.raises(ConflictError) as raised:
        cyber_patch_ops.patch_device(store, ACTOR, "PC-01", device_code="DEV-01")
    assert raised.value.code == "already_in_status"


def test_fail_retry_and_skip_with_reason(store: Store) -> None:
    _running(store)
    campaign = cyber_patch_ops.fail_device(
        store, ACTOR, "PC-01", device_code="DEV-01", note="Timeout"
    )
    assert campaign["counts"]["failed"] == 1
    # Failing again without a new reason is a no-op refusal...
    with pytest.raises(ConflictError) as raised:
        cyber_patch_ops.fail_device(store, ACTOR, "PC-01", device_code="DEV-01")
    assert raised.value.code == "already_in_status"
    # ...but the failed line may still be patched on retry.
    campaign = cyber_patch_ops.patch_device(store, ACTOR, "PC-01", device_code="DEV-01")
    assert campaign["counts"]["patched"] == 1
    # Skipping needs a reason, and keeps it on the line.
    with pytest.raises(ValidationError) as no_reason:
        cyber_patch_ops.skip_device(store, ACTOR, "PC-01", device_code="DEV-02")
    assert no_reason.value.code == "note_required"
    campaign = cyber_patch_ops.skip_device(
        store, ACTOR, "PC-01", device_code="DEV-02", note="Awaiting outage window"
    )
    line = next(row for row in campaign["devices"] if row["device"] == "DEV-02")
    assert line["status"] == "skipped"
    assert line["note"] == "Awaiting outage window"
    assert cyber.get_device(store, "DEV-02")["firmware_version"] == "1.9"


def test_outcomes_refuse_outside_running_campaign(store: Store) -> None:
    cyber_patch.add_campaign(
        store,
        ACTOR,
        code="PC-01",
        title="JanuaryPatch",
        device_kind="inverter_controller",
        target_version="1.10",
    )
    cyber_patch.add_campaign_device(store, ACTOR, "PC-01", device_code="DEV-01")
    with pytest.raises(ConflictError) as draft:
        cyber_patch_ops.patch_device(store, ACTOR, "PC-01", device_code="DEV-01")
    assert draft.value.code == "bad_transition"
    cyber_patch.approve_campaign(store, "security.lead", "PC-01")
    cyber_patch.start_campaign(store, ACTOR, "PC-01")
    # DEV-03 exists but was never enrolled in this campaign.
    with pytest.raises(ValidationError) as outsider:
        cyber_patch_ops.patch_device(store, ACTOR, "PC-01", device_code="DEV-03")
    assert outsider.value.code == "not_in_campaign"
    with pytest.raises(NotFoundError) as unknown:
        cyber_patch_ops.fail_device(store, ACTOR, "PC-01", device_code="DEV-99")
    assert unknown.value.code == "ot_device_not_found"


def test_fail_again_with_new_reason_and_skip_from_failed(store: Store) -> None:
    _running(store)
    cyber_patch_ops.fail_device(store, ACTOR, "PC-01", device_code="DEV-01", note="Timeout")
    campaign = cyber_patch_ops.fail_device(
        store, ACTOR, "PC-01", device_code="DEV-01", note="Still unreachable"
    )
    line = next(row for row in campaign["devices"] if row["device"] == "DEV-01")
    assert line["status"] == "failed"
    assert line["note"] == "Still unreachable"
    campaign = cyber_patch_ops.skip_device(
        store, ACTOR, "PC-01", device_code="DEV-01", note="Decommissioning instead"
    )
    assert campaign["counts"]["skipped"] == 1
    assert campaign["coverage_bp"] == 0


def test_patch_refuses_retired_device(store: Store) -> None:
    _running(store)
    cyber.set_device_status(store, ACTOR, "DEV-01", "retired")
    with pytest.raises(ConflictError) as raised:
        cyber_patch_ops.patch_device(store, ACTOR, "PC-01", device_code="DEV-01")
    assert raised.value.code == "device_retired"
    # The line stays pending: the refusal wrote nothing.
    campaign = cyber_patch.get_campaign(store, "PC-01")
    line = next(row for row in campaign["devices"] if row["device"] == "DEV-01")
    assert line["status"] == "pending"
    assert cyber.get_device(store, "DEV-01")["firmware_version"] == "1.9"
