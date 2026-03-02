"""CSP tower report concerns and text rendering."""

from __future__ import annotations

from tests.conftest import Runner, ok
from tests.test_cspt_ops import active_tower, add_flux, add_tower, seed_tower_plant


def test_report_clean_active_tower(seeded: Runner) -> None:
    tower = active_tower(seeded)
    assert tower["status"] == "active"
    report = ok(seeded, "csptower report --as-of 2026-02-01")["cspt_tower_report"]
    assert report["tower_count"] == 1 and report["active_count"] == 1
    assert report["concern_count"] == 0 and report["has_cspt_concern"] is False
    row = report["towers"][0]
    assert row["tower"] == "TWR-01" and row["concerns"] == []
    assert row["calibrated_bp"] == 5000
    assert row["peak_flux_kw_m2"] == 850
    assert row["flux_expires_on"] == "2026-07-01"
    assert row["stress_next_due_on"] == "2027-01-02"


def test_report_flags_expired_cover_and_unverified(seeded: Runner) -> None:
    active_tower(seeded)
    add_flux(seeded, "FLX-02", on="2026-08-01")  # recorded, unverified
    status, payload, _ = seeded("csptower", "report", "--as-of", "2026-08-02")
    assert status == 1
    report = payload["cspt_tower_report"]  # type: ignore[index]
    assert report["has_cspt_concern"] is True
    concerns = report["towers"][0]["concerns"]
    assert "flux_not_covering" in concerns
    assert "unverified_record" in concerns
    assert report["unverified_record_count"] == 1


def test_report_draft_tower_has_no_concern(seeded: Runner) -> None:
    seed_tower_plant(seeded)
    add_tower(seeded)
    report = ok(seeded, "csptower report --status draft --as-of 2026-02-01")["cspt_tower_report"]
    assert report["tower_count"] == 1 and report["concern_count"] == 0
    assert report["towers"][0]["concern"] is False


def test_report_text_rendering(seeded: Runner) -> None:
    active_tower(seeded)
    status, _payload, text = seeded("csptower", "report", "--as-of", "2026-02-01", as_json=False)
    assert status == 0
    assert "csp towers" in text and "TWR-01" in text
