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
        assert add_tariff(run, code, kind, price)[0] == 0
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


def add_tariff(
    run: Runner, code: str, kind: str, price: str, valid_from: str = "2026-01-01T00:00:00Z"
) -> tuple[int, object, str]:
    """One SITE-01 tariff of ``kind`` at ``price`` USD/kWh from ``valid_from``."""
    argv = ("tariff", "add", code, "--site", "SITE-01", "--kind", kind)
    return run(*argv, "--price-usd-per-kwh", price, "--valid-from", valid_from)


def add_fault(
    run: Runner, detected_at: str, description: str, severity: str = "major"
) -> tuple[int, object, str]:
    """FLT-01 on PV-01, detected at ``detected_at``."""
    argv = ("fault", "add", "FLT-01", "--asset", "PV-01", "--detected-at", detected_at)
    return run(*argv, "--severity", severity, "--description", description)


def report_incident(run: Runner, kind: str, description: str) -> None:
    """INC-01 at SITE-01, critical, occurred 2026-01-10."""
    argv = ("incident", "report", "INC-01", "--site", "SITE-01", "--kind", kind)
    assert (
        run(
            *argv,
            "--severity",
            "critical",
            "--occurred-at",
            "2026-01-10T00:00:00Z",
            "--description",
            description,
        )[0]
        == 0
    )


def add_requirement(run: Runner) -> None:
    """REQ-01: electricians need electrical competency at level 3."""
    argv = ("competency", "requirement-add", "REQ-01", "--role", "electrician")
    assert run(*argv, "--kind", "electrical", "--level", "3")[0] == 0


def add_outage(
    run: Runner, starts_at: str, cause: str, ends_at: str | None = None
) -> tuple[int, object, str]:
    """OUT-01 on PV-01 from ``starts_at``; open-ended unless ``ends_at``."""
    argv = ["outage", "add", "OUT-01", "--asset", "PV-01", "--starts-at", starts_at]
    if ends_at is not None:
        argv += ["--ends-at", ends_at]
    return run(*argv, "--cause", cause)


def consume_part(run: Runner, quantity: str) -> tuple[int, object, str]:
    """Consume ``quantity`` of PART-FUSE against work order WO-01."""
    argv = ("part", "consume", "--work-order", "WO-01", "--part", "PART-FUSE")
    return run(*argv, "--quantity", quantity)


def add_asset(
    run: Runner, code: str, kind: str, name: str, rated_kw: str
) -> tuple[int, object, str]:
    """One asset at SITE-01 with the given kind, name and rating."""
    argv = ("asset", "add", code, "--site", "SITE-01", "--kind", kind, "--name", name)
    return run(*argv, "--rated-kw", rated_kw)


def assert_cli_surface(mutating: set[str], reads: set[str]) -> None:
    """Leaves exist, mutating classification matches, docs name each."""
    from solvara.cli import MUTATING, build_parser, leaf_commands

    leaves = leaf_commands(build_parser())
    for leaf in mutating:
        assert leaf in leaves and leaf in MUTATING, leaf
    for leaf in reads:
        assert leaf in leaves and leaf not in MUTATING, leaf
    docs = Path("docs/commands.md").read_text()
    for leaf in mutating | reads:
        assert f"`{leaf}" in docs, leaf


# Community solar factories shared by the subscription and billing tests:
# a 100-share garden (40% low-income carve-out, 50% concentration cap,
# $0.10/kWh credit, $1/share/month fee) at the seeded site.
cs_add_garden = entity_factory(
    ("csgarden", "add"),
    {
        "--site": "SITE-01",
        "--name": "NorthGarden",
        "--capacity-kw": "100",
        "--share-unit-kw": "1",
        "--low-income-carveout-percent": "40",
        "--max-subscriber-percent": "50",
        "--credit-rate-usd-per-kwh": "0.10",
        "--fee-usd-per-share-month": "1",
    },
    "cs_garden",
    "GD-01",
)
cs_add_subscription = entity_factory(
    ("cssubscription", "add"),
    {"--garden": "GD-01", "--subscriber": "SUB-01", "--shares": "10", "--starts-on": "2026-01-01"},
    "cs_subscription",
    "SS-01",
)
cs_add_period = entity_factory(
    ("csperiod", "add"),
    {
        "--garden": "GD-01",
        "--period-start": "2026-01-01",
        "--period-end": "2026-02-01",
        "--generated-kwh": "10000",
    },
    "cs_period",
    "PD-01",
)


def cs_open_garden(run: Runner, code: str = "GD-01", **over: str) -> dict:  # type: ignore[type-arg]
    garden = cs_add_garden(run, code, **over)
    assert garden["status"] == "draft" and garden["total_shares"] > 0
    return ok(run, f"csgarden status {code} open --on 2026-01-01")["cs_garden"]


def cs_add_subscriber(
    run: Runner, code: str = "SUB-01", kind: str = "residential", **over: str | None
) -> dict:  # type: ignore[type-arg]
    defaults: dict[str, str | None] = {
        "--name": f"Subscriber{code}",
        "--kind": kind,
        "--utility-account": f"ACCT-{code}",
        "--email": f"{code.lower()}@example.com",
        "--service-address": "1 Main St",
    }
    if kind == "low_income":
        defaults["--income-verified"] = None  # bare boolean flag
    status, payload, _ = command(run, ("cssubscriber", "add"), defaults, code, **over)
    assert status == 0, code
    return payload["cs_subscriber"]  # type: ignore[index,return-value]


def cs_verified_subscriber(
    run: Runner, code: str = "SUB-01", kind: str = "residential", **over: str | None
) -> dict:  # type: ignore[type-arg]
    cs_add_subscriber(run, code, kind, **over)
    return ok(run, f"cssubscriber status {code} verified --on 2026-01-01", actor="qa.lead")[
        "cs_subscriber"
    ]


def cs_active_subscription(
    run: Runner, code: str = "SS-01", on: str = "2026-01-01", **over: str
) -> dict:  # type: ignore[type-arg]
    cs_add_subscription(run, code, **over)
    return ok(run, f"cssubscription status {code} active --on {on}", actor="qa.lead")[
        "cs_subscription"
    ]


# District heating factories: a 10 MW 4g network at the seeded site
# (90/50 C design, 10% loss target, $0.08/kWh heat) with a 2 MW
# customer substation.
dh_add_network = entity_factory(
    ("dhnetwork", "add"),
    {
        "--site": "SITE-01",
        "--name": "NorthHeat",
        "--generation": "4g",
        "--capacity-kw": "10000",
        "--design-supply-c": "90",
        "--design-return-c": "50",
        "--max-pressure-bar": "16",
        "--loss-target-percent": "10",
        "--heat-price-usd-per-kwh": "0.08",
    },
    "dh_network",
    "DH-01",
)
dh_add_substation = entity_factory(
    ("dhsubstation", "add"),
    {
        "--network": "DH-01",
        "--name": "BlockA",
        "--kind": "customer",
        "--contracted-kw": "2000",
        "--design-supply-c": "85",
        "--design-return-c": "55",
    },
    "dh_substation",
    "SS-01",
)
dh_add_source = entity_factory(
    ("dhsource", "add"),
    {
        "--network": "DH-01",
        "--name": "WasteHeat",
        "--kind": "waste_heat",
        "--capacity-kw": "3000",
        "--supply-c": "90",
        "--min-output-percent": "20",
    },
    "dh_heat_source",
    "SRC-01",
)
dh_add_tank = entity_factory(
    ("dhtank", "add"),
    {
        "--network": "DH-01",
        "--name": "TankA",
        "--volume-m3": "500",
        "--capacity-kwh": "20000",
        "--max-charge-kw": "1000",
        "--max-discharge-kw": "1000",
    },
    "dh_storage_tank",
    "TNK-01",
)


def dh_active_network(run: Runner, code: str = "DH-01", **over: str) -> dict:  # type: ignore[type-arg]
    network = dh_add_network(run, code, **over)
    assert network["status"] == "draft" and network["capacity_w"] > 0
    return ok(run, f"dhnetwork status {code} active --on 2026-01-01")["dh_network"]


def dh_active_substation(run: Runner, code: str = "SS-01", **over: str) -> dict:  # type: ignore[type-arg]
    dh_add_substation(run, code, **over)
    return ok(run, f"dhsubstation status {code} active")["dh_substation"]


def dh_active_tank(run: Runner, code: str = "TNK-01", **over: str) -> dict:  # type: ignore[type-arg]
    dh_add_tank(run, code, **over)
    return ok(run, f"dhtank status {code} active")["dh_storage_tank"]


def dh_charge_tank(run: Runner, code: str = "MV-01", energy_kwh: str = "10000") -> dict:  # type: ignore[type-arg]
    """Charge TNK-01 by a confirmed move; returns the tank payload."""
    status, payload, _ = run(
        "dhtankmove",
        "add",
        code,
        "--tank",
        "TNK-01",
        "--kind",
        "charge",
        "--energy-kwh",
        energy_kwh,
        "--occurred-on",
        "2026-01-02",
    )
    assert status == 0, payload
    ok(run, f"dhtankmove status {code} confirmed --on 2026-01-03", actor="qa.lead")
    return ok(run, "dhtank show TNK-01")["dh_storage_tank"]


# PV manufacturing factories: a TOPCon line at the seeded site making
# 100-module batches of 550 W modules, 25-year warranty, 0.5%/yr
# warranted degradation, flash-tested at ST-FLASH.
pvm_add_line = entity_factory(
    ("pvline", "add"),
    {
        "--site": "SITE-01",
        "--name": "LineOne",
        "--technology": "topcon",
        "--capacity-modules-per-day": "1000",
        "--target-yield-percent": "98",
    },
    "pvm_line",
    "LINE-01",
)
pvm_add_station = entity_factory(
    ("pvstation", "add"),
    {
        "--line": "LINE-01",
        "--name": "FlashTester",
        "--kind": "flash_test",
        "--sequence": "7",
        "--throughput-per-hour": "40",
    },
    "pvm_station",
    "ST-FLASH",
)
pvm_add_batch = entity_factory(
    ("pvbatch", "add"),
    {
        "--line": "LINE-01",
        "--model": "SolMax550",
        "--module-power-w": "550",
        "--planned-modules": "100",
        "--warranty-years": "25",
        "--degradation-percent-per-year": "0.5",
    },
    "pvm_batch",
    "BATCH-01",
)
pvm_add_flash = entity_factory(
    ("pvflash", "add"),
    {
        "--batch": "BATCH-01",
        "--station": "ST-FLASH",
        "--tested-on": "2026-01-10",
        "--sample-modules": "100",
        "--passed-modules": "99",
        "--failed-modules": "1",
        "--mean-power-w": "552",
        "--min-power-w": "545",
        "--max-power-w": "560",
    },
    "pvm_flash_test",
    "FLASH-01",
)
pvm_add_cert = entity_factory(
    ("pvcert", "add"),
    {
        "--batch": "BATCH-01",
        "--standard": "iec_61215",
        "--cert-body": "TUV",
        "--certificate-no": "CERT-2026-01",
        "--issued-on": "2026-01-01",
        "--expires-on": "2031-01-01",
    },
    "pvm_certification",
    "CERT-01",
)
pvm_add_shipment = entity_factory(
    ("pvshipment", "add"),
    {
        "--batch": "BATCH-01",
        "--site": "SITE-01",
        "--modules": "50",
        "--carrier": "RoadHaul",
        "--on": "2026-02-01",
    },
    "pvm_shipment",
    "SHIP-01",
)


def pvm_active_line(run: Runner, code: str = "LINE-01", **over: str) -> dict:  # type: ignore[type-arg]
    pvm_add_line(run, code, **over)
    return ok(run, f"pvline status {code} active --on 2026-01-01")["pvm_line"]


def pvm_active_station(run: Runner, code: str = "ST-FLASH", **over: str) -> dict:  # type: ignore[type-arg]
    pvm_add_station(run, code, **over)
    return ok(run, f"pvstation status {code} active")["pvm_station"]


def pvm_producing_batch(run: Runner, code: str = "BATCH-01", **over: str) -> dict:  # type: ignore[type-arg]
    pvm_add_batch(run, code, **over)
    return ok(run, f"pvbatch status {code} in_production --on 2026-01-05")["pvm_batch"]


def pvm_completed_batch(run: Runner, code: str = "BATCH-01") -> dict:  # type: ignore[type-arg]
    """Active line/station and a batch completed 2026-01-15, 99 passed."""
    pvm_active_line(run)
    pvm_active_station(run)
    pvm_producing_batch(run, code)
    pvm_add_flash(run, **{"--batch": code})
    ok(run, "pvflash status FLASH-01 verified --on 2026-01-11", actor="qa.lead")
    return ok(run, f"pvbatch status {code} completed --on 2026-01-15")["pvm_batch"]


def pvm_shipped_batch(run: Runner, code: str = "BATCH-01") -> dict:  # type: ignore[type-arg]
    """Completed batch, certified, 50 modules delivered to SITE-01."""
    pvm_completed_batch(run, code)
    pvm_add_cert(run, **{"--batch": code})
    ok(run, "pvcert status CERT-01 active --on 2026-01-20", actor="qa.lead")
    pvm_add_shipment(run, **{"--batch": code})
    ok(run, "pvshipment status SHIP-01 dispatched --on 2026-02-02")
    return ok(run, "pvshipment status SHIP-01 delivered --on 2026-02-05")["pvm_shipment"]


# Green ammonia / e-fuels factories: a 500 t/day Haber-Bosch plant at
# the seeded site (10,000 kWh/t design, 3.0 g/MJ carbon limit) with
# a synthesis loop, a 10,000 t refrigerated tank (500 t heel), a
# marine terminal, an 80% take-or-pay contract and January intensity
# accounting (10,000 t, 90% renewable, 0.5 g/MJ carbon).
ef_add_plant = entity_factory(
    ("efplant", "add"),
    {
        "--site": "SITE-01",
        "--name": "AmmoniaOne",
        "--product": "green_ammonia",
        "--route": "haber_bosch",
        "--capacity-tonnes-per-day": "500",
        "--design-specific-energy-kwh-per-tonne": "10000",
        "--carbon-limit-g-per-mj": "3.0",
    },
    "ef_plant",
    "PLANT-01",
)
ef_add_loop = entity_factory(
    ("efloop", "add"),
    {
        "--plant": "PLANT-01",
        "--name": "Synthesis",
        "--kind": "synthesis",
        "--sequence": "1",
        "--capacity-tonnes-per-day": "500",
        "--design-pressure-bar": "200",
        "--design-temp-c": "450",
    },
    "ef_loop",
    "LOOP-01",
)
ef_add_catalyst = entity_factory(
    ("efcatalyst", "add"),
    {
        "--loop": "LOOP-01",
        "--kind": "iron",
        "--supplier": "CatCo",
        "--installed-on": "2026-01-01",
        "--design-life-days": "1000",
        "--initial-activity-percent": "98",
    },
    "ef_catalyst",
    "CAT-01",
)
ef_add_tank = entity_factory(
    ("eftank", "add"),
    {
        "--plant": "PLANT-01",
        "--name": "TankA",
        "--kind": "refrigerated",
        "--capacity-tonnes": "10000",
        "--heel-tonnes": "500",
    },
    "ef_tank",
    "TNK-01",
)
ef_add_terminal = entity_factory(
    ("efterminal", "add"),
    {
        "--site": "SITE-01",
        "--name": "NorthBerth",
        "--mode": "marine",
        "--berths": "2",
        "--max-loading-tonnes-per-day": "5000",
    },
    "ef_terminal",
    "TERM-01",
)
ef_add_contract = entity_factory(
    ("efcontract", "add"),
    {
        "--plant": "PLANT-01",
        "--buyer": "FertilizerCo",
        "--starts-on": "2026-01-01",
        "--ends-on": "2027-01-01",
        "--total-tonnes": "100000",
        "--price-usd-per-tonne": "800",
        "--take-or-pay-percent": "80",
        "--max-carbon-g-per-mj": "2.5",
    },
    "ef_contract",
    "CON-01",
)
ef_add_safety = entity_factory(
    ("efsafety", "add"),
    {
        "--plant": "PLANT-01",
        "--title": "AmmoniaSafetyCase",
        "--kind": "process_safety",
        "--issued-on": "2026-01-01",
        "--expires-on": "2031-01-01",
    },
    "ef_safety_case",
    "SAFE-01",
)
ef_add_intensity = entity_factory(
    ("efintensity", "add"),
    {
        "--plant": "PLANT-01",
        "--period": "2026-01",
        "--production-tonnes": "10000",
        "--renewable-energy-mwh": "90000",
        "--grid-energy-mwh": "10000",
        "--hydrogen-tonnes": "1760",
        "--co2-captured-tonnes": "0",
        "--co2-emitted-tonnes": "100",
    },
    "ef_intensity_record",
    "INT-01",
)
ef_add_shipment = entity_factory(
    ("efshipment", "add"),
    {
        "--contract": "CON-01",
        "--terminal": "TERM-01",
        "--tank": "TNK-01",
        "--quantity-tonnes": "5000",
        "--carrier": "GasCarrier",
        "--on": "2026-02-01",
    },
    "ef_shipment",
    "SHIP-01",
)


def ef_active_plant(run: Runner, code: str = "PLANT-01", **over: str) -> dict:  # type: ignore[type-arg]
    plant = ef_add_plant(run, code, **over)
    assert plant["status"] == "draft" and plant["capacity_tonnes_per_year"] > 0
    return ok(run, f"efplant status {code} active --on 2026-01-01")["ef_plant"]


def ef_active_loop(run: Runner, code: str = "LOOP-01", **over: str) -> dict:  # type: ignore[type-arg]
    ef_add_loop(run, code, **over)
    return ok(run, f"efloop status {code} active")["ef_loop"]


def ef_active_tank(run: Runner, code: str = "TNK-01", **over: str) -> dict:  # type: ignore[type-arg]
    ef_add_tank(run, code, **over)
    return ok(run, f"eftank status {code} active")["ef_tank"]


def ef_fill_tank(run: Runner, code: str = "MV-01", quantity: str = "8000") -> dict:  # type: ignore[type-arg]
    """Fill TNK-01 by a verified move; returns the tank payload."""
    status, payload, _ = run(
        "eftankmove",
        "add",
        code,
        "--tank",
        "TNK-01",
        "--kind",
        "fill",
        "--quantity-tonnes",
        quantity,
        "--occurred-on",
        "2026-01-10",
    )
    assert status == 0, payload
    ok(run, f"eftankmove status {code} verified --on 2026-01-11", actor="qa.lead")
    return ok(run, "eftank show TNK-01")["ef_tank"]


def ef_active_terminal(run: Runner, code: str = "TERM-01", **over: str) -> dict:  # type: ignore[type-arg]
    ef_add_terminal(run, code, **over)
    return ok(run, f"efterminal status {code} active --on 2026-01-01")["ef_terminal"]


def ef_active_contract(run: Runner, code: str = "CON-01", **over: str) -> dict:  # type: ignore[type-arg]
    ef_add_contract(run, code, **over)
    return ok(run, f"efcontract status {code} active")["ef_contract"]


def ef_active_safety(run: Runner, code: str = "SAFE-01", **over: str) -> dict:  # type: ignore[type-arg]
    ef_add_safety(run, code, **over)
    return ok(run, f"efsafety status {code} active --on 2026-01-05", actor="qa.lead")[
        "ef_safety_case"
    ]


def ef_verified_intensity(run: Runner, code: str = "INT-01", **over: str) -> dict:  # type: ignore[type-arg]
    ef_add_intensity(run, code, **over)
    return ok(run, f"efintensity status {code} verified --on 2026-02-05", actor="qa.lead")[
        "ef_intensity_record"
    ]


def ef_ready_plant(run: Runner) -> None:
    """Active plant, loop, filled tank, terminal, contract, safety,
    and verified January intensity: ready to load a shipment."""
    ef_active_plant(run)
    ef_active_loop(run)
    ef_active_tank(run)
    ef_fill_tank(run)
    ef_active_terminal(run)
    ef_active_contract(run)
    ef_active_safety(run)
    ef_verified_intensity(run)


# Retrofit factories: a 2000 m2 office using 400 MWh/yr baseline,
# audited at 380 MWh with 30% recommended saving, one insulation
# measure saving 80 MWh/yr for $40k, bundled in a $60k package
# targeting 15% (the measure alone estimates 20%).
rb_add_building = entity_factory(
    ("rbbuilding", "add"),
    {
        "--site": "SITE-01",
        "--name": "HeadOffice",
        "--kind": "office",
        "--floor-area-m2": "2000",
        "--year-built": "1998",
        "--baseline-energy-kwh": "400000",
        "--baseline-year": "2025",
        "--heating-fuel": "gas",
    },
    "retrofit_building",
    "BLD-01",
)
rb_add_audit = entity_factory(
    ("rbaudit", "add"),
    {
        "--building": "BLD-01",
        "--audit-level": "detailed",
        "--auditor": "EnergyAuditCo",
        "--audited-on": "2026-01-10",
        "--baseline-kwh": "380000",
        "--recommended-saving-percent": "30",
        "--cost-usd": "5000",
    },
    "retrofit_audit",
    "AUD-01",
)
rb_add_measure = entity_factory(
    ("rbmeasure", "add"),
    {
        "--building": "BLD-01",
        "--audit": "AUD-01",
        "--kind": "insulation",
        "--name": "WallInsulation",
        "--est-cost-usd": "40000",
        "--est-annual-saving-kwh": "80000",
        "--lifetime-years": "30",
    },
    "retrofit_measure",
    "MEA-01",
)
rb_add_package = entity_factory(
    ("rbpackage", "add"),
    {
        "--building": "BLD-01",
        "--name": "DeepRetrofit",
        "--target-saving-percent": "15",
        "--budget-usd": "60000",
    },
    "retrofit_package",
    "PKG-01",
)
rb_add_contractor = entity_factory(
    ("contractor", "add"),
    {
        "--name": "RetrofitBuilders",
        "--kind": "specialist",
        "--insurance-expiry-on": "2027-12-31",
    },
    "contractor",
    "CON-01",
)


def rb_active_building(run: Runner, code: str = "BLD-01", **over: str) -> dict:  # type: ignore[type-arg]
    rb_add_building(run, code, **over)
    return ok(run, f"rbbuilding status {code} active --on 2026-01-01")["retrofit_building"]


def rb_verified_audit(run: Runner, code: str = "AUD-01", **over: str) -> dict:  # type: ignore[type-arg]
    rb_add_audit(run, code, **over)
    return ok(run, f"rbaudit status {code} verified --on 2026-01-12", actor="qa.lead")[
        "retrofit_audit"
    ]


def rb_approved_measure(run: Runner, code: str = "MEA-01", **over: str) -> dict:  # type: ignore[type-arg]
    rb_add_measure(run, code, **over)
    return ok(run, f"rbmeasure status {code} approved --on 2026-01-15", actor="qa.lead")[
        "retrofit_measure"
    ]


def rb_approved_package(run: Runner, code: str = "PKG-01") -> dict:  # type: ignore[type-arg]
    """Active building, verified audit, approved measure bundled, approved."""
    rb_active_building(run)
    rb_verified_audit(run)
    rb_approved_measure(run)
    rb_add_package(run, code)
    ok(run, f"rbpackage measure-add {code} --measure MEA-01 --sequence 1")
    return ok(run, f"rbpackage status {code} approved --on 2026-01-20", actor="qa.lead")[
        "retrofit_package"
    ]


def rb_completed_package(run: Runner, code: str = "PKG-01") -> dict:  # type: ignore[type-arg]
    """Approved package installed by CON-01 for $42k and verified."""
    rb_approved_package(run, code)
    rb_add_contractor(run)
    ok(
        run,
        f"rbinstall add INS-01 --package {code} --contractor CON-01"
        " --starts-on 2026-02-01 --ends-on 2026-03-01",
    )
    ok(run, "rbinstall status INS-01 in_progress")
    ok(run, "rbinstall progress INS-01 --measures-completed 1")
    ok(
        run,
        "rbinstall status INS-01 completed --on 2026-02-20" " --actual-cost-usd 42000",
    )
    ok(run, "rbinstall status INS-01 verified --on 2026-02-25", actor="qa.lead")
    return ok(run, f"rbpackage show {code}")["retrofit_package"]


# CCUS factories: a 1000 t/day amine unit and a 1 Mt saline storage
# site at SITE-01, 500 t/day injection cap, 200 bar pressure limit.
ccus_add_unit = entity_factory(
    ("ccusunit", "add"),
    {
        "--site": "SITE-01",
        "--name": "CaptureOne",
        "--technology": "amine",
        "--capacity-tonnes-per-day": "1000",
        "--capture-target-percent": "90",
        "--min-load-percent": "40",
    },
    "ccus_capture_unit",
    "CU-01",
)
ccus_add_stock = entity_factory(
    ("ccussolvent", "add"),
    {
        "--unit": "CU-01",
        "--name": "AmineTank",
        "--kind": "amine_solvent",
        "--capacity-tonnes": "500",
        "--reorder-tonnes": "50",
        "--cost-usd-per-tonne": "1200",
    },
    "ccus_solvent_stock",
    "SOL-01",
)
ccus_add_storage = entity_factory(
    ("ccusstorage", "add"),
    {
        "--site": "SITE-01",
        "--name": "SalineStore",
        "--geology": "saline_aquifer",
        "--capacity-tonnes": "1000000",
        "--max-injection-tonnes-per-day": "500",
        "--max-pressure-bar": "200",
        "--permit-expires-on": "2040-01-01",
    },
    "ccus_storage_site",
    "STO-01",
)
ccus_add_well = entity_factory(
    ("ccuswell", "add"),
    {
        "--storage": "STO-01",
        "--name": "InjectorOne",
        "--max-rate-tonnes-per-day": "300",
        "--max-pressure-bar": "180",
        "--depth-m": "2500",
    },
    "ccus_injection_well",
    "IW-01",
)
ccus_add_route = entity_factory(
    ("ccusroute", "add"),
    {
        "--unit": "CU-01",
        "--storage": "STO-01",
        "--name": "PipelineOne",
        "--kind": "pipeline",
        "--max-consignment-tonnes": "800",
        "--length-km": "120",
        "--tariff-usd-per-tonne": "15",
        "--loss-target-percent": "1",
    },
    "ccus_transport_route",
    "RT-01",
)


def ccus_active_unit(run: Runner, code: str = "CU-01", **over: str) -> dict:  # type: ignore[type-arg]
    ccus_add_unit(run, code, **over)
    return ok(run, f"ccusunit status {code} active --on 2026-01-01")["ccus_capture_unit"]


def ccus_active_stock(run: Runner, code: str = "SOL-01", **over: str) -> dict:  # type: ignore[type-arg]
    ccus_add_stock(run, code, **over)
    return ok(run, f"ccussolvent status {code} active")["ccus_solvent_stock"]


def ccus_active_storage(run: Runner, code: str = "STO-01", **over: str) -> dict:  # type: ignore[type-arg]
    ccus_add_storage(run, code, **over)
    return ok(run, f"ccusstorage status {code} active --on 2026-01-01")["ccus_storage_site"]


def ccus_active_well(run: Runner, code: str = "IW-01", **over: str) -> dict:  # type: ignore[type-arg]
    ccus_add_well(run, code, **over)
    return ok(run, f"ccuswell status {code} active")["ccus_injection_well"]


def ccus_inject(
    run: Runner, code: str = "INJ-01", tonnes: str = "250", on: str = "2026-01-10"
) -> dict:  # type: ignore[type-arg]
    """One confirmed injection via IW-01; returns the storage payload."""
    ok(
        run,
        f"ccusinjection add {code} --well IW-01 --injected-on {on}"
        f" --quantity-tonnes {tonnes} --pressure-bar 150",
    )
    ok(run, f"ccusinjection status {code} confirmed --on {on}", actor="qa.lead")
    return ok(run, "ccusstorage show STO-01")["ccus_storage_site"]


# Second-life factories: a 100 kWh EV pack graded B at 78% SoH, its
# 25 kWh modules passing capacity tests at 19.5 kWh usable, a full
# repurposing line accepting grade C or better, and a 35 kWh batch.
sl_add_pack = entity_factory(
    ("slpack", "add"),
    {
        "--site": "SITE-01",
        "--source": "ev_fleet",
        "--chemistry": "nmc",
        "--manufacturer": "Acme",
        "--original-capacity-kwh": "100",
        "--module-count": "4",
        "--received-on": "2026-01-05",
        "--acquisition-cost-usd": "2000",
    },
    "sl_pack",
    "PACK-01",
)
sl_add_line = entity_factory(
    ("slline", "add"),
    {
        "--site": "SITE-01",
        "--name": "RepurposeOne",
        "--process": "full",
        "--daily-capacity-modules": "20",
        "--min-grade": "C",
    },
    "sl_line",
    "LINE-01",
)
sl_add_batch = entity_factory(
    ("slbatch", "add"),
    {
        "--line": "LINE-01",
        "--name": "BatchOne",
        "--application": "stationary_storage",
        "--target-capacity-kwh": "35",
        "--min-soh-percent": "70",
    },
    "sl_batch",
    "BATCH-01",
)


def sl_graded_pack(run: Runner, code: str = "PACK-01", **over: str) -> dict:  # type: ignore[type-arg]
    sl_add_pack(run, code, **over)
    ok(
        run,
        f"slgrade add GR-{code} --pack {code} --assessed-on 2026-01-06"
        " --measured-capacity-kwh 78 --resistance-milliohm 120 --cycle-count 900",
    )
    ok(run, f"slgrade status GR-{code} verified --on 2026-01-07", actor="qa.lead")
    return ok(run, f"slpack show {code}")["sl_pack"]


def sl_passed_module(
    run: Runner, code: str = "MOD-01", position: int = 1, pack: str = "PACK-01"
) -> dict:  # type: ignore[type-arg]
    ok(
        run,
        f"slmodule add {code} --pack {pack} --position {position} --nominal-kwh 25",
    )
    ok(
        run,
        f"sltest add TST-{code} --module {code} --kind capacity"
        " --tested-on 2026-01-08 --measured 19.5 --limit 15",
    )
    ok(run, f"sltest status TST-{code} verified --on 2026-01-09", actor="qa.lead")
    return ok(run, f"slmodule show {code}")["sl_module"]


def sl_active_line(run: Runner, code: str = "LINE-01", **over: str) -> dict:  # type: ignore[type-arg]
    sl_add_line(run, code, **over)
    return ok(run, f"slline status {code} active")["sl_line"]


def sl_certified_batch(run: Runner, code: str = "BATCH-01") -> dict:  # type: ignore[type-arg]
    """Graded pack, two passed modules, certified 39 kWh batch."""
    sl_graded_pack(run)
    sl_passed_module(run, "MOD-01", 1)
    sl_passed_module(run, "MOD-02", 2)
    sl_active_line(run)
    sl_add_batch(run, code)
    ok(run, f"slbatch status {code} in_progress")
    ok(run, f"slbatch module-add {code} --module MOD-01 --allocated-on 2026-01-10")
    ok(run, f"slbatch module-add {code} --module MOD-02 --allocated-on 2026-01-10")
    ok(run, f"slbatch status {code} completed")
    return ok(run, f"slbatch status {code} certified --on 2026-01-12", actor="qa.lead")["sl_batch"]


def sl_active_deployment(run: Runner, code: str = "DEP-01") -> dict:  # type: ignore[type-arg]
    sl_certified_batch(run)
    ok(
        run,
        f"sldeployment add {code} --batch BATCH-01 --site SITE-01"
        " --customer GridCo --contracted-capacity-kwh 35",
    )
    return ok(run, f"sldeployment status {code} active --on 2026-02-01")["sl_deployment"]


# SMR factories: a 77 MWe / 200 MWt PWR module at SITE-01 under an
# operating licence running 2026-2046.
smr_add_module = entity_factory(
    ("smrmodule", "add"),
    {
        "--site": "SITE-01",
        "--name": "ModuleOne",
        "--technology": "pwr",
        "--thermal-kw": "200000",
        "--electric-kw": "77000",
        "--design-life-years": "60",
        "--refuel-interval-days": "730",
    },
    "smr_module",
    "SMR-01",
)
smr_add_licence = entity_factory(
    ("smrlicence", "add"),
    {
        "--module": "SMR-01",
        "--kind": "operating",
        "--regulator": "NuclearRegulator",
        "--issued-on": "2026-01-01",
        "--expires-on": "2046-01-01",
    },
    "smr_licence",
    "LIC-01",
)
smr_add_core = entity_factory(
    ("smrcore", "add"),
    {"--module": "SMR-01", "--cycle-number": "1", "--target-burnup-mwd-per-tonne": "45000"},
    "smr_core",
    "CORE-01",
)
smr_add_assembly = entity_factory(
    ("smrfuel", "add"),
    {
        "--module": "SMR-01",
        "--enrichment-percent": "4.95",
        "--heavy-metal-kg": "450",
        "--decay-heat-kw": "2",
    },
    "smr_fuel_assembly",
    "FA-01",
)
smr_add_cask = entity_factory(
    ("smrcask", "add"),
    {
        "--module": "SMR-01",
        "--name": "CaskOne",
        "--kind": "dry_storage",
        "--capacity-assemblies": "2",
        "--heat-limit-kw": "5",
    },
    "smr_waste_cask",
    "CASK-01",
)
smr_add_monitor = entity_factory(
    ("smrradmon", "add"),
    {
        "--module": "SMR-01",
        "--name": "StackMonitor",
        "--kind": "stack",
        "--limit-micro-sv-per-hour": "100",
        "--sampling-interval-days": "7",
    },
    "smr_radiation_monitor",
    "RAD-01",
)


def smr_licensed_module(run: Runner, code: str = "SMR-01") -> dict:  # type: ignore[type-arg]
    """Module with an active operating licence, not yet operating."""
    smr_add_module(run, code)
    smr_add_licence(run)
    ok(run, "smrlicence status LIC-01 active --on 2026-01-01", actor="qa.lead")
    return ok(run, f"smrmodule show {code}")["smr_module"]


def smr_operating_module(run: Runner, code: str = "SMR-01") -> dict:  # type: ignore[type-arg]
    smr_licensed_module(run, code)
    ok(run, f"smrmodule status {code} commissioning --on 2026-01-02")
    return ok(run, f"smrmodule status {code} operating --on 2026-01-03")["smr_module"]


# Hydrogen network factories: a 100 bar, 100 t/day pipeline at
# SITE-01 with a 100-400 t linepack band and 99% purity spec, and
# a 1000 t working / 200 t cushion salt cavern on it.
h2n_add_pipeline = entity_factory(
    ("h2pipeline", "add"),
    {
        "--site": "SITE-01",
        "--name": "Backbone",
        "--design-pressure-bar": "100",
        "--max-flow-kg-per-day": "100000",
        "--length-km": "200",
        "--linepack-capacity-kg": "500000",
        "--linepack-min-kg": "100000",
        "--linepack-max-kg": "400000",
        "--min-purity-percent": "99",
        "--max-oxygen-ppm": "10",
    },
    "h2n_pipeline",
    "PIPE-01",
)
h2n_add_segment = entity_factory(
    ("h2segment", "add"),
    {
        "--pipeline": "PIPE-01",
        "--name": "NorthLeg",
        "--from-node": "Alpha",
        "--to-node": "Beta",
        "--length-km": "120",
        "--diameter-mm": "900",
        "--max-pressure-bar": "90",
        "--max-flow-kg-per-day": "80000",
        "--material": "carbon_steel",
    },
    "h2n_segment",
    "SEG-01",
)
h2n_add_cavern = entity_factory(
    ("h2cavern", "add"),
    {
        "--site": "SITE-01",
        "--pipeline": "PIPE-01",
        "--name": "SaltOne",
        "--working-capacity-kg": "1000000",
        "--cushion-kg": "200000",
        "--max-injection-kg-per-day": "50000",
        "--max-withdrawal-kg-per-day": "40000",
        "--min-pressure-bar": "40",
        "--max-pressure-bar": "180",
        "--depth-m": "1200",
    },
    "h2n_cavern",
    "CAV-01",
)
h2n_add_booking = entity_factory(
    ("h2booking", "add"),
    {
        "--pipeline": "PIPE-01",
        "--shipper": "ShipperOne",
        "--kind": "firm",
        "--capacity-kg-per-day": "60000",
        "--starts-on": "2026-02-01",
        "--ends-on": "2027-02-01",
        "--tariff-usd-per-tonne": "20",
    },
    "h2n_booking",
    "BK-01",
)


def h2n_active_pipeline(run: Runner, code: str = "PIPE-01", **over: str) -> dict:  # type: ignore[type-arg]
    h2n_add_pipeline(run, code, **over)
    return ok(run, f"h2pipeline status {code} active --on 2026-01-01")["h2n_pipeline"]


def h2n_active_segment(run: Runner, code: str = "SEG-01", **over: str) -> dict:  # type: ignore[type-arg]
    h2n_add_segment(run, code, **over)
    return ok(run, f"h2segment status {code} active")["h2n_segment"]


def h2n_active_cavern(run: Runner, code: str = "CAV-01", **over: str) -> dict:  # type: ignore[type-arg]
    h2n_add_cavern(run, code, **over)
    return ok(run, f"h2cavern status {code} active --on 2026-01-01")["h2n_cavern"]


def h2n_move(
    run: Runner,
    code: str,
    kind: str = "injection",
    kg: str = "50000",
    on: str = "2026-01-10",
    cavern: str = "CAV-01",
) -> dict:  # type: ignore[type-arg]
    """One confirmed cavern move; returns the cavern payload."""
    ok(
        run,
        f"h2cavernmove add {code} --cavern {cavern} --kind {kind}"
        f" --quantity-kg {kg} --occurred-on {on} --pressure-bar 100",
    )
    ok(run, f"h2cavernmove status {code} confirmed --on {on}", actor="qa.lead")
    return ok(run, f"h2cavern show {cavern}")["h2n_cavern"]


def h2n_fill_cavern(run: Runner, cavern: str = "CAV-01") -> dict:  # type: ignore[type-arg]
    """Inject 250 t over five days: 50 t above the 200 t cushion."""
    payload: dict = {}  # type: ignore[type-arg]
    for index in range(5):
        payload = h2n_move(run, f"FILL-{index + 1:02d}", on=f"2026-01-1{index}", cavern=cavern)
    return payload


# Virtual power plant factories: a 200/500 kW mixed portfolio at
# SITE-01 with the seeded 250 kW / 1000 kWh battery contracted at
# 200 kW / 800 kWh, so dispatch and bid bounds have exact headroom.
vpp_add_portfolio = entity_factory(
    ("vppportfolio", "add"),
    {
        "--site": "SITE-01",
        "--name": "NorthAgg",
        "--market-zone": "ZoneA",
        "--kind": "mixed",
        "--target-capacity-kw": "200",
        "--max-capacity-kw": "500",
        "--response-time-seconds": "30",
        "--availability-target-percent": "90",
    },
    "vpp_portfolio",
    "VPP-01",
)
vpp_add_enrollment = entity_factory(
    ("vppenrollment", "add"),
    {
        "--portfolio": "VPP-01",
        "--asset": "BAT-01",
        "--contracted-power-kw": "200",
        "--contracted-energy-kwh": "800",
        "--starts-on": "2026-01-01",
        "--ends-on": "2027-01-01",
    },
    "vpp_enrollment",
    "ENR-01",
)
vpp_add_signal = entity_factory(
    ("vppdispatch", "add"),
    {
        "--portfolio": "VPP-01",
        "--kind": "discharge",
        "--dispatch-on": "2026-02-01",
        "--start-minute": "600",
        "--duration-minutes": "60",
        "--requested-power-kw": "150",
    },
    "vpp_dispatch_signal",
    "SIG-01",
)
vpp_add_bid = entity_factory(
    ("vppbid", "add"),
    {
        "--portfolio": "VPP-01",
        "--market": "day_ahead",
        "--delivery-on": "2026-02-10",
        "--start-minute": "600",
        "--duration-minutes": "60",
        "--offered-power-kw": "100",
        "--price-usd-per-kwh": "0.20",
    },
    "vpp_market_bid",
    "BID-01",
)
vpp_add_baseline = entity_factory(
    ("vppbaseline", "add"),
    {
        "--portfolio": "VPP-01",
        "--baseline-on": "2026-02-01",
        "--method": "average_10_day",
        "--baseline-power-kw": "50",
        "--sample-count": "10",
        "--confidence-percent": "85",
    },
    "vpp_baseline",
    "BASE-01",
)
vpp_add_settlement = entity_factory(
    ("vppsettlement", "add"),
    {
        "--portfolio": "VPP-01",
        "--period-start": "2026-02-01",
        "--period-end": "2026-03-01",
        "--delivered-energy-kwh": "140",
        "--energy-price-usd-per-kwh": "0.20",
        "--capacity-payment-usd": "100",
        "--penalty-usd": "5",
    },
    "vpp_settlement",
    "SET-01",
)


def vpp_active_portfolio(run: Runner, code: str = "VPP-01", **over: str) -> dict:  # type: ignore[type-arg]
    vpp_add_portfolio(run, code, **over)
    return ok(run, f"vppportfolio status {code} active --on 2026-01-01")["vpp_portfolio"]


def vpp_active_enrollment(run: Runner, code: str = "ENR-01", **over: str) -> dict:  # type: ignore[type-arg]
    vpp_add_enrollment(run, code, **over)
    return ok(run, f"vppenrollment status {code} active")["vpp_enrollment"]


def vpp_ready(run: Runner) -> dict:  # type: ignore[type-arg]
    """Active VPP-01 meeting target with ENR-01 active; portfolio payload."""
    vpp_active_portfolio(run)
    vpp_active_enrollment(run)
    return ok(run, "vppportfolio show VPP-01")["vpp_portfolio"]


def vpp_completed_signal(
    run: Runner, code: str = "SIG-01", delivered_kw: str = "140", **over: str
) -> dict:  # type: ignore[type-arg]
    vpp_add_signal(run, code, **over)
    ok(run, f"vppdispatch status {code} acknowledged")
    return ok(
        run,
        f"vppdispatch status {code} completed --on 2026-02-01"
        f" --delivered-power-kw {delivered_kw}"
        f" --delivered-energy-kwh {delivered_kw}",
        actor="qa.lead",
    )["vpp_dispatch_signal"]


vpp_add_availability = entity_factory(
    ("vppavailability", "add"),
    {
        "--enrollment": "ENR-01",
        "--declared-on": "2026-02-01",
        "--available-power-kw": "180",
        "--available-energy-kwh": "700",
    },
    "vpp_availability",
    "AVL-01",
)
# Peer-to-peer trading factories: a midpoint community (5-30c band,
# 2% fee) at the seeded site, prosumer members with a bidirectional
# 5 kW meter, and 10 kWh offers/bids for 2026-02-01 10:00-14:00.
p2p_add_community = entity_factory(
    ("p2pcommunity", "add"),
    {
        "--site": "SITE-01",
        "--name": "VillageMarket",
        "--pricing-model": "midpoint",
        "--floor-price-usd-per-kwh": "0.05",
        "--ceiling-price-usd-per-kwh": "0.30",
        "--platform-fee-percent": "2",
        "--max-members": "10",
    },
    "p2p_community",
    "COM-01",
)
p2p_add_offer = entity_factory(
    ("p2poffer", "add"),
    {
        "--member": "MEM-01",
        "--delivery-on": "2026-02-01",
        "--start-hour": "10",
        "--end-hour": "14",
        "--quantity-kwh": "10",
        "--min-quantity-kwh": "1",
        "--price-usd-per-kwh": "0.12",
    },
    "p2p_offer",
    "OFF-01",
)
p2p_add_bid = entity_factory(
    ("p2pbid", "add"),
    {
        "--member": "MEM-02",
        "--delivery-on": "2026-02-01",
        "--start-hour": "10",
        "--end-hour": "14",
        "--quantity-kwh": "10",
        "--min-quantity-kwh": "1",
        "--price-usd-per-kwh": "0.16",
    },
    "p2p_bid",
    "BID-01",
)


def p2p_active_community(run: Runner, code: str = "COM-01", **over: str) -> dict:  # type: ignore[type-arg]
    p2p_add_community(run, code, **over)
    return ok(run, f"p2pcommunity status {code} active --on 2026-01-01")["p2p_community"]


def p2p_add_member(
    run: Runner,
    code: str = "MEM-01",
    role: str = "prosumer",
    credit: str = "100",
    community: str = "COM-01",
) -> dict:  # type: ignore[type-arg]
    return ok(
        run,
        f"p2pmember add {code} --community {community} --name Member{code}"
        f" --kind household --role {role} --credit-limit-usd {credit}",
    )["p2p_member"]


def p2p_active_member(
    run: Runner,
    code: str = "MEM-01",
    role: str = "prosumer",
    credit: str = "100",
    direction: str = "bidirectional",
    capacity_kw: str = "5",
) -> dict:  # type: ignore[type-arg]
    p2p_add_member(run, code, role=role, credit=credit)
    member = ok(run, f"p2pmember status {code} active --on 2026-01-02")["p2p_member"]
    ok(
        run,
        f"p2pmeter add MTR-{code} --member {code} --name Meter{code}"
        f" --direction {direction} --capacity-kw {capacity_kw}",
    )
    ok(run, f"p2pmeter status MTR-{code} active --on 2026-01-02")
    return member


# Floating-solar factories: a 10 ha reservoir at SITE-01 capped at
# 40% coverage with a 10-14 m level band, a 500 kW array of 1000
# 500 W modules on 8000 m2, a 50 kN anchor line and a workboat.
fpv_add_reservoir = entity_factory(
    ("fpvreservoir", "add"),
    {
        "--site": "SITE-01",
        "--name": "LakeOne",
        "--kind": "reservoir",
        "--surface-area-m2": "100000",
        "--max-coverage-percent": "40",
        "--min-level-m": "10",
        "--max-level-m": "14",
        "--max-depth-m": "20",
    },
    "fpv_reservoir",
    "RES-01",
)
fpv_add_array = entity_factory(
    ("fpvarray", "add"),
    {
        "--reservoir": "RES-01",
        "--name": "BlockA",
        "--module-count": "1000",
        "--module-rated-w": "500",
        "--float-count": "500",
        "--footprint-m2": "8000",
        "--tilt-deg": "5",
        "--azimuth-deg": "180",
    },
    "fpv_array",
    "ARR-01",
)
fpv_add_mooring = entity_factory(
    ("fpvmooring", "add"),
    {
        "--array": "ARR-01",
        "--kind": "anchor_line",
        "--anchor-type": "deadweight",
        "--rated-load-kn": "50",
        "--line-length-m": "30",
    },
    "fpv_mooring",
    "MOOR-01",
)
fpv_add_boat = entity_factory(
    ("fpvboat", "add"),
    {
        "--reservoir": "RES-01",
        "--name": "TenderOne",
        "--kind": "workboat",
        "--crew-capacity": "6",
        "--max-wave-m": "0.5",
    },
    "fpv_boat",
    "BOAT-01",
)


def fpv_active_reservoir(run: Runner, code: str = "RES-01", **over: str) -> dict:  # type: ignore[type-arg]
    fpv_add_reservoir(run, code, **over)
    return ok(run, f"fpvreservoir status {code} active --on 2026-01-01")["fpv_reservoir"]


def fpv_active_array(run: Runner, code: str = "ARR-01", **over: str) -> dict:  # type: ignore[type-arg]
    """Active reservoir + array held by one active mooring."""
    fpv_active_reservoir(run)
    fpv_add_array(run, code, **over)
    fpv_add_mooring(run, **{"--array": code})
    ok(run, "fpvmooring status MOOR-01 active")
    return ok(run, f"fpvarray status {code} active")["fpv_array"]


def fpv_active_boat(run: Runner, code: str = "BOAT-01", **over: str) -> dict:  # type: ignore[type-arg]
    fpv_add_boat(run, code, **over)
    return ok(run, f"fpvboat status {code} active")["fpv_boat"]


# Desalination factories: a 10000 m3/day seawater RO plant at
# SITE-01 (45% recovery, 3 kWh/m3 SEC target), a 6000 m3/day train
# and a 15000 m3/day diffuser outfall.
des_add_plant = entity_factory(
    ("desplant", "add"),
    {
        "--site": "SITE-01",
        "--name": "AquaOne",
        "--kind": "seawater_ro",
        "--feed-source": "sea",
        "--design-capacity-m3-day": "10000",
        "--recovery-target-percent": "45",
        "--sec-target-kwh-m3": "3",
        "--max-brine-salinity-mg-l": "70000",
    },
    "des_plant",
    "DES-01",
)
des_add_train = entity_factory(
    ("destrain", "add"),
    {
        "--plant": "DES-01",
        "--name": "TrainOne",
        "--kind": "ro",
        "--capacity-m3-day": "6000",
        "--vessel-count": "40",
        "--max-pressure-bar": "80",
    },
    "des_train",
    "TR-01",
)
des_add_outfall = entity_factory(
    ("desoutfall", "add"),
    {
        "--plant": "DES-01",
        "--name": "OutfallOne",
        "--kind": "diffuser",
        "--max-brine-m3-day": "15000",
        "--diffuser-ports": "20",
        "--min-dilution": "10",
    },
    "des_outfall",
    "OUT-01",
)


def des_active_plant(run: Runner, code: str = "DES-01", **over: str) -> dict:  # type: ignore[type-arg]
    des_add_plant(run, code, **over)
    return ok(run, f"desplant status {code} active --on 2026-01-01")["des_plant"]


def des_active_train(run: Runner, code: str = "TR-01", **over: str) -> dict:  # type: ignore[type-arg]
    """Active plant + active train."""
    des_active_plant(run)
    des_add_train(run, code, **over)
    return ok(run, f"destrain status {code} active")["des_train"]


# Wind blade repair (round 66): one wind site, one turbine, blades.
def wr_site_turbine(run: Runner) -> None:
    ok(run, "site add WIND-01 --name Ridge --kind wind --grid-limit-kw 10000")
    ok(
        run,
        "asset add WT-01 --site WIND-01 --kind wind_turbine" " --name Turbine1 --rated-kw 3000",
    )


wr_add_blade = entity_factory(
    ("blade", "add"),
    {
        "--asset": "WT-01",
        "--position": "1",
        "--serial": "SN1",
        "--model": "V112",
        "--length-m": "54.65",
        "--root-diameter-m": "2.3",
        "--mass-kg": "6500",
        "--design-life-years": "20",
        "--installed-on": "2010-06-01",
    },
    "blade",
    "BL-01",
)

wr_add_inspection = entity_factory(
    ("bladeinspect", "add"),
    {
        "--blade": "BL-01",
        "--method": "drone",
        "--inspected-on": "2026-01-10",
        "--inspector": "tech.a",
        "--coverage-percent": "95",
        "--findings-count": "2",
        "--wind-ms": "8.5",
        "--crew-count": "2",
    },
    "blade_inspection",
    "IN-01",
)

wr_add_damage = entity_factory(
    ("bladedamage", "add"),
    {
        "--blade": "BL-01",
        "--damage-class": "leading_edge_erosion",
        "--severity": "major",
        "--radial-m": "40",
        "--length-m": "3.5",
        "--width-m": "0.2",
        "--reported-on": "2026-01-12",
        "--due-on": "2026-06-01",
    },
    "blade_damage",
    "DM-01",
)

wr_add_campaign = entity_factory(
    ("repaircampaign", "add"),
    {
        "--site": "WIND-01",
        "--name": "Spring",
        "--kind": "repair",
        "--contractor": "BladeCo",
        "--starts-on": "2026-03-01",
        "--ends-on": "2026-05-31",
        "--budget-usd": "50000",
    },
    "repair_campaign",
    "RC-01",
)

wr_add_job = entity_factory(
    ("repairjob", "add"),
    {
        "--campaign": "RC-01",
        "--damage": "DM-01",
        "--technique": "lep_shell",
        "--planned-start-on": "2026-03-10",
        "--planned-end-on": "2026-03-20",
        "--estimated-usd": "12000",
    },
    "repair_job",
    "RJ-01",
)


def wr_active_blade(run: Runner, code: str = "BL-01", **over: str) -> dict:  # type: ignore[type-arg]
    wr_site_turbine(run)
    wr_add_blade(run, code, **over)
    return ok(run, f"blade status {code} active")["blade"]


def wr_verified_inspection(run: Runner, code: str = "IN-01", **over: str) -> dict:  # type: ignore[type-arg]
    wr_add_inspection(run, code, **over)
    return ok(run, f"bladeinspect status {code} verified --on 2026-01-11", actor="ops.two")[
        "blade_inspection"
    ]


def wr_assessed_damage(run: Runner, code: str = "DM-01", **over: str) -> dict:  # type: ignore[type-arg]
    wr_add_damage(run, code, **over)
    return ok(run, f"bladedamage status {code} assessed")["blade_damage"]


def wr_approved_campaign(run: Runner, code: str = "RC-01", **over: str) -> dict:  # type: ignore[type-arg]
    wr_add_campaign(run, code, **over)
    return ok(run, f"repaircampaign status {code} approved --on 2026-02-01", actor="ops.two")[
        "repair_campaign"
    ]


# BESS fire safety (round 67): seeded BAT-01 is 1000 kWh at SITE-01.
bf_add_enclosure = entity_factory(
    ("bfenclosure", "add"),
    {
        "--asset": "BAT-01",
        "--name": "Container1",
        "--chemistry": "lfp",
        "--rack-count": "10",
        "--capacity-kwh": "800",
        "--separation-m": "3.5",
        "--fire-rating-minutes": "60",
        "--commissioned-on": "2025-06-01",
    },
    "bf_enclosure",
    "ENC-01",
)

bf_add_suppression = entity_factory(
    ("bfsuppression", "add"),
    {
        "--enclosure": "ENC-01",
        "--kind": "clean_agent",
        "--agent-kg": "120",
        "--coverage-percent": "95",
        "--discharge-seconds": "30",
        "--installed-on": "2025-06-15",
        "--last-test-on": "2026-01-15",
    },
    "bf_suppression",
    "SUP-01",
)

bf_add_thermal = entity_factory(
    ("bfthermal", "add"),
    {
        "--enclosure": "ENC-01",
        "--source": "cell_sensor",
        "--detected-on": "2026-02-01",
        "--rack-ref": "RACK-3",
        "--peak-temp-c": "92.5",
        "--rise-c-min": "3.0",
        "--severity": "major",
    },
    "bf_thermal_event",
    "TH-01",
)

bf_add_gas = entity_factory(
    ("bfgas", "add"),
    {
        "--enclosure": "ENC-01",
        "--gas": "hydrogen",
        "--sensor": "GS-1",
        "--sampled-on": "2026-02-01",
        "--concentration-ppm": "450",
        "--threshold-ppm": "1000",
    },
    "bf_gas_reading",
    "GAS-01",
)

bf_add_drill = entity_factory(
    ("bfdrill", "add"),
    {
        "--enclosure": "ENC-01",
        "--kind": "evacuation",
        "--scheduled-on": "2026-03-01",
        "--participants": "12",
        "--duration-minutes": "45",
        "--evacuation-seconds": "240",
        "--outcome": "pass",
    },
    "bf_drill",
    "DR-01",
)

bf_add_incident = entity_factory(
    ("bfincident", "add"),
    {
        "--enclosure": "ENC-01",
        "--occurred-on": "2026-02-02",
        "--cause": "cell_failure",
        "--severity": "major",
        "--damage-usd": "25000",
        "--downtime-h": "72.5",
    },
    "bf_incident",
    "INC-01",
)

bf_add_insurance = entity_factory(
    ("bfinsurance", "add"),
    {
        "--enclosure": "ENC-01",
        "--insurer": "AcmeMutual",
        "--inspected-on": "2026-01-20",
        "--score-percent": "82",
        "--findings-count": "5",
        "--critical-count": "1",
        "--premium-usd": "18000",
    },
    "bf_insurance_inspection",
    "INS-01",
)


def bf_active_enclosure(run: Runner, code: str = "ENC-01", **over: str) -> dict:  # type: ignore[type-arg]
    bf_add_enclosure(run, code, **over)
    return ok(run, f"bfenclosure status {code} active")["bf_enclosure"]


def bf_active_suppression(run: Runner, code: str = "SUP-01", **over: str) -> dict:  # type: ignore[type-arg]
    bf_add_suppression(run, code, **over)
    return ok(run, f"bfsuppression status {code} active")["bf_suppression"]


# Grid interconnection queue (round 68): one solar site, queued requests.
def ix_site(run: Runner) -> None:
    ok(run, "site add SOL-01 --name Field --kind solar --grid-limit-kw 10000")


ix_add_request = entity_factory(
    ("ixrequest", "add"),
    {
        "--site": "SOL-01",
        "--applicant": "Acme",
        "--technology": "solar",
        "--capacity-kw": "5000",
        "--export-kw": "4500",
        "--voltage-kv": "33",
        "--poi": "NorthGate",
        "--cluster": "C1",
        "--submitted-on": "2026-01-05",
        "--target-cod-on": "2027-06-01",
    },
    "ix_request",
    "IX-01",
)

ix_add_deposit = entity_factory(
    ("ixdeposit", "add"),
    {
        "--request": "IX-01",
        "--kind": "application",
        "--amount-usd": "10000",
        "--due-on": "2026-01-20",
    },
    "ix_deposit",
    "DEP-01",
)

ix_add_study = entity_factory(
    ("ixstudy", "add"),
    {
        "--request": "IX-01",
        "--kind": "feasibility",
        "--started-on": "2026-02-01",
        "--due-on": "2026-03-01",
        "--cost-usd": "25000",
    },
    "ix_study",
    "ST-01",
)


def ix_queued_request(run: Runner, code: str = "IX-01", **over: str) -> dict:  # type: ignore[type-arg]
    """Site + request with paid application deposit, submitted."""
    ix_site(run)
    ix_add_request(run, code, **over)
    ix_add_deposit(run, f"DEP-{code[-2:]}", **{"--request": code})
    ok(run, f"ixdeposit status DEP-{code[-2:]} paid --on 2026-01-15")
    return ok(run, f"ixrequest status {code} submitted")["ix_request"]


def ix_completed_study(
    run: Runner, code: str, kind: str, request: str = "IX-01"
) -> dict:  # type: ignore[type-arg]
    ix_add_study(run, code, **{"--request": request, "--kind": kind})
    ok(run, f"ixstudy status {code} in_progress")
    return ok(run, f"ixstudy status {code} completed --on 2026-02-20", actor="ops.two")[
        "ix_study"
    ]
