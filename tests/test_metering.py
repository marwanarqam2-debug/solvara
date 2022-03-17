"""Meters and readings through shared CLI builders.

Each test states only what varies: counter values, quality, reset
flags, and the expected delta or error.
"""

from tests.conftest import Runner


def _meter(run: Runner, code: str, kind: str, *extra: str):
    return run("meter", "add", code, "--site", "SITE-01", "--kind", kind, *extra)


def _meters(run: Runner) -> None:
    assert _meter(run, "M-GEN-01", "generation", "--asset", "PV-01")[0] == 0
    assert _meter(run, "M-EXP-01", "export")[0] == 0


def _reading(run: Runner, meter: str, at: str, kwh: str, *extra: str):
    return run("reading", "add", meter, "--at", at, "--cumulative-kwh", kwh, *extra)


def _energy(run: Runner, starts: str, ends: str, kind: str = "generation"):
    return run("energy", "--site", "SITE-01", "--kind", kind, "--from", starts, "--to", ends)


def test_reading_deltas_and_energy_window(seeded: Runner) -> None:
    _meters(seeded)
    assert _reading(seeded, "M-GEN-01", "2026-01-01T00:00:00Z", "1000")[0] == 0
    status, payload, _ = _reading(seeded, "M-GEN-01", "2026-01-02T00:00:00Z", "3400")
    assert status == 0
    assert payload["reading"]["delta_wh"] == 2_400_000  # type: ignore[index]
    assert _reading(seeded, "M-GEN-01", "2026-01-03T00:00:00Z", "5800")[0] == 0
    status, payload, _ = _energy(seeded, "2026-01-01T00:00:00Z", "2026-01-04T00:00:00Z")
    assert status == 0
    energy = payload["energy"]  # type: ignore[index]
    assert energy["energy_wh"] == 4_800_000
    assert energy["intervals"] == 2
    assert energy["partial"] is False


def test_partial_window_is_negative_answer(seeded: Runner) -> None:
    _meters(seeded)
    assert _reading(seeded, "M-GEN-01", "2025-12-31T00:00:00Z", "1000")[0] == 0
    estimated = _reading(
        seeded, "M-GEN-01", "2026-01-02T00:00:00Z", "3400", "--quality", "estimated"
    )
    assert estimated[0] == 0
    status, payload, _ = _energy(seeded, "2026-01-01T00:00:00Z", "2026-01-03T00:00:00Z")
    assert status == 1
    assert payload["energy"]["partial"] is True  # type: ignore[index]


def test_counter_backwards_and_reset(seeded: Runner) -> None:
    _meters(seeded)
    assert _reading(seeded, "M-GEN-01", "2026-01-01T00:00:00Z", "1000")[0] == 0
    status, payload, _ = _reading(seeded, "M-GEN-01", "2026-01-02T00:00:00Z", "10")
    assert status == 1
    assert payload["error"] == "counter_backwards"  # type: ignore[index]
    status, payload, _ = _reading(seeded, "M-GEN-01", "2026-01-02T00:00:00Z", "10", "--reset")
    assert status == 2
    assert payload["error"] == "note_required"  # type: ignore[index]
    status, payload, _ = _reading(
        seeded,
        "M-GEN-01",
        "2026-01-02T00:00:00Z",
        "10",
        "--reset",
        "--note",
        "meter replaced",
    )
    assert status == 0
    assert payload["reading"]["delta_wh"] == 10_000  # type: ignore[index]
    assert payload["reading"]["partial"] is True  # type: ignore[index]


def test_duplicate_reading_and_retired_meter(seeded: Runner) -> None:
    _meters(seeded)
    assert _reading(seeded, "M-EXP-01", "2026-01-01T00:00:00Z", "5")[0] == 0
    status, payload, _ = _reading(seeded, "M-EXP-01", "2026-01-01T00:00:00Z", "6")
    assert status == 1
    assert payload["error"] == "duplicate_reading"  # type: ignore[index]
    assert seeded("meter", "retire", "M-EXP-01")[0] == 0
    status, payload, _ = _reading(seeded, "M-EXP-01", "2026-01-02T00:00:00Z", "7")
    assert status == 1
    assert payload["error"] == "meter_retired"  # type: ignore[index]
    status, payload, _ = seeded("meter", "retire", "M-EXP-01")
    assert payload["error"] == "already_in_status"  # type: ignore[index]


def test_meter_attachment_rules(seeded: Runner) -> None:
    cases = [
        (("generation",), 2, "asset_required"),
        (("export", "--asset", "PV-01"), 2, "asset_not_applicable"),
        (("charge", "--asset", "PV-01"), 1, "asset_kind_mismatch"),
    ]
    for argv, want_status, want_error in cases:
        status, payload, _ = _meter(seeded, "M-01", *argv)
        assert status == want_status, argv
        assert payload["error"] == want_error, argv  # type: ignore[index]
    added = _meter(seeded, "M-CHG-01", "charge", "--asset", "BAT-01", "--multiplier", "10")
    assert added[0] == 0
    status, payload, _ = seeded("meter", "list", "--kind", "charge")
    assert payload["meters"][0]["multiplier"] == 10  # type: ignore[index]
    status, payload, _ = seeded("meter", "show", "NOPE-01")
    assert payload["error"] == "meter_not_found"  # type: ignore[index]


def test_multiplier_applies_to_deltas(seeded: Runner) -> None:
    added = _meter(seeded, "M-CHG-01", "charge", "--asset", "BAT-01", "--multiplier", "10")
    assert added[0] == 0
    assert _reading(seeded, "M-CHG-01", "2026-01-01T00:00:00Z", "100")[0] == 0
    status, payload, _ = _reading(seeded, "M-CHG-01", "2026-01-02T00:00:00Z", "110")
    assert payload["reading"]["delta_wh"] == 100_000  # type: ignore[index]
    status, payload, _ = seeded("reading", "list", "M-CHG-01", "--since", "2026-01-02T00:00:00Z")
    assert payload["count"] == 1  # type: ignore[index]
