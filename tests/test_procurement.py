"""Procurement: suppliers, purchase orders, receipts, reorder reports."""

from __future__ import annotations

from tests.conftest import Runner


def ok(run: Runner, text: str, actor: str = "ops.lead") -> dict:  # type: ignore[type-arg]
    status, payload, _ = run(*text.split(), actor=actor)
    assert status == 0, (text, payload)
    return payload  # type: ignore[return-value]


def err(run: Runner, text: str, actor: str = "ops.lead") -> tuple[int, str]:
    status, payload, _ = run(*text.split(), actor=actor)
    assert status in (1, 2), (text, payload)
    return status, payload["error"]  # type: ignore[index,return-value]


def add_part(run: Runner, code: str = "FUSE-01", reorder: int = 10) -> None:
    ok(run, f"part add {code} --name Fuse --reorder-point {reorder}")


def add_supplier(run: Runner, code: str = "SUP-01", lead: int = 14, **extra: str) -> dict:  # type: ignore[type-arg]
    flags = " ".join(f"--{k.replace(chr(95), chr(45))} {v}" for k, v in extra.items())
    text = (
        f"supplier add {code} --name AcmeParts --kind distributor"
        f" --lead-time-days {lead} {flags}"
    )
    return ok(run, text)["supplier"]


def test_supplier_register_show_list(seeded: Runner) -> None:
    created = add_supplier(seeded, rating_percent="92.5", contact_email="sales@acme.example")
    assert created["status"] == "active"
    assert created["rating_bp"] == 9250
    assert created["rating"] == "92.50%"
    assert created["catalog_parts"] == 0
    assert created["open_orders"] == 0
    add_supplier(seeded, "SUP-02", lead=0)
    shown = ok(seeded, "supplier show SUP-02")["supplier"]
    assert shown["lead_time_days"] == 0
    assert shown["rating"] is None
    listed = ok(seeded, "supplier list --status active --kind distributor")
    assert [row["code"] for row in listed["suppliers"]] == ["SUP-01", "SUP-02"]
    assert ok(seeded, "supplier list --kind oem")["count"] == 0
    status, _, text = seeded("supplier", "list", as_json=False)
    assert status == 0 and "SUP-01" in text


def test_supplier_validation_errors(seeded: Runner) -> None:
    add_supplier(seeded)
    cases = [
        ("supplier add SUP-01 --name Again --kind oem --lead-time-days 3", 1, "duplicate_code"),
        ("supplier add SUP-03 --name X --kind oem --lead-time-days -1", 2, "negative_value"),
        ("supplier add SUP-03 --name X --kind oem --lead-time-days 9999", 2, "lead_out_of_range"),
        (
            "supplier add SUP-03 --name X --kind oem --lead-time-days 3 --rating-percent 101",
            2,
            "rating_range",
        ),
        (
            "supplier add SUP-03 --name X --kind oem --lead-time-days 3 --contact-email nope",
            2,
            "bad_email",
        ),
        ("supplier show SUP-99", 1, "supplier_not_found"),
        ("supplier add bad --name X --kind oem --lead-time-days 3", 2, "bad_code"),
    ]
    for text, want_status, want_error in cases:
        assert err(seeded, text) == (want_status, want_error), text


def test_supplier_status_lifecycle(seeded: Runner) -> None:
    add_supplier(seeded)
    assert ok(seeded, "supplier status SUP-01 suspended")["supplier"]["status"] == "suspended"
    assert err(seeded, "supplier status SUP-01 suspended") == (1, "already_in_status")
    assert ok(seeded, "supplier status SUP-01 active")["supplier"]["status"] == "active"
    assert ok(seeded, "supplier status SUP-01 terminated")["supplier"]["status"] == "terminated"
    assert err(seeded, "supplier status SUP-01 active") == (1, "bad_transition")
    assert err(seeded, "supplier status SUP-99 active") == (1, "supplier_not_found")
