"""Tariffs, curtailment and settlements through shared CLI builders."""

from tests.conftest import Runner

JAN = ("2026-01-01T00:00:00Z", "2026-02-01T00:00:00Z")


def _tariff(run: Runner, code: str, kind: str, price: str, valid_from: str = JAN[0]):
    return run(
        "tariff",
        "add",
        code,
        "--site",
        "SITE-01",
        "--kind",
        kind,
        "--price-usd-per-kwh",
        price,
        "--valid-from",
        valid_from,
    )


def _settlement(run: Runner, code: str, starts: str = JAN[0], ends: str = JAN[1]):
    return run("settlement", "create", code, "--site", "SITE-01", "--from", starts, "--to", ends)


def _curtailment(run: Runner, code: str = "CUR-01", *extra: str):
    return run(
        "curtailment",
        "add",
        code,
        "--site",
        "SITE-01",
        "--starts-at",
        "2026-01-10T10:00:00Z",
        "--ends-at",
        "2026-01-10T14:00:00Z",
        "--limit-kw",
        "250",
        *extra,
    )


def _reading(run: Runner, meter: str, at: str, kwh: str, *extra: str):
    return run("reading", "add", meter, "--at", at, "--cumulative-kwh", kwh, *extra)


def _setup(run: Runner) -> None:
    assert run("meter", "add", "M-EXP-01", "--site", "SITE-01", "--kind", "export")[0] == 0
    assert run("meter", "add", "M-IMP-01", "--site", "SITE-01", "--kind", "import")[0] == 0
    assert _tariff(run, "T-EXP-01", "export", "0.10")[0] == 0
    assert _tariff(run, "T-IMP-01", "import", "0.20")[0] == 0
    for meter, start, end in (("M-EXP-01", "1000", "3400"), ("M-IMP-01", "500", "700")):
        assert _reading(run, meter, JAN[0], start)[0] == 0
        assert _reading(run, meter, "2026-01-31T00:00:00Z", end)[0] == 0


def test_settlement_math_and_finalize(seeded: Runner) -> None:
    _setup(seeded)
    status, payload, _ = _settlement(seeded, "SET-2026-01")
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
    assert _settlement(seeded, "SET-01")[0] == 0
    status, payload, _ = _settlement(
        seeded, "SET-02", "2026-01-15T00:00:00Z", "2026-02-15T00:00:00Z"
    )
    assert status == 1
    assert payload["error"] == "settlement_overlap"  # type: ignore[index]
    assert seeded("settlement", "void", "SET-01", "--reason", "wrong meter")[0] == 0
    # After voiding, the period is free again.
    assert _settlement(seeded, "SET-02")[0] == 0
    status, payload, _ = seeded("settlement", "list", "--site", "SITE-01")
    assert payload["count"] == 2  # type: ignore[index]


def test_tariff_overlap_and_missing(seeded: Runner) -> None:
    _setup(seeded)
    status, payload, _ = _tariff(seeded, "T-EXP-02", "export", "0.11", "2026-06-01T00:00:00Z")
    assert status == 1
    assert payload["error"] == "tariff_overlap"  # type: ignore[index]
    status, _, _ = _settlement(seeded, "SET-OLD", "2025-01-01T00:00:00Z", "2025-02-01T00:00:00Z")
    assert status == 0  # no intervals, nothing to price
    assert _reading(seeded, "M-EXP-01", "2025-11-01T00:00:00Z", "800")[0] == 0
    assert _reading(seeded, "M-EXP-01", "2025-12-01T00:00:00Z", "900")[0] == 0
    status, payload, _ = _settlement(
        seeded, "SET-OLD-2", "2025-11-01T00:00:00Z", "2025-12-15T00:00:00Z"
    )
    assert status == 2
    assert payload["error"] == "tariff_missing"  # type: ignore[index]


def test_partial_settlement_needs_acceptance(seeded: Runner) -> None:
    _setup(seeded)
    estimated = _reading(
        seeded, "M-EXP-01", "2026-02-28T00:00:00Z", "4000", "--quality", "estimated"
    )
    assert estimated[0] == 0
    status, payload, _ = _settlement(
        seeded, "SET-FEB", "2026-02-01T00:00:00Z", "2026-03-01T00:00:00Z"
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
    status, _, _ = _curtailment(seeded, "CUR-01", "--reason", "grid maintenance")
    assert status == 0

    def limit(at: str):
        return seeded("limit", "--site", "SITE-01", "--at", at)[1]["limit"]  # type: ignore[index]

    assert limit("2026-01-10T12:00:00Z")["effective_limit_w"] == 250_000
    assert limit("2026-01-11T12:00:00Z")["effective_limit_w"] == 1_000_000
    # Operating rated 750 kW, limit 250 kW, 4 hours -> 2000 kWh bound.
    status, payload, _ = seeded("curtailment", "estimate", "CUR-01")
    assert payload["estimate"]["estimated_curtailed_wh"] == 2_000_000  # type: ignore[index]
    assert seeded("curtailment", "cancel", "CUR-01")[0] == 0
    assert limit("2026-01-10T12:00:00Z")["effective_limit_w"] == 1_000_000
    status, payload, _ = seeded("curtailment", "list", "--site", "SITE-01")
    assert payload["count"] == 1  # type: ignore[index]


def test_tariff_list_show_and_error_paths(seeded: Runner) -> None:
    _setup(seeded)
    status, payload, _ = seeded("tariff", "list", "--site", "SITE-01")
    assert payload["count"] == 2  # type: ignore[index]
    assert _settlement(seeded, "SET-01")[0] == 0
    status, payload, _ = seeded("settlement", "show", "SET-01")
    assert payload["settlement"]["net_usd"] == "200.00"  # type: ignore[index]
    status, payload, _ = seeded("settlement", "show", "NOPE-01")
    assert payload["error"] == "settlement_not_found"  # type: ignore[index]
    assert seeded("settlement", "void", "SET-01", "--reason", "duplicate")[0] == 0
    status, payload, _ = seeded("settlement", "void", "SET-01", "--reason", "again")
    assert payload["error"] == "already_in_status"  # type: ignore[index]
    status, payload, _ = seeded("settlement", "finalize", "SET-01", actor="finance.lead")
    assert payload["error"] == "bad_transition"  # type: ignore[index]
    assert _curtailment(seeded)[0] == 0
    assert seeded("curtailment", "cancel", "CUR-01")[0] == 0
    status, payload, _ = seeded("curtailment", "cancel", "CUR-01")
    assert payload["error"] == "already_in_status"  # type: ignore[index]
    status, _, text = seeded("settlement", "list", as_json=False)
    assert status == 0 and "SET-01" in text
