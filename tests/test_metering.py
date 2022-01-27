from tests.conftest import Runner


def _meters(run: Runner) -> None:
    assert (
        run(
            "meter",
            "add",
            "M-GEN-01",
            "--site",
            "SITE-01",
            "--kind",
            "generation",
            "--asset",
            "PV-01",
        )[0]
        == 0
    )
    assert run("meter", "add", "M-EXP-01", "--site", "SITE-01", "--kind", "export")[0] == 0


def test_reading_deltas_and_energy_window(seeded: Runner) -> None:
    _meters(seeded)
    seeded("reading", "add", "M-GEN-01", "--at", "2026-01-01T00:00:00Z", "--cumulative-kwh", "1000")
    status, payload, _ = seeded(
        "reading", "add", "M-GEN-01", "--at", "2026-01-02T00:00:00Z", "--cumulative-kwh", "3400"
    )
    assert status == 0
    assert payload["reading"]["delta_wh"] == 2_400_000  # type: ignore[index]
    seeded("reading", "add", "M-GEN-01", "--at", "2026-01-03T00:00:00Z", "--cumulative-kwh", "5800")
    status, payload, _ = seeded(
        "energy",
        "--site",
        "SITE-01",
        "--kind",
        "generation",
        "--from",
        "2026-01-01T00:00:00Z",
        "--to",
        "2026-01-04T00:00:00Z",
    )
    assert status == 0
    energy = payload["energy"]  # type: ignore[index]
    assert energy["energy_wh"] == 4_800_000
    assert energy["intervals"] == 2
    assert energy["partial"] is False


def test_partial_window_is_negative_answer(seeded: Runner) -> None:
    _meters(seeded)
    seeded("reading", "add", "M-GEN-01", "--at", "2025-12-31T00:00:00Z", "--cumulative-kwh", "1000")
    seeded(
        "reading",
        "add",
        "M-GEN-01",
        "--at",
        "2026-01-02T00:00:00Z",
        "--cumulative-kwh",
        "3400",
        "--quality",
        "estimated",
    )
    status, payload, _ = seeded(
        "energy",
        "--site",
        "SITE-01",
        "--kind",
        "generation",
        "--from",
        "2026-01-01T00:00:00Z",
        "--to",
        "2026-01-03T00:00:00Z",
    )
    assert status == 1
    assert payload["energy"]["partial"] is True  # type: ignore[index]


def test_counter_backwards_and_reset(seeded: Runner) -> None:
    _meters(seeded)
    seeded("reading", "add", "M-GEN-01", "--at", "2026-01-01T00:00:00Z", "--cumulative-kwh", "1000")
    status, payload, _ = seeded(
        "reading", "add", "M-GEN-01", "--at", "2026-01-02T00:00:00Z", "--cumulative-kwh", "10"
    )
    assert status == 1
    assert payload["error"] == "counter_backwards"  # type: ignore[index]
    status, payload, _ = seeded(
        "reading",
        "add",
        "M-GEN-01",
        "--at",
        "2026-01-02T00:00:00Z",
        "--cumulative-kwh",
        "10",
        "--reset",
    )
    assert status == 2
    assert payload["error"] == "note_required"  # type: ignore[index]
    status, payload, _ = seeded(
        "reading",
        "add",
        "M-GEN-01",
        "--at",
        "2026-01-02T00:00:00Z",
        "--cumulative-kwh",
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
    seeded("reading", "add", "M-EXP-01", "--at", "2026-01-01T00:00:00Z", "--cumulative-kwh", "5")
    status, payload, _ = seeded(
        "reading", "add", "M-EXP-01", "--at", "2026-01-01T00:00:00Z", "--cumulative-kwh", "6"
    )
    assert status == 1
    assert payload["error"] == "duplicate_reading"  # type: ignore[index]
    assert seeded("meter", "retire", "M-EXP-01")[0] == 0
    status, payload, _ = seeded(
        "reading", "add", "M-EXP-01", "--at", "2026-01-02T00:00:00Z", "--cumulative-kwh", "7"
    )
    assert status == 1
    assert payload["error"] == "meter_retired"  # type: ignore[index]
    status, payload, _ = seeded("meter", "retire", "M-EXP-01")
    assert payload["error"] == "already_in_status"  # type: ignore[index]


def test_meter_attachment_rules(seeded: Runner) -> None:
    status, payload, _ = seeded("meter", "add", "M-01", "--site", "SITE-01", "--kind", "generation")
    assert status == 2
    assert payload["error"] == "asset_required"  # type: ignore[index]
    status, payload, _ = seeded(
        "meter", "add", "M-01", "--site", "SITE-01", "--kind", "export", "--asset", "PV-01"
    )
    assert payload["error"] == "asset_not_applicable"  # type: ignore[index]
    status, payload, _ = seeded(
        "meter", "add", "M-01", "--site", "SITE-01", "--kind", "charge", "--asset", "PV-01"
    )
    assert payload["error"] == "asset_kind_mismatch"  # type: ignore[index]
    assert (
        seeded(
            "meter",
            "add",
            "M-CHG-01",
            "--site",
            "SITE-01",
            "--kind",
            "charge",
            "--asset",
            "BAT-01",
            "--multiplier",
            "10",
        )[0]
        == 0
    )
    status, payload, _ = seeded("meter", "list", "--kind", "charge")
    assert payload["meters"][0]["multiplier"] == 10  # type: ignore[index]
    status, payload, _ = seeded("meter", "show", "NOPE-01")
    assert payload["error"] == "meter_not_found"  # type: ignore[index]


def test_multiplier_applies_to_deltas(seeded: Runner) -> None:
    seeded(
        "meter",
        "add",
        "M-CHG-01",
        "--site",
        "SITE-01",
        "--kind",
        "charge",
        "--asset",
        "BAT-01",
        "--multiplier",
        "10",
    )
    seeded("reading", "add", "M-CHG-01", "--at", "2026-01-01T00:00:00Z", "--cumulative-kwh", "100")
    status, payload, _ = seeded(
        "reading", "add", "M-CHG-01", "--at", "2026-01-02T00:00:00Z", "--cumulative-kwh", "110"
    )
    assert payload["reading"]["delta_wh"] == 100_000  # type: ignore[index]
    status, payload, _ = seeded("reading", "list", "M-CHG-01", "--since", "2026-01-02T00:00:00Z")
    assert payload["count"] == 1  # type: ignore[index]
