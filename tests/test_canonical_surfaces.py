"""One canonical implementation per behaviour, one registration path.

Round 96 deleted seven unreachable duplicate modules left behind by
parallel splits. These tests pin the surviving surfaces so the
consolidation cannot silently fork again:

- re-exported names are the *same objects* as the canonical module's,
  not a second copy with the same name;
- grade/contract behaviour is defined in the canonical module, not
  redefined in a lookalike;
- every command group registers exactly once, against the command
  surface snapshot (440 groups, 2,062 leaves at v0.97.0, after the
  tidal lagoon groups landed). A future round that adds commands
  updates the snapshot deliberately.
- every command group registers exactly once, and the command
  surface is unchanged by deleting the duplicate VPP market
  registrar. A future round that adds commands updates the
  snapshot deliberately (96 registrars, 458 groups, 2,138 leaves
  at v1.3.0, after the offshore substation export cable groups;
  the v1.1.0 snapshot undercounted one registrar).
  snapshot deliberately (98 registrars, 468 groups, 2,180 leaves
  at v1.6.0, after the grid thermal storage groups).
  surface snapshot (100 registrars, 478 groups, 2,222 leaves at
  v1.9.0, after the wave-energy converter groups; the merged
  v1.8.0 base already carried 99/473/2,201 against the stale
  98/468/2,180 snapshot). A future round that adds commands
  updates the snapshot deliberately.
  surface snapshot (98 registrars, 468 groups, 2,180 leaves at
  v1.7.0, after the guarantees-of-origin registry groups;
  100 registrars, 478 groups, 2,222 leaves at v1.10.0, after the
  solar-forecasting irradiance sensor network groups). A future
  round that adds commands updates the snapshot deliberately.
  Recaptured at v1.12.0 after the CSP tower groups (the v1.11.0
  base already carried 101/483/2,243 against the stale snapshot):
  102 registrars, 487 groups, 2,260 leaves.
  solar-forecasting irradiance sensor network groups;
  102 registrars, 488 groups, 2,264 leaves at v1.13.0, after the
  enhanced geothermal stimulation groups). A future round that
  adds commands updates the snapshot deliberately.
  Recaptured at v1.15.0 after the offshore foundation scour
  groups (the v1.14.0 base already carried 103/492/2,281
  against the stale snapshot): 104 registrars, 496 groups,
  2,298 leaves.
  enhanced geothermal stimulation groups; recaptured at v1.16.0
  after the gigafactory formation groups, on a base already
  carrying 103/492/2,281: 104 registrars, 496 groups, 2,298
  leaves). Recaptured at v1.18.0 after the green-steel hydrogen
  DRI groups, on a base already carrying 105/500/2,315:
  106 registrars, 504 groups, 2,332 leaves. A future round
  that adds commands updates the snapshot deliberately.
  leaves). A future round that adds commands updates the
  snapshot deliberately.
  Recaptured at v1.19.0 after the direct air capture sorbent
  groups (the v1.17.0 base already carried 105/500/2,315
  against the stale 104/496/2,298 snapshot): 106 registrars,
  504 groups, 2,332 leaves. Recaptured at v1.21.0 after the
  SAF e-kerosene groups, on a base already carrying
  107/508/2,349: 108 registrars, 512 groups, 2,366 leaves.
  504 groups, 2,332 leaves. Recaptured at v1.22.0 after the
  industrial heat-pump fleet groups (the v1.20.0 base already
  carried 107/508/2,349): 108 registrars, 512 groups,
  2,366 leaves. Recaptured at v1.24.0 after the green cement
  kiln electrification groups (the v1.23.0 base already carried
  109/516/2,383): 110 registrars, 520 groups, 2,400 leaves.
  2,366 leaves. Recaptured at v1.25.0 after the green-
  corridor bunkering groups: 110 registrars, 520 groups,
  2,400 leaves. Recaptured at v1.27.0 after the data-centre
  waste-heat recovery groups: 112 registrars, 528 groups,
  2,434 leaves.
  2,400 leaves. Recaptured at v1.28.0 after the CO2-cured
  concrete groups: 112 registrars, 528 groups, 2,434 leaves.
  Recaptured at v1.31.0 after the battery-swap station
  groups: 114 registrars, 536 groups, 2,468 leaves.
  Recaptured at v1.33.0 after the perovskite tandem
  pilot-line groups: 116 registrars, 544 groups, 2,502 leaves.
  Recaptured at v1.34.0 after the ammonia corridor terminal
  groups: 116 registrars, 544 groups, 2,502 leaves.
  Recaptured for ``crew compliance``: the merged base already
  carried 117/549/2,521 against the stale 117/548/2,519 snapshot;
  the new read-only leaf makes 117 registrars, 549 groups, 2,522
  leaves.
  leaves. Recaptured for ``meter quality``, ``work backlog`` and
  ``permit aging``: each new read-only leaf in an existing group
  makes 117 registrars, 549 groups, 2,527 leaves. Recaptured for
  ``inspection aging``, ``contract horizon`` and ``fault aging``:
  each new read-only leaf in an existing group makes 117
  registrars, 549 groups, 2,530 leaves. Recaptured for
  ``asset age``, ``site headroom`` and ``tariff coverage``: 117
  registrars, 549 groups, 2,533 leaves. Recaptured for
  ``battery health``, ``forecast accuracy`` and
  ``curtailment loss``: 117 registrars, 549 groups, 2,536 leaves.
  Recaptured for ``instruction compliance``, ``settlement
  reconcile`` and ``part stock-health``: 117 registrars, 549
  groups, 2,539 leaves.
  Recaptured for ``battery adherence``, ``weather impact`` and
  ``cost variance``: 117 registrars, 549 groups, 2,542 leaves.
  Recaptured for ``contract sla``, ``site balance`` and
  ``crew utilisation``: 117 registrars, 549 groups, 2,545
  leaves.
  Recaptured for ``availability loss``, ``warranty exposure``
  and ``carbon avoided``: 117 registrars, 550 groups, 2,548
  leaves.
  Recaptured for ``asset degradation`` and ``revenue
  quality``: 117 registrars, 551 groups, 2,550 leaves.
  Recaptured for ``safety trend``, ``lease obligations`` and
  ``grid queue``: 117 registrars, 552 groups, 2,553 leaves.
  Recaptured for ``inverter efficiency`` and ``solar
  soiling``: 118 registrars, 554 groups, 2,555 leaves.
  Recaptured for ``turbine performance``, ``battery
  arbitrage`` and ``ev session-quality``: 119 registrars, 555
  groups, 2,558 leaves.
  Recaptured for ``georeport performance``, ``purchase cycle`` and
  ``maintenance effectiveness``: 119 registrars, 556 groups,
  2,561 leaves.
"""

from __future__ import annotations

import argparse

import pytest

from solvara import (
    fpv_arrays,
    fpv_equipment,
    secondlife_commercial,
    secondlife_modules,
    secondlife_packs,
    secondlife_tests,
    secondlife_warranty,
)
from solvara.cli import REGISTRARS, build_parser

# (re-exporting module, canonical module, names that must be identical)
REEXPORTS = (
    (
        fpv_arrays,
        fpv_equipment,
        (
            "MOORING_KINDS",
            "ANCHOR_TYPES",
            "INVERTER_PLATFORMS",
            "present_mooring",
            "add_mooring",
            "present_inverter",
            "add_inverter",
        ),
    ),
    (
        secondlife_packs,
        secondlife_modules,
        (
            "MODULE_STATUSES",
            "MODULE_TRANSITIONS",
            "present_module",
            "add_module",
            "get_module",
            "list_modules",
            "set_module_status",
        ),
    ),
    (
        secondlife_packs,
        secondlife_tests,
        (
            "TEST_KINDS",
            "TEST_STATUSES",
            "TEST_TRANSITIONS",
            "present_test",
            "add_test",
            "get_test",
            "list_tests",
            "set_test_status",
        ),
    ),
    (
        secondlife_commercial,
        secondlife_warranty,
        (
            "present_warranty",
            "add_warranty",
            "get_warranty",
            "list_warranties",
            "set_warranty_status",
            "CLAIM_KINDS",
            "CLAIM_STATUSES",
            "CLAIM_TRANSITIONS",
            "WARRANTY_STATUSES",
            "WARRANTY_TRANSITIONS",
            "claim_row",
            "warranty_row",
            "add_claim",
            "get_claim",
            "list_claims",
            "set_claim_status",
        ),
    ),
)


@pytest.mark.parametrize(
    ("surface", "canonical", "names"),
    REEXPORTS,
    ids=[f"{s.__name__}-from-{c.__name__}" for s, c, _ in REEXPORTS],
)
def test_reexports_are_the_canonical_objects(
    surface: object, canonical: object, names: tuple[str, ...]
) -> None:
    for name in names:
        assert getattr(surface, name) is getattr(canonical, name), (
            f"{surface.__name__}.{name} is a copy, not "  # type: ignore[attr-defined]
            f"{canonical.__name__}.{name}"  # type: ignore[attr-defined]
        )


def test_grade_behaviour_is_defined_in_packs() -> None:
    """The deleted secondlife_grades/grading copies redefined these."""
    for name in ("add_grade", "set_grade_status", "grade_for_soh", "grade_rank"):
        func = getattr(secondlife_packs, name)
        assert func.__module__ in {
            "solvara.secondlife_packs",
            "solvara.secondlife_packs_records",
            "solvara.validate",
        }, name


def test_contract_behaviour_is_defined_in_commercial() -> None:
    """The deleted secondlife_contracts copy redefined these."""
    for name in ("add_contract", "present_contract", "get_contract"):
        func = getattr(secondlife_commercial, name)
        assert func.__module__ == "solvara.secondlife_commercial", name


def test_warranty_and_claim_behaviour_is_defined_in_warranty() -> None:
    """The deleted secondlife_claims copy redefined the claim half."""
    for name in ("add_warranty", "add_claim", "set_claim_status"):
        func = getattr(secondlife_warranty, name)
        assert func.__module__ in {
            "solvara.secondlife_warranty",
            "solvara.secondlife_warranty_records",
        }, name


def test_mooring_and_inverter_behaviour_is_defined_in_equipment() -> None:
    """The deleted fpv_gear/fpv_moorings copies redefined these."""
    for name in ("add_mooring", "add_inverter", "present_mooring", "present_inverter"):
        func = getattr(fpv_equipment, name)
        assert func.__module__ == "solvara.fpv_equipment", name


def _command_groups() -> dict[str, argparse.ArgumentParser]:
    parser = build_parser()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    raise AssertionError("parser has no subcommands")


def test_every_command_group_registers_exactly_once() -> None:
    groups = _command_groups()
    # argparse would silently shadow a duplicate registration, so
    # compare against the registrar count and the known snapshot.
    assert len(REGISTRARS) == 119
    assert len(groups) == 556
    leaves = 0
    for group in groups.values():
        for action in group._actions:
            if isinstance(action, argparse._SubParsersAction):
                leaves += len(action.choices)
    assert leaves == 2561


@pytest.mark.parametrize(
    "group",
    [
        # VPP market groups: cli_vpp + cli_vpp_ops, not cli_vpp_market.
        "vppportfolio",
        "vppenrollment",
        "vppdispatch",
        "vppbid",
        "vppbaseline",
        "vppavailability",
        "vppsettlement",
        # Second-life groups served by the canonical modules.
        "slpack",
        "slgrade",
        "slmodule",
        "sltest",
        "slcontract",
        "slwarranty",
        "slclaim",
        # FPV equipment groups served by fpv_equipment.
        "fpvmooring",
        "fpvinverter",
        # Tidal lagoon groups served by the tlag modules.
        "tlaglagoon",
        "tlagturbine",
        "tlagsluice",
        "tlagcycle",
    ],
)
def test_consolidated_command_groups_exist(group: str) -> None:
    assert group in _command_groups()


def test_registrars_are_unique() -> None:
    assert len(set(REGISTRARS)) == len(REGISTRARS)
    modules = [register.__module__ for register in REGISTRARS]
    assert len(set(modules)) == len(modules), "a registrar module registered twice"
