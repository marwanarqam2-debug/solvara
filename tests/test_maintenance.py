from tests.conftest import Runner

FUTURE = "2027-01-01T00:00:00Z"


def _work(run: Runner) -> None:
    assert (
        run(
            "work",
            "add",
            "WO-01",
            "--asset",
            "PV-01",
            "--title",
            "Replace inverter fan",
            "--kind",
            "corrective",
            "--priority",
            "high",
            "--requires-permit",
        )[0]
        == 0
    )


def test_permit_gated_work_order_flow(seeded: Runner) -> None:
    _work(seeded)
    # Cannot start without an active permit.
    status, payload, _ = seeded("work", "status", "WO-01", "in_progress")
    assert status == 1
    assert payload["error"] == "permit_required"  # type: ignore[index]
    assert seeded("permit", "request", "PER-01", "--work-order", "WO-01")[0] == 0
    # Requester cannot issue their own permit.
    status, payload, _ = seeded(
        "permit", "issue", "PER-01", "--lock-holder", "tech.a", "--expires-at", FUTURE
    )
    assert payload["error"] == "segregation_of_duties"  # type: ignore[index]
    assert (
        seeded(
            "permit",
            "issue",
            "PER-01",
            "--lock-holder",
            "tech.a",
            "--expires-at",
            FUTURE,
            actor="safety.lead",
        )[0]
        == 0
    )
    assert seeded("permit", "activate", "PER-01", actor="tech.a")[0] == 0
    assert seeded("work", "status", "WO-01", "in_progress")[0] == 0
    # Cannot complete while the permit is active.
    status, payload, _ = seeded("work", "status", "WO-01", "completed", "--note", "fan replaced")
    assert payload["error"] == "permit_unreleased"  # type: ignore[index]
    assert seeded("permit", "release", "PER-01", actor="tech.a")[0] == 0
    status, payload, _ = seeded("work", "status", "WO-01", "completed", "--note", "fan replaced")
    assert status == 0
    assert payload["work_order"]["status"] == "completed"  # type: ignore[index]


def test_active_permit_blocks_operating(seeded: Runner) -> None:
    _work(seeded)
    seeded("permit", "request", "PER-01", "--work-order", "WO-01")
    seeded(
        "permit",
        "issue",
        "PER-01",
        "--lock-holder",
        "tech.a",
        "--expires-at",
        FUTURE,
        actor="safety.lead",
    )
    seeded("permit", "activate", "PER-01", actor="tech.a")
    seeded("asset", "status", "PV-01", "maintenance")
    status, payload, _ = seeded("asset", "status", "PV-01", "operating")
    assert status == 1
    assert payload["error"] == "permit_active"  # type: ignore[index]
    seeded("permit", "release", "PER-01", actor="tech.a")
    assert seeded("asset", "status", "PV-01", "operating")[0] == 0


def test_permit_clash_and_cancel(seeded: Runner) -> None:
    _work(seeded)
    seeded("work", "add", "WO-02", "--asset", "PV-01", "--title", "Inspect cabling")
    for code, work in (("PER-01", "WO-01"), ("PER-02", "WO-02")):
        seeded("permit", "request", code, "--work-order", work)
        seeded(
            "permit",
            "issue",
            code,
            "--lock-holder",
            "tech.a",
            "--expires-at",
            FUTURE,
            actor="safety.lead",
        )
    assert seeded("permit", "activate", "PER-01")[0] == 0
    status, payload, _ = seeded("permit", "activate", "PER-02")
    assert payload["error"] == "permit_clash"  # type: ignore[index]
    status, payload, _ = seeded("permit", "list", "--asset", "PV-01")
    assert payload["count"] == 2  # type: ignore[index]
    seeded("permit", "release", "PER-01")
    assert seeded("permit", "cancel", "PER-02")[0] == 0


def test_fault_moves_asset_and_resolves(seeded: Runner) -> None:
    status, payload, _ = seeded(
        "fault",
        "add",
        "FLT-01",
        "--asset",
        "PV-01",
        "--detected-at",
        "2026-01-05T08:00:00Z",
        "--severity",
        "major",
        "--description",
        "String fuse blown",
    )
    assert status == 0
    status, payload, _ = seeded("asset", "show", "PV-01")
    assert payload["asset"]["status"] == "faulted"  # type: ignore[index]
    assert seeded("fault", "status", "FLT-01", "acknowledged")[0] == 0
    status, payload, _ = seeded("fault", "status", "FLT-01", "resolved")
    assert status == 2
    assert payload["error"] == "note_required"  # type: ignore[index]
    assert seeded("fault", "status", "FLT-01", "resolved", "--resolution", "fuse replaced")[0] == 0
    status, payload, _ = seeded("fault", "list", "--status", "resolved")
    assert payload["count"] == 1  # type: ignore[index]


def test_inspection_and_outage(seeded: Runner) -> None:
    status, payload, _ = seeded(
        "inspection",
        "add",
        "INS-01",
        "--asset",
        "PV-01",
        "--at",
        "2026-01-06T09:00:00Z",
        "--inspector",
        "tech.b",
        "--result",
        "conditional",
        "--score-percent",
        "87.5",
        "--findings",
        "soiling on row 3",
    )
    assert status == 0
    assert payload["inspection"]["score_bp"] == 8750  # type: ignore[index]
    status, payload, _ = seeded(
        "inspection",
        "add",
        "INS-02",
        "--asset",
        "PV-01",
        "--at",
        "2026-01-07T09:00:00Z",
        "--inspector",
        "tech.b",
        "--result",
        "fail",
    )
    assert payload["error"] == "note_required"  # type: ignore[index]
    assert (
        seeded(
            "outage",
            "add",
            "OUT-01",
            "--asset",
            "PV-01",
            "--starts-at",
            "2026-01-08T00:00:00Z",
            "--cause",
            "grid",
        )[0]
        == 0
    )
    status, payload, _ = seeded(
        "outage", "add", "OUT-02", "--asset", "PV-01", "--starts-at", "2026-01-09T00:00:00Z"
    )
    assert payload["error"] == "outage_overlap"  # type: ignore[index]
    assert seeded("outage", "close", "OUT-01", "--ends-at", "2026-01-08T06:00:00Z")[0] == 0
    status, payload, _ = seeded("outage", "list", "--asset", "PV-01")
    assert payload["count"] == 1  # type: ignore[index]
    status, payload, _ = seeded("inspection", "list", "--asset", "PV-01")
    assert payload["count"] == 1  # type: ignore[index]


def test_work_order_validation(seeded: Runner) -> None:
    status, payload, _ = seeded("work", "add", "WO-09", "--asset", "NOPE-01", "--title", "Ghost")
    assert payload["error"] == "asset_not_found"  # type: ignore[index]
    _work(seeded)
    status, payload, _ = seeded("work", "status", "WO-01", "completed", "--note", "x")
    assert payload["error"] == "bad_transition"  # type: ignore[index]
    status, payload, _ = seeded("work", "list", "--status", "open")
    assert payload["count"] == 1  # type: ignore[index]
    status, payload, _ = seeded("work", "show", "WO-01")
    assert payload["work_order"]["requires_permit"] is True  # type: ignore[index]
