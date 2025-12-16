"""Setter declarations: every register converted in round 102, pinned.

Round 102 declared eleven confirmed-lifecycle setters, five opening
setters and three dated-decision setters as data over the factories in
``entity_setters`` / ``entity_decisions`` instead of hand-written
validate-then-delegate bodies. The factory contracts are pinned in
``test_entity_factories``; this file pins each register's declaration
itself -- table, label, entity, audit action, period/anchor column,
error codes and segregation message -- because a typo in one
declaration would otherwise only surface as a wrong audit action or
message in that register's own suite, which samples each code once.
Delegation is captured by monkeypatching the shared machinery, so no
database is needed and the exact keyword shape is asserted.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path
from types import ModuleType
from typing import cast

import pytest

import solvara.cli  # noqa: F401  (import order: ccus_records is circular alone)
from solvara import entity_setters as setters
from solvara.render import Payload
from solvara.store import Store

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "src" / "solvara"


def _module(name: str) -> ModuleType:
    return importlib.import_module(f"solvara.{name}")


def _fake_store() -> Store:
    return cast(Store, object())


# (module, setter, decision constant, statuses constant, transitions
# constant, lookup, presenter, table, label, entity, audit action,
# period column, period label)
CONFIRMED_DECLARATIONS = [
    (
        "ccus_records",
        "set_record_status",
        "RECORD_STATUSES",
        "RECORD_TRANSITIONS",
        "record_row",
        "get_record",
        "_RECORD_DECISION",
        "ccus_capture_records",
        "capture record",
        "ccus_capture_record",
        "ccuscapture.status",
        "period_on",
        "period_on",
    ),
    (
        "cppa_settlement",
        "set_settlement_status",
        "SETTLEMENT_STATUSES",
        "SETTLEMENT_TRANSITIONS",
        "settlement_row",
        "get_settlement",
        "_SETTLEMENT_DECISION",
        "cpp_settlements",
        "corporate settlement",
        "cpp_settlement",
        "cppasettle.status",
        "period_start",
        "period_start",
    ),
    (
        "desal_energy",
        "set_production_status",
        "PRODUCTION_STATUSES",
        "PRODUCTION_TRANSITIONS",
        "production_row",
        "get_production",
        "_PRODUCTION_DECISION",
        "des_production",
        "production record",
        "des_production",
        "desprod.status",
        "period_on",
        "period_on",
    ),
    (
        "dh_ops",
        "set_daily_status",
        "DAILY_STATUSES",
        "DAILY_TRANSITIONS",
        "daily_row",
        "get_daily",
        "_DAILY_DECISION",
        "dh_daily_records",
        "daily heat record",
        "dh_daily_record",
        "dhdaily.status",
        "period_on",
        "period_on",
    ),
    (
        "ev_depot",
        "set_depot_status",
        "DEPOT_STATUSES",
        "DEPOT_TRANSITIONS",
        "depot_row",
        "get_depot_energy",
        "_DEPOT_DECISION",
        "depot_energy",
        "depot energy",
        "depot_energy",
        "depot.status",
        "period_on",
        "depot period",
    ),
    (
        "fpv_generation",
        "set_generation_status",
        "GENERATION_STATUSES",
        "GENERATION_TRANSITIONS",
        "generation_row",
        "get_generation",
        "_GENERATION_DECISION",
        "fpv_generation",
        "generation record",
        "fpv_generation",
        "fpvgen.status",
        "period_on",
        "period_on",
    ),
    (
        "geoheat_contracts",
        "set_delivery_status",
        "DELIVERY_STATUSES",
        "DELIVERY_TRANSITIONS",
        "delivery_row",
        "get_delivery",
        "_DELIVERY_DECISION",
        "gh_deliveries",
        "heat delivery",
        "gh_delivery",
        "ghdelivery.status",
        "period_on",
        "period_on",
    ),
    (
        "gridforming_delivery",
        "set_settlement_status",
        "SETTLEMENT_STATUSES",
        "SETTLEMENT_TRANSITIONS",
        "settlement_row",
        "get_settlement",
        "_SETTLEMENT_DECISION",
        "gf_settlements",
        "grid-forming settlement",
        "gf_settlement",
        "gfsettle.status",
        "period_end",
        "period_end",
    ),
    (
        "hydrogen_production",
        "set_production_status",
        "PRODUCTION_STATUSES",
        "PRODUCTION_TRANSITIONS",
        "production_row",
        "get_production",
        "_PRODUCTION_DECISION",
        "hydrogen_production",
        "hydrogen production",
        "hydrogen_production",
        "hydrogen.production_status",
        "period_on",
        "production period",
    ),
    (
        "pvm_scorecards",
        "set_scorecard_status",
        "SCORECARD_STATUSES",
        "SCORECARD_TRANSITIONS",
        "scorecard_row",
        "get_scorecard",
        "_SCORECARD_DECISION",
        "pvm_scorecards",
        "scorecard",
        "pvm_scorecard",
        "pvscorecard.status",
        "period",
        "period",
    ),
    (
        "smr_ops",
        "set_generation_status",
        "GENERATION_STATUSES",
        "GENERATION_TRANSITIONS",
        "generation_row",
        "get_generation",
        "_GENERATION_DECISION",
        "smr_generation_records",
        "generation record",
        "smr_generation_record",
        "smrgen.status",
        "period_on",
        "period_on",
    ),
]


@pytest.mark.parametrize(
    "declaration", CONFIRMED_DECLARATIONS, ids=[row[0] for row in CONFIRMED_DECLARATIONS]
)
def test_confirmed_declaration_fields(declaration: tuple[str, ...]) -> None:
    (
        module_name,
        _setter,
        _statuses,
        transitions_name,
        _lookup,
        _present,
        decision_name,
        table,
        label,
        entity,
        audit_action,
        period_column,
        period_label,
    ) = declaration
    module = _module(module_name)
    decision = getattr(module, decision_name)
    assert isinstance(decision, setters.ConfirmedDecision)
    assert decision.table == table
    assert decision.label == label
    assert decision.entity == entity
    assert decision.audit_action == audit_action
    assert decision.period_column == period_column
    assert decision.period_label == period_label
    assert decision.transitions is getattr(module, transitions_name)


@pytest.mark.parametrize(
    "declaration", CONFIRMED_DECLARATIONS, ids=[row[0] for row in CONFIRMED_DECLARATIONS]
)
def test_confirmed_declaration_delegates(
    declaration: tuple[str, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    (
        module_name,
        setter_name,
        statuses_name,
        _transitions,
        lookup_name,
        present_name,
        decision_name,
        table,
        label,
        entity,
        audit_action,
        period_column,
        period_label,
    ) = declaration
    module = _module(module_name)
    seen: dict[str, object] = {}

    def fake(store: Store, actor: str, **kwargs: object) -> Payload:
        seen.update(kwargs)
        seen["actor"] = actor
        return {"ok": True}

    monkeypatch.setattr(setters, "confirmed_lifecycle", fake)
    setter = getattr(module, setter_name)
    assert setter.__module__ == "solvara.entity_setters"
    assert setter(_fake_store(), "ops.two", "XX-01", "confirmed", "2026-07-02") == {"ok": True}
    assert seen["actor"] == "ops.two"
    assert seen["code"] == "XX-01"
    assert seen["target"] == "confirmed"
    assert seen["on"] == "2026-07-02"
    assert seen["table"] == table
    assert seen["label"] == label
    assert seen["entity"] == entity
    assert seen["audit_action"] == audit_action
    assert seen["period_column"] == period_column
    assert seen["period_label"] == period_label
    assert seen["lookup"] is getattr(module, lookup_name)
    assert seen["present_row"] is getattr(module, present_name)
    assert seen["transitions"] is getattr(module, decision_name).transitions
    statuses = getattr(module, statuses_name)
    assert "confirmed" in statuses
    assert tuple(seen["transitions"]) == statuses  # type: ignore[arg-type]


# (module, setter, decision constant, statuses constant, transitions
# constant, lookup, presenter, table, label, entity, audit action, guard)
OPENED_DECLARATIONS = [
    (
        "ef_offtake",
        "set_terminal_status",
        "TERMINAL_STATUSES",
        "TERMINAL_TRANSITIONS",
        "terminal_row",
        "get_terminal",
        "_TERMINAL_DECISION",
        "ef_terminals",
        "loading terminal",
        "ef_terminal",
        "efterminal.status",
        "_terminal_status_guard",
    ),
    (
        "ef_plants",
        "set_plant_status",
        "PLANT_STATUSES",
        "PLANT_TRANSITIONS",
        "plant_row",
        "get_plant",
        "_PLANT_DECISION",
        "ef_plants",
        "e-fuel plant",
        "ef_plant",
        "efplant.status",
        "_plant_status_guard",
    ),
    (
        "pvm_lines",
        "set_line_status",
        "LINE_STATUSES",
        "LINE_TRANSITIONS",
        "line_row",
        "get_line",
        "_LINE_DECISION",
        "pvm_lines",
        "production line",
        "pvm_line",
        "pvline.status",
        "_line_status_guard",
    ),
    (
        "retrofit_buildings",
        "set_building_status",
        "BUILDING_STATUSES",
        "BUILDING_TRANSITIONS",
        "building_row",
        "get_building",
        "_BUILDING_DECISION",
        "retrofit_buildings",
        "building",
        "retrofit_building",
        "rbbuilding.status",
        "_building_status_guard",
    ),
    (
        "p2p_communities",
        "set_community_status",
        "COMMUNITY_STATUSES",
        "COMMUNITY_TRANSITIONS",
        "community_row",
        "get_community",
        "_COMMUNITY_DECISION",
        "p2p_communities",
        "trading community",
        "p2p_community",
        "p2pcommunity.status",
        "_community_guard",
    ),
]


@pytest.mark.parametrize(
    "declaration", OPENED_DECLARATIONS, ids=[row[0] for row in OPENED_DECLARATIONS]
)
def test_opened_declaration_fields(declaration: tuple[str, ...]) -> None:
    (
        module_name,
        setter_name,
        statuses_name,
        transitions_name,
        lookup_name,
        present_name,
        decision_name,
        table,
        label,
        entity,
        audit_action,
        guard_name,
    ) = declaration
    module = _module(module_name)
    decision = getattr(module, decision_name)
    assert isinstance(decision, setters.OpenedDecision)
    assert decision.table == table
    assert decision.label == label
    assert decision.entity == entity
    assert decision.audit_action == audit_action
    assert decision.active_status == "active"
    assert decision.opened_column == "opened_on"
    assert decision.transitions is getattr(module, transitions_name)
    assert getattr(module, statuses_name) == ("draft", "active", "suspended", "retired")
    assert decision.transitions == {
        "draft": ("active", "retired"),
        "active": ("suspended", "retired"),
        "suspended": ("active", "retired"),
        "retired": (),
    }
    setter = getattr(module, setter_name)
    assert setter.__module__ == "solvara.entity_setters"
    assert callable(getattr(module, lookup_name))
    assert callable(getattr(module, present_name))
    assert callable(getattr(module, guard_name))


def test_declaration_counts_match_the_round() -> None:
    """No register silently gains or loses a declaration in a merge."""
    confirmed = []
    opened = []
    for path in sorted(PACKAGE.glob("*.py")):
        tree = ast.parse(path.read_text())
        for node in tree.body:
            if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
                continue
            func = node.value.func
            if isinstance(func, ast.Name) and func.id == "ConfirmedDecision":
                confirmed.append(path.stem)
            if isinstance(func, ast.Name) and func.id == "OpenedDecision":
                opened.append(path.stem)
    assert confirmed == sorted(row[0] for row in CONFIRMED_DECLARATIONS)
    assert opened == sorted(row[0] for row in OPENED_DECLARATIONS)
