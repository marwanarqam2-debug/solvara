"""Warranties, claims, environmental reporting, bulk import."""

from pathlib import Path

from tests.conftest import Runner, january_metering
from tests.test_indexation import err, ok


def _warranty(run: Runner) -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        "warranty add WAR-01 --asset PV-01 --provider PanelCo --kind full"
        " --starts-on 2026-01-01 --ends-on 2031-01-01 --claim-limit-usd 1000",
    )["warranty"]


def test_warranty_claim_lifecycle_and_cover(seeded: Runner) -> None:
    _warranty(seeded)
    ok(
        seeded,
        "claim add CLM-01 --warranty WAR-01 --title CrackedPanel" " --claimed-usd 400",
    )
    ok(seeded, "claim submit CLM-01 --on 2026-06-01")
    assert err(seeded, "claim approve CLM-01") == "segregation_of_duties"
    approved = ok(
        seeded,
        "claim approve CLM-01 --approved-usd 350 --note PartialCover",
        actor="finance.lead",
    )["claim"]
    assert approved["approved_cents"] == 35000
    shown = ok(seeded, "warranty show WAR-01 --as-of 2026-06-02")["warranty"]
    assert shown["committed_cents"] == 35000
    assert shown["remaining_cents"] == 65000
    assert shown["in_force"] is True
    ok(seeded, "claim settle CLM-01", actor="finance.lead")
    # Remaining cover is a real budget at submit time.
    ok(
        seeded,
        "claim add CLM-02 --warranty WAR-01 --title BigLoss --claimed-usd 700",
    )
    assert err(seeded, "claim submit CLM-02 --on 2026-06-03") == "exceeds_cover"
    withdrawn = ok(seeded, "claim withdraw CLM-02")["claim"]
    assert withdrawn["status"] == "withdrawn"
    listed = ok(seeded, "claim list --warranty WAR-01")["claims"]
    assert [c["code"] for c in listed] == ["CLM-01", "CLM-02"]
    claim = ok(seeded, "claim show CLM-01")["claim"]
    assert claim["status"] == "settled"


def test_warranty_expiry_and_rejection(seeded: Runner) -> None:
    ok(
        seeded,
        "warranty add WAR-S --asset BAT-01 --provider CellCo --kind parts"
        " --starts-on 2025-01-01 --ends-on 2026-03-01",
    )
    expiring = ok(seeded, "warranty expiring --as-of 2026-01-15 --within-days 90")["expiring"]
    assert [w["code"] for w in expiring["warranties"]] == ["WAR-S"]
    ok(
        seeded,
        "claim add CLM-L --warranty WAR-S --title LateClaim --claimed-usd 10",
    )
    assert err(seeded, "claim submit CLM-L --on 2026-03-05") == "outside_cover"
    ok(seeded, "claim submit CLM-L --on 2026-02-01")
    rejected = ok(seeded, "claim reject CLM-L --note WearAndTear", actor="finance.lead")["claim"]
    assert rejected["status"] == "rejected"
    assert err(seeded, "claim settle CLM-L", actor="finance.lead") == "bad_transition"
    warranties = ok(seeded, "warranty list --as-of 2026-04-01 --asset BAT-01")["warranties"]
    assert warranties[0]["in_force"] is False
    assert warranties[0]["remaining_cents"] is None
    ok(seeded, "warranty void WAR-S")
    assert (
        err(
            seeded,
            "claim add CLM-V --warranty WAR-S --title Void --claimed-usd 1",
        )
        == "warranty_void"
    )
    assert (
        err(
            seeded,
            "warranty add WAR-X --asset PV-01 --provider P --kind full"
            " --starts-on 2026-01-01 --ends-on 2026-01-01",
        )
        == "bad_period"
    )


def test_environment_avoided_and_fleet(seeded: Runner) -> None:
    january_metering(seeded)
    ok(
        seeded,
        "environment factor-add EF-EG --region EG --kg-per-mwh 450"
        " --valid-from 2025-01-01 --source GridOperator2025",
    )
    ok(
        seeded,
        "environment factor-add EF-EG26 --region EG --kg-per-mwh 400"
        " --valid-from 2026-01-01 --source GridOperator2026",
    )
    factors = ok(seeded, "environment factor-list --region EG")["emission_factors"]
    assert [f["code"] for f in factors] == ["EF-EG", "EF-EG26"]
    report = ok(
        seeded,
        "environment avoided --site SITE-01 --region EG"
        " --from 2026-01-01T00:00:00Z --to 2026-02-01T00:00:00Z",
    )["environment"]
    # January export is 2400 kWh = 2.4 MWh at 400 kg/MWh.
    assert report["energy_wh"] == 2_400_000
    assert report["avoided_co2e_kg"] == "960.000"
    assert report["certificates"] == 2
    assert report["certificate_remainder_wh"] == 400_000
    assert report["factor_code"] == "EF-EG26"
    fleet = ok(
        seeded,
        "environment fleet --region EG" " --from 2026-01-01T00:00:00Z --to 2026-02-01T00:00:00Z",
    )["environment"]
    assert fleet["energy_wh"] == 2_400_000
    assert fleet["certificates"] == 2
    assert (
        err(
            seeded,
            "environment avoided --site SITE-01 --region XX"
            " --from 2026-01-01T00:00:00Z --to 2026-02-01T00:00:00Z",
        )
        == "factor_missing"
    )


def test_bulk_readings_partial_failures(seeded: Runner, tmp_path: Path) -> None:
    january_metering(seeded)
    csv_path = tmp_path / "readings.csv"
    csv_path.write_text(
        "meter,at,cumulative_kwh,quality\n"
        "M-EXP-01,2026-02-28T00:00:00Z,5800,actual\n"
        "M-EXP-01,2026-02-28T00:00:00Z,5800,actual\n"
        "M-NOPE,2026-02-28T00:00:00Z,10,actual\n"
        "M-IMP-01,not-a-time,900,actual\n"
        "M-IMP-01,2026-02-28T00:00:00Z,900,actual\n",
        encoding="utf-8",
    )
    status, payload, _ = seeded("bulk-import", "readings", str(csv_path))
    assert status == 1
    result = payload["bulk_import"]  # type: ignore[index]
    assert result["imported"] == 2
    assert result["failed"] == 3
    assert [f["line"] for f in result["failures"]] == [3, 4, 5]
    assert result["partial"] is True
    status, payload, _ = seeded(
        "energy",
        "--site",
        "SITE-01",
        "--kind",
        "export",
        "--from",
        "2026-02-01T00:00:00Z",
        "--to",
        "2026-03-01T00:00:00Z",
    )
    assert status == 1  # interval starts before the window: partial
    assert payload["energy"]["energy_wh"] == 2_400_000  # type: ignore[index]


def test_bulk_samples_and_bad_files(seeded: Runner, tmp_path: Path) -> None:
    ok(
        seeded,
        "channel add CH-01 --asset BAT-01 --kind soc --interval-seconds 300",
    )
    csv_path = tmp_path / "samples.csv"
    csv_path.write_text(
        "channel,at,value\n"
        "CH-01,2026-03-01T10:00:00Z,55.5\n"
        "CH-01,2026-03-01T10:05:00Z,150\n"
        "CH-99,2026-03-01T10:00:00Z,1\n",
        encoding="utf-8",
    )
    status, payload, _ = seeded("bulk-import", "samples", str(csv_path))
    assert status == 1
    result = payload["bulk_import"]  # type: ignore[index]
    assert result["imported"] == 2
    assert result["failed"] == 1
    samples = ok(seeded, "sample list CH-01")["telemetry_samples"]
    assert [s["quality"] for s in samples] == ["good", "suspect"]
    bad = tmp_path / "bad.csv"
    bad.write_text("meter,at\nM-1,2026-01-01T00:00:00Z\n", encoding="utf-8")
    status, payload, _ = seeded("bulk-import", "readings", str(bad))
    assert (status, payload["error"]) == (2, "bad_csv")  # type: ignore[index]
    status, payload, _ = seeded("bulk-import", "readings", str(tmp_path / "nope.csv"))
    assert (status, payload["error"]) == (2, "not_found")  # type: ignore[index]


def test_more_warranty_claim_errors(seeded: Runner) -> None:
    _warranty(seeded)
    ok(
        seeded,
        "claim add CLM-01 --warranty WAR-01 --title Panel --claimed-usd 100",
    )
    assert err(seeded, "claim settle CLM-01") == "bad_transition"
    assert err(seeded, "claim approve CLM-01", actor="finance.lead") == "bad_transition"
    ok(seeded, "claim submit CLM-01 --on 2026-06-01")
    assert err(seeded, "claim submit CLM-01 --on 2026-06-01") == "bad_transition"
    assert (
        err(seeded, "claim approve CLM-01 --approved-usd 101", actor="finance.lead") == "bad_amount"
    )
    ok(seeded, "claim approve CLM-01", actor="finance.lead")
    assert err(seeded, "claim withdraw CLM-01") == "bad_transition"
    assert (
        err(
            seeded,
            "claim add CLM-02 --warranty WAR-01 --title Faulty" " --claimed-usd 5 --fault F-99",
        )
        == "not_found"
    )
    assert err(seeded, "warranty expiring --as-of 2026-01-01 --within-days=-1") == (
        "negative_value"
    )
    by_site = ok(seeded, "warranty list --as-of 2026-06-01 --site SITE-01")["warranties"]
    assert [w["code"] for w in by_site] == ["WAR-01"]
    claims = ok(seeded, "claim list --asset PV-01 --status approved")["claims"]
    assert [c["code"] for c in claims] == ["CLM-01"]


def test_bulk_csv_parsing_edges(seeded: Runner, tmp_path: Path) -> None:
    january_metering(seeded)
    csv_path = tmp_path / "edge.csv"
    csv_path.write_text(
        "meter,at,cumulative_kwh\n" "\n" "M-EXP-01,2026-02-28T00:00:00Z,5800\n",
        encoding="utf-8",
    )
    status, payload, _ = seeded("bulk-import", "readings", str(csv_path))
    assert status == 0
    assert payload["bulk_import"]["imported"] == 1  # type: ignore[index]
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    status, payload, _ = seeded("bulk-import", "readings", str(empty))
    assert (status, payload["error"]) == (2, "bad_csv")  # type: ignore[index]


def test_environment_and_bulk_limits(seeded: Runner, tmp_path: Path) -> None:
    assert (
        err(
            seeded,
            "environment factor-add EF-NEG --region EG --kg-per-mwh=-5" " --valid-from 2026-01-01",
        )
        == "negative_value"
    )
    january_metering(seeded)
    ok(
        seeded,
        "environment factor-add EF-EG --region EG --kg-per-mwh 450" " --valid-from 2025-01-01",
    )
    generation = ok(
        seeded,
        "environment avoided --site SITE-01 --region EG --kind import"
        " --from 2026-01-01T00:00:00Z --to 2026-02-01T00:00:00Z",
    )["environment"]
    assert generation["energy_wh"] == 200_000
    assert generation["avoided_co2e_kg"] == "90.000"
    big = tmp_path / "big.csv"
    rows = ["meter,at,cumulative_kwh"] + [
        f"M-EXP-01,2026-02-{(day % 28) + 1:02d}T00:00:00Z,{4000 + day}" for day in range(10_001)
    ]
    big.write_text("\n".join(rows), encoding="utf-8")
    status, payload, _ = seeded("bulk-import", "readings", str(big))
    assert (status, payload["error"]) == (2, "too_many_rows")  # type: ignore[index]


def test_warranty_unlimited_cover_and_void_twice(seeded: Runner) -> None:
    ok(
        seeded,
        "warranty add WAR-U --asset PV-01 --provider PanelCo"
        " --kind performance --starts-on 2026-01-01 --ends-on 2046-01-01",
    )
    ok(
        seeded,
        "claim add CLM-U --warranty WAR-U --title YieldShortfall" " --claimed-usd 99999",
    )
    submitted = ok(seeded, "claim submit CLM-U --on 2026-06-01")["claim"]
    assert submitted["status"] == "submitted"
    shown = ok(seeded, "warranty show WAR-U --as-of 2026-06-01")["warranty"]
    assert shown["claim_limit_cents"] is None
    assert shown["days_remaining"] > 7000
    ok(seeded, "warranty void WAR-U")
    assert err(seeded, "warranty void WAR-U") == "already_in_status"
