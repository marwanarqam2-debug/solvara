"""Site spare-part stock ledger: receipts, issues, returns, adjustments."""

from tests.conftest import Runner


def _setup(run: Runner) -> None:
    assert run("work", "add", "WO-01", "--asset", "PV-01", "--title", "Replace fuses")[0] == 0
    argv = ("part", "add", "PART-FUSE", "--name", "String fuse 15A", "--reorder-point", "2")
    assert run(*argv)[0] == 0


def _receive(run: Runner, code: str, quantity: str):
    return run(
        "part",
        "receive",
        code,
        "--part",
        "PART-FUSE",
        "--site",
        "SITE-01",
        "--quantity",
        quantity,
    )


def _consume(run: Runner, quantity: str):
    return run(
        "part",
        "consume",
        "--work-order",
        "WO-01",
        "--part",
        "PART-FUSE",
        "--quantity",
        quantity,
    )


def test_tracked_stock_draws_down_and_refuses_overissue(seeded: Runner) -> None:
    _setup(seeded)
    # Untracked consumption keeps the old behaviour (no balance).
    status, payload, _ = _consume(seeded, "1")
    assert status == 0
    assert payload["consumption"]["stock_balance_after"] is None  # type: ignore[index]
    status, payload, _ = _receive(seeded, "MOV-01", "5")
    assert status == 0
    movement = payload["movement"]  # type: ignore[index]
    assert movement["kind"] == "receipt" and movement["balance_after"] == 5
    status, payload, _ = _consume(seeded, "3")
    assert payload["consumption"]["stock_balance_after"] == 2  # type: ignore[index]
    # Over-issue is refused and the consumption rolls back with it.
    status, payload, _ = _consume(seeded, "3")
    assert status == 1
    assert payload["error"] == "insufficient_stock"  # type: ignore[index]
    status, payload, _ = seeded("part", "stock", "--site", "SITE-01")
    level = payload["stock"][0]  # type: ignore[index]
    assert level["balance"] == 2 and level["low"] is True  # at reorder point
    assert level["movements"] == 2
    status, payload, _ = seeded("part", "report", "--work-order", "WO-01")
    row = payload["consumption"][0]  # type: ignore[index]
    assert row["consumed"] == 4 and row["quantity"] == 4  # failed issue not counted


def test_returns_and_adjustments(seeded: Runner) -> None:
    _setup(seeded)
    assert _receive(seeded, "MOV-01", "10")[0] == 0
    assert _consume(seeded, "4")[0] == 0
    argv = (
        "part",
        "return",
        "MOV-02",
        "--work-order",
        "WO-01",
        "--part",
        "PART-FUSE",
        "--quantity",
        "1",
    )
    status, payload, _ = seeded(*argv)
    assert status == 0
    assert payload["movement"]["balance_after"] == 7  # type: ignore[index]
    assert payload["movement"]["asset"] == "PV-01"  # type: ignore[index]
    # Cannot return more than net consumed (4 - 1 = 3).
    status, payload, _ = seeded(*argv[:2], "MOV-03", *argv[3:-1], "4")
    assert status == 1
    assert payload["error"] == "return_exceeds_consumption"  # type: ignore[index]
    status, payload, _ = seeded("part", "report")
    row = payload["consumption"][0]  # type: ignore[index]
    assert (row["consumed"], row["returned"], row["quantity"]) == (4, 1, 3)
    # Adjustment needs a reason and cannot go negative.
    adjust = (
        "part",
        "adjust",
        "MOV-04",
        "--part",
        "PART-FUSE",
        "--site",
        "SITE-01",
        "--quantity-delta",
        "-2",
        "--reason",
        "damaged in store",
    )
    status, payload, _ = seeded(*adjust)
    assert payload["movement"]["balance_after"] == 5  # type: ignore[index]
    status, payload, _ = seeded(*adjust[:2], "MOV-05", *adjust[3:-3], "-99", *adjust[-2:])
    assert status == 1
    assert payload["error"] == "insufficient_stock"  # type: ignore[index]
    status, payload, _ = seeded(
        "part",
        "adjust",
        "MOV-06",
        "--part",
        "PART-FUSE",
        "--site",
        "SITE-01",
        "--quantity-delta",
        "1",
        "--reason",
        "  ",
    )
    assert status == 2
    assert payload["error"] == "note_required"  # type: ignore[index]


def test_stock_listing_filters_and_reorder(seeded: Runner) -> None:
    _setup(seeded)
    assert _receive(seeded, "MOV-01", "3")[0] == 0
    status, payload, _ = seeded("part", "reorder", "--part", "PART-FUSE", "--reorder-point", "5")
    assert payload["part"]["reorder_point"] == 5  # type: ignore[index]
    status, payload, text = seeded("part", "stock", "--low", as_json=False)
    assert status == 0 and "PART-FUSE" in text
    status, payload, _ = seeded("part", "movements", "--kind", "receipt")
    assert payload["count"] == 1  # type: ignore[index]
    status, payload, _ = seeded("part", "movements", "--kind", "issue")
    assert payload["count"] == 0  # type: ignore[index]
    status, payload, _ = seeded("part", "list")
    assert payload["parts"][0]["reorder_point"] == 5  # type: ignore[index]
    # Duplicate movement codes and unknown parts fail typed.
    status, payload, _ = _receive(seeded, "MOV-01", "1")
    assert payload["error"] == "duplicate_code"  # type: ignore[index]
    status, payload, _ = seeded(
        "part", "receive", "MOV-09", "--part", "NOPE", "--site", "SITE-01", "--quantity", "1"
    )
    assert status == 1 and payload["error"] == "part_not_found"  # type: ignore[index]


def test_stock_rejects_zero_delta_and_negative_reorder(seeded: Runner) -> None:
    _setup(seeded)
    status, payload, _ = seeded(
        "part",
        "adjust",
        "MOV-01",
        "--part",
        "PART-FUSE",
        "--site",
        "SITE-01",
        "--quantity-delta",
        "0",
        "--reason",
        "count",
    )
    assert status == 2
    assert payload["error"] == "bad_quantity"  # type: ignore[index]
    status, payload, _ = seeded(
        "part", "add", "PART-X", "--name", "Widget", "--reorder-point", "-1"
    )
    assert status == 2
    assert payload["error"] == "bad_quantity"  # type: ignore[index]
