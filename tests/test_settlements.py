from tests.conftest import Runner


def _setup(run: Runner) -> None:
    run("meter", "add", "M-EXP-01", "--site", "SITE-01", "--kind", "export")
    run("meter", "add", "M-IMP-01", "--site", "SITE-01", "--kind", "import")
    run(
        "tariff",
        "add",
        "T-EXP-01",
        "--site",
        "SITE-01",
        "--kind",
        "export",
        "--price-usd-per-kwh",
        "0.10",
        "--valid-from",
        "2026-01-01T00:00:00Z",
    )
    run(
        "tariff",
        "add",
        "T-IMP-01",
        "--site",
        "SITE-01",
        "--kind",
        "import",
        "--price-usd-per-kwh",
        "0.20",
        "--valid-from",
        "2026-01-01T00:00:00Z",
    )
    for meter, start, end in (("M-EXP-01", "1000", "3400"), ("M-IMP-01", "500", "700")):
        run("reading", "add", meter, "--at", "2026-01-01T00:00:00Z", "--cumulative-kwh", start)
        run("reading", "add", meter, "--at", "2026-01-31T00:00:00Z", "--cumulative-kwh", end)


def test_settlement_math_and_finalize(seeded: Runner) -> None:
    _setup(seeded)
    status, payload, _ = seeded(
        "settlement",
        "create",
        "SET-2026-01",
        "--site",
        "SITE-01",
        "--from",
        "2026-01-01T00:00:00Z",
        "--to",
        "2026-02-01T00:00:00Z",
    )
    assert status == 0
    item = payload["settlement"]  # type: ignore[index]
    # Export 2400 kWh at 10c = $240.00; import 200 kWh at 20c = $40.00.
    assert item["export_cents"] == 24000
    assert item["import_cents"] == 4000
    assert item["net_cents"] == 20000
    assert item["net_usd"] == "200.00"
    assert len(item["lines"]) == 2
    # Creator cannot finalize (segregation of duties).
    status, payload, _ = seeded("settlement", "finalize", "SET-2026-01")
    assert status == 1
    assert payload["error"] == "segregation_of_duties"  # type: ignore[index]
    status, payload, _ = seeded("settlement", "finalize", "SET-2026-01", actor="finance.lead")
    assert status == 0
    assert payload["settlement"]["status"] == "finalized"  # type: ignore[index]


def test_settlement_overlap_and_void(seeded: Runner) -> None:
    _setup(seeded)
    seeded(
        "settlement",
        "create",
        "SET-01",
        "--site",
        "SITE-01",
        "--from",
        "2026-01-01T00:00:00Z",
        "--to",
        "2026-02-01T00:00:00Z",
    )
    status, payload, _ = seeded(
        "settlement",
        "create",
        "SET-02",
        "--site",
        "SITE-01",
        "--from",
        "2026-01-15T00:00:00Z",
        "--to",
        "2026-02-15T00:00:00Z",
    )
    assert status == 1
    assert payload["error"] == "settlement_overlap"  # type: ignore[index]
    assert seeded("settlement", "void", "SET-01", "--reason", "wrong meter")[0] == 0
    # After voiding, the period is free again.
    assert (
        seeded(
            "settlement",
            "create",
            "SET-02",
            "--site",
            "SITE-01",
            "--from",
            "2026-01-01T00:00:00Z",
            "--to",
            "2026-02-01T00:00:00Z",
        )[0]
        == 0
    )
    status, payload, _ = seeded("settlement", "list", "--site", "SITE-01")
    assert payload["count"] == 2  # type: ignore[index]


def test_tariff_overlap_and_missing(seeded: Runner) -> None:
    _setup(seeded)
    status, payload, _ = seeded(
        "tariff",
        "add",
        "T-EXP-02",
        "--site",
        "SITE-01",
        "--kind",
        "export",
        "--price-usd-per-kwh",
        "0.11",
        "--valid-from",
        "2026-06-01T00:00:00Z",
    )
    assert status == 1
    assert payload["error"] == "tariff_overlap"  # type: ignore[index]
    status, payload, _ = seeded(
        "settlement",
        "create",
        "SET-OLD",
        "--site",
        "SITE-01",
        "--from",
        "2025-01-01T00:00:00Z",
        "--to",
        "2025-02-01T00:00:00Z",
    )
    assert status == 0  # no intervals, nothing to price
    seeded("reading", "add", "M-EXP-01", "--at", "2025-11-01T00:00:00Z", "--cumulative-kwh", "800")
    seeded("reading", "add", "M-EXP-01", "--at", "2025-12-01T00:00:00Z", "--cumulative-kwh", "900")
    status, payload, _ = seeded(
        "settlement",
        "create",
        "SET-OLD-2",
        "--site",
        "SITE-01",
        "--from",
        "2025-11-01T00:00:00Z",
        "--to",
        "2025-12-15T00:00:00Z",
    )
    assert status == 2
    assert payload["error"] == "tariff_missing"  # type: ignore[index]


def test_partial_settlement_needs_acceptance(seeded: Runner) -> None:
    _setup(seeded)
    seeded(
        "reading",
        "add",
        "M-EXP-01",
        "--at",
        "2026-02-28T00:00:00Z",
        "--cumulative-kwh",
        "4000",
        "--quality",
        "estimated",
    )
    status, payload, _ = seeded(
        "settlement",
        "create",
        "SET-FEB",
        "--site",
        "SITE-01",
        "--from",
        "2026-02-01T00:00:00Z",
        "--to",
        "2026-03-01T00:00:00Z",
    )
    assert status == 1  # partial answer
    assert payload["settlement"]["partial"] is True  # type: ignore[index]
    status, payload, _ = seeded("settlement", "finalize", "SET-FEB", actor="finance.lead")
    assert status == 1
    assert payload["error"] == "partial_settlement"  # type: ignore[index]
    status, _, _ = seeded(
        "settlement", "finalize", "SET-FEB", "--accept-partial", actor="finance.lead"
    )
    assert status == 0


def test_curtailment_limit_and_estimate(seeded: Runner) -> None:
    status, payload, _ = seeded(
        "curtailment",
        "add",
        "CUR-01",
        "--site",
        "SITE-01",
        "--starts-at",
        "2026-01-10T10:00:00Z",
        "--ends-at",
        "2026-01-10T14:00:00Z",
        "--limit-kw",
        "250",
        "--reason",
        "grid maintenance",
    )
    assert status == 0
    status, payload, _ = seeded("limit", "--site", "SITE-01", "--at", "2026-01-10T12:00:00Z")
    assert payload["limit"]["effective_limit_w"] == 250_000  # type: ignore[index]
    status, payload, _ = seeded("limit", "--site", "SITE-01", "--at", "2026-01-11T12:00:00Z")
    assert payload["limit"]["effective_limit_w"] == 1_000_000  # type: ignore[index]
    # Operating rated 750 kW, limit 250 kW, 4 hours -> 2000 kWh bound.
    status, payload, _ = seeded("curtailment", "estimate", "CUR-01")
    assert payload["estimate"]["estimated_curtailed_wh"] == 2_000_000  # type: ignore[index]
    assert seeded("curtailment", "cancel", "CUR-01")[0] == 0
    status, payload, _ = seeded("limit", "--site", "SITE-01", "--at", "2026-01-10T12:00:00Z")
    assert payload["limit"]["effective_limit_w"] == 1_000_000  # type: ignore[index]
    status, payload, _ = seeded("curtailment", "list", "--site", "SITE-01")
    assert payload["count"] == 1  # type: ignore[index]


def test_tariff_list_show_and_error_paths(seeded: Runner) -> None:
    _setup(seeded)
    status, payload, _ = seeded("tariff", "list", "--site", "SITE-01")
    assert payload["count"] == 2  # type: ignore[index]
    seeded(
        "settlement",
        "create",
        "SET-01",
        "--site",
        "SITE-01",
        "--from",
        "2026-01-01T00:00:00Z",
        "--to",
        "2026-02-01T00:00:00Z",
    )
    status, payload, _ = seeded("settlement", "show", "SET-01")
    assert payload["settlement"]["net_usd"] == "200.00"  # type: ignore[index]
    status, payload, _ = seeded("settlement", "show", "NOPE-01")
    assert payload["error"] == "settlement_not_found"  # type: ignore[index]
    seeded("settlement", "void", "SET-01", "--reason", "duplicate")
    status, payload, _ = seeded("settlement", "void", "SET-01", "--reason", "again")
    assert payload["error"] == "already_in_status"  # type: ignore[index]
    status, payload, _ = seeded("settlement", "finalize", "SET-01", actor="finance.lead")
    assert payload["error"] == "bad_transition"  # type: ignore[index]
    seeded(
        "curtailment",
        "add",
        "CUR-01",
        "--site",
        "SITE-01",
        "--starts-at",
        "2026-01-10T10:00:00Z",
        "--ends-at",
        "2026-01-10T14:00:00Z",
        "--limit-kw",
        "250",
    )
    seeded("curtailment", "cancel", "CUR-01")
    status, payload, _ = seeded("curtailment", "cancel", "CUR-01")
    assert payload["error"] == "already_in_status"  # type: ignore[index]
    status, _, text = seeded("settlement", "list", as_json=False)
    assert status == 0 and "SET-01" in text
