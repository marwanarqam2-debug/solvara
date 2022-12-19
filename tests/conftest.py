from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from solvara.cli import main

Runner = Callable[..., tuple[int, object, str]]


def ok(run: Runner, text: str, actor: str = "ops.lead") -> dict:  # type: ignore[type-arg]
    """Run a space-separated command that must succeed; return payload."""
    status, payload, _ = run(*text.split(), actor=actor)
    assert status == 0, text
    return payload  # type: ignore[return-value]


def err(run: Runner, text: str, actor: str = "ops.lead") -> str:
    """Run a space-separated command that must fail; return error code."""
    return err_status(run, text, actor)[1]


def err_status(run: Runner, text: str, actor: str = "ops.lead") -> tuple[int, str]:
    """Like ``err`` but also returns the exit status (1 conflict, 2 validation)."""
    status, payload, _ = run(*text.split(), actor=actor)
    assert status in (1, 2), text
    return status, payload["error"]  # type: ignore[index,return-value]


def command(
    run: Runner,
    prefix: tuple[str, ...],
    defaults: dict[str, str | None],
    code: str,
    actor: str = "ops.lead",
    as_json: bool = True,
    **over: str | None,
) -> tuple[int, object, str]:
    """Run a create command with default flags, overriding or dropping.

    An override value of "" drops the flag entirely, which is how tests
    exercise missing-optional and blank-required paths; None emits a
    bare boolean flag.
    """
    fields = {**defaults, **over}
    argv = [*prefix, code]
    for flag, value in fields.items():
        if value is None:
            argv.append(flag)
        elif value:
            argv += [flag, value]
    return run(*argv, actor=actor, as_json=as_json)


def command_factory(
    prefix: tuple[str, ...],
    defaults: dict[str, str | None],
    default_code: str,
    actor: str = "ops.lead",
) -> Callable[..., tuple[int, object, str]]:
    """Bind a create command's prefix/defaults into a per-entity helper."""

    def run_command(
        run: Runner, code: str = default_code, actor: str = actor, **over: str | None
    ) -> tuple[int, object, str]:
        return command(run, prefix, defaults, code, actor=actor, **over)

    return run_command


def entity_factory(
    prefix: tuple[str, ...],
    defaults: dict[str, str | None],
    key: str,
    default_code: str,
    actor: str = "ops.lead",
) -> Callable[..., dict]:  # type: ignore[type-arg]
    """Bind a create command into a helper returning the created entity."""

    def create(run: Runner, code: str = default_code, **over: str | None) -> dict:  # type: ignore[type-arg]
        return created_entity(run, prefix, defaults, code, key, actor=actor, **over)

    return create


def add_inspection(run: Runner, code: str = "INS-01", **over: str) -> tuple[int, object, str]:
    defaults = {
        "--asset": "PV-01",
        "--at": "2026-01-01T00:00:00Z",
        "--inspector": "tech",
        "--result": "pass",
    }
    return command(run, ("inspection", "add"), defaults, code, **over)


def add_cert(run: Runner, code: str = "CERT-01", **over: str) -> tuple[int, object, str]:
    defaults = {
        "--crew": "CR-01",
        "--kind": "electrical",
        "--issued-on": "2025-01-01",
        "--expires-on": "2027-01-01",
    }
    return command(run, ("cert", "add"), defaults, code, **over)


def issue_permit(
    run: Runner, code: str = "PER-01", actor: str = "safety.lead", **over: str
) -> tuple[int, object, str]:
    defaults = {"--lock-holder": "tech.a", "--expires-at": "2027-01-01T00:00:00Z"}
    return command(run, ("permit", "issue"), defaults, code, actor=actor, **over)


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "solvara.db"


@pytest.fixture()
def run(db_path: Path, capsys: pytest.CaptureFixture[str]) -> Runner:
    def _run(*argv: str, actor: str = "ops.lead", as_json: bool = True) -> tuple[int, object, str]:
        args = ["--db", str(db_path), "--actor", actor]
        if as_json:
            args.append("--json")
        try:
            status = main([*args, *argv])
        except SystemExit:
            capsys.readouterr()  # drain argparse usage; do not leak to next run
            raise
        captured = capsys.readouterr()
        payload: object = None
        text = captured.out if status == 0 or captured.out else captured.err
        if as_json and text.strip():
            payload = json.loads(text)
        return status, payload, captured.out + captured.err

    return _run


@pytest.fixture()
def seeded(run: Runner) -> Runner:
    """A hybrid site with one operating solar array and one battery."""
    commands = [
        "site add SITE-01 --name NorthField --kind hybrid --grid-limit-kw 1000",
        "asset add PV-01 --site SITE-01 --kind solar_array --name Array1 --rated-kw 500",
        "asset add BAT-01 --site SITE-01 --kind battery --name Battery1"
        " --rated-kw 250 --capacity-kwh 1000",
        "asset status PV-01 installed",
        "asset status PV-01 operating",
        "asset status BAT-01 installed",
        "asset status BAT-01 operating",
        "site status SITE-01 commissioning",
        "site status SITE-01 operating",
    ]
    for argv in commands:
        assert run(*argv.split())[0] == 0, argv
    return run


def january_metering(run: Runner) -> None:
    """Export/import meters, tariffs and January readings at SITE-01.

    Export 2400 kWh at 10c and import 200 kWh at 20c, so a January
    settlement nets exactly 20000 cents.
    """
    assert run("meter", "add", "M-EXP-01", "--site", "SITE-01", "--kind", "export")[0] == 0
    assert run("meter", "add", "M-IMP-01", "--site", "SITE-01", "--kind", "import")[0] == 0
    for code, kind, price in (("T-EXP-01", "export", "0.10"), ("T-IMP-01", "import", "0.20")):
        argv = (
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
            "2026-01-01T00:00:00Z",
        )
        assert run(*argv)[0] == 0
    for meter, start, end in (("M-EXP-01", "1000", "3400"), ("M-IMP-01", "500", "700")):
        for at, value in (("2026-01-01T00:00:00Z", start), ("2026-01-31T00:00:00Z", end)):
            assert run("reading", "add", meter, "--at", at, "--cumulative-kwh", value)[0] == 0


def january_settlement(run: Runner, finalize: bool = True) -> None:
    """January metering plus SET-01, finalized unless ``finalize`` is false."""
    january_metering(run)
    argv = (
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
    assert run(*argv)[0] == 0
    if finalize:
        assert run("settlement", "finalize", "SET-01", actor="finance.lead")[0] == 0


def add_crew_member(run: Runner, code: str = "CR-01", role: str = "electrician") -> None:
    """One active crew member based at SITE-01."""
    argv = ("crew", "add", code, "--name", f"Crew {code}", "--role", role)
    assert run(*argv, "--home-site", "SITE-01")[0] == 0


def add_certification_cmd(
    run: Runner,
    code: str,
    crew: str = "CR-01",
    kind: str = "electrical",
    issued: str = "2025-01-01",
    expires: str = "2027-01-01",
) -> tuple[int, object, str]:
    return run(
        "cert",
        "add",
        code,
        "--crew",
        crew,
        "--kind",
        kind,
        "--issued-on",
        issued,
        "--expires-on",
        expires,
    )


def add_shift_cmd(
    run: Runner,
    code: str,
    starts: str,
    ends: str,
    crew: str = "CR-01",
    duty: str = "operations",
) -> tuple[int, object, str]:
    return run(
        "shift",
        "add",
        code,
        "--crew",
        crew,
        "--site",
        "SITE-01",
        "--duty",
        duty,
        "--starts-at",
        starts,
        "--ends-at",
        ends,
    )


def add_generation_meter(run: Runner, code: str = "M-GEN-01", asset: str = "PV-01") -> None:
    argv = ("meter", "add", code, "--site", "SITE-01", "--kind", "generation")
    assert run(*argv, "--asset", asset)[0] == 0


def january_contract(run: Runner, *, invoice_february: bool = False) -> None:
    """Active CON-01 (Grid Buyer, $50 fixed fee) with January invoiced.

    January amounts to 25000 cents due 2026-03-03 once the January
    settlement is finalized; February is fee-only when invoiced.
    """
    argv = (
        "contract",
        "add",
        "CON-01",
        "--site",
        "SITE-01",
        "--counterparty",
        "Grid Buyer",
        "--kind",
        "ppa",
        "--starts-on",
        "2026-01-01",
        "--ends-on",
        "2026-04-01",
        "--fixed-fee-usd",
        "50",
    )
    assert run(*argv)[0] == 0
    assert run("contract", "status", "CON-01", "active")[0] == 0
    assert run("billing", "generate", "CON-01")[0] == 0
    assert run("billing", "invoice", "CON-01-260101")[0] == 0
    if invoice_february:
        assert run("billing", "invoice", "CON-01-260201", "--accept-partial")[0] == 0


def created_entity(
    run: Runner,
    prefix: tuple[str, ...],
    defaults: dict[str, str | None],
    code: str,
    key: str,
    actor: str = "ops.lead",
    **over: str | None,
) -> dict:  # type: ignore[type-arg]
    """Run a create command and return the created entity payload."""
    status, payload, _ = command(run, prefix, defaults, code, actor=actor, **over)
    assert status == 0, payload
    return payload[key]  # type: ignore[index,return-value]


LEASE_DEFAULTS: dict[str, str | None] = {
    "--site": "SITE-01",
    "--landlord": "AcmeFarms",
    "--parcel": "P-9",
    "--area-m2": "50000",
    "--starts-on": "2026-01-01",
    "--ends-on": "2029-01-01",
    "--annual-rent-usd": "12000",
    "--escalation-percent": "2.5",
    "--notice-days": "180",
}

PERMIT_DEFAULTS: dict[str, str | None] = {
    "--site": "SITE-01",
    "--kind": "operating",
    "--authority": "EnergyRegulator",
    "--reference": "OP-2026-001",
}

POLICY_DEFAULTS: dict[str, str | None] = {
    "--site": "SITE-01",
    "--insurer": "ShieldMutual",
    "--kind": "property",
    "--starts-on": "2026-01-01",
    "--ends-on": "2027-01-01",
    "--premium-usd": "5000",
    "--deductible-usd": "1000",
    "--cover-limit-usd": "100000",
}

CLAIM_DEFAULTS: dict[str, str | None] = {
    "--policy": "POL-01",
    "--title": "StormDamage",
    "--claimed-usd": "20000",
}


def add_lease(run: Runner, code: str = "LSE-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    return created_entity(run, ("lease", "add"), LEASE_DEFAULTS, code, "lease", **over)


def active_lease(run: Runner, code: str = "LSE-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    add_lease(run, code, **over)
    status, payload, _ = run("lease", "status", code, "active")
    assert status == 0, payload
    return payload["lease"]  # type: ignore[index,return-value]


def add_permit(run: Runner, code: str = "SP-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    return created_entity(run, ("sitepermit", "add"), PERMIT_DEFAULTS, code, "site_permit", **over)


def add_policy(run: Runner, code: str = "POL-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    return created_entity(run, ("policy", "add"), POLICY_DEFAULTS, code, "policy", **over)


def add_claim(run: Runner, code: str = "ICL-01", **over: str | None) -> dict:  # type: ignore[type-arg]
    return created_entity(run, ("insclaim", "add"), CLAIM_DEFAULTS, code, "insclaim", **over)


def report_payload(run: Runner, key: str, text: str, expect: int = 0) -> dict:  # type: ignore[type-arg]
    """Run a report command, assert its exit status, return the report."""
    status, payload, _ = run(*text.split())
    assert status == expect, (text, payload)
    return payload[key]  # type: ignore[index,return-value]


def command_error(
    run: Runner,
    prefix: tuple[str, ...],
    defaults: dict[str, str | None],
    code: str,
    **over: str | None,
) -> tuple[int, str]:
    """Run a create command expected to fail; return (status, error code)."""
    status, payload, _ = command(run, prefix, defaults, code, **over)
    assert status in (1, 2), payload
    return status, payload["error"]  # type: ignore[index,return-value]


def add_second_site(run: Runner) -> None:
    status, payload, _ = run(
        "site",
        "add",
        "SITE-02",
        "--name",
        "SouthField",
        "--kind",
        "solar",
        "--grid-limit-kw",
        "500",
    )
    assert status == 0, payload
