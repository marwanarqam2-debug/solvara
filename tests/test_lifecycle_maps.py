"""Shared lifecycle maps: declaration seam split from enforcement.

Round 126 moved the shared state machines out of entity_lifecycle
into lifecycle_maps; the maps, their derived status tuples and the
re-export identity existing callers rely on are pinned here.
"""

from __future__ import annotations

import pytest

from solvara import entity, entity_lifecycle, lifecycle_maps

MAPS = {
    "DRAFT_LIFECYCLE": lifecycle_maps.DRAFT_LIFECYCLE,
    "DRAFT_ACTIVE_LIFECYCLE": lifecycle_maps.DRAFT_ACTIVE_LIFECYCLE,
    "RECORDED_VERIFIED_LIFECYCLE": lifecycle_maps.RECORDED_VERIFIED_LIFECYCLE,
    "PLANNED_ACTIVE_LIFECYCLE": lifecycle_maps.PLANNED_ACTIVE_LIFECYCLE,
    "ACTIVE_SUSPENDED_LIFECYCLE": lifecycle_maps.ACTIVE_SUSPENDED_LIFECYCLE,
    "CONFIRMED_LOCKED_LIFECYCLE": lifecycle_maps.CONFIRMED_LOCKED_LIFECYCLE,
    "CONFIRMED_SETTLED_LIFECYCLE": lifecycle_maps.CONFIRMED_SETTLED_LIFECYCLE,
    "CONFIRMED_VOID_LIFECYCLE": lifecycle_maps.CONFIRMED_VOID_LIFECYCLE,
    "PLANNED_WORK_LIFECYCLE": lifecycle_maps.PLANNED_WORK_LIFECYCLE,
}

STATUSES = {
    "DRAFT_LIFECYCLE": lifecycle_maps.DRAFT_STATUSES,
    "DRAFT_ACTIVE_LIFECYCLE": lifecycle_maps.DRAFT_ACTIVE_STATUSES,
    "RECORDED_VERIFIED_LIFECYCLE": lifecycle_maps.RECORDED_VERIFIED_STATUSES,
    "PLANNED_ACTIVE_LIFECYCLE": lifecycle_maps.PLANNED_STATUSES,
    "ACTIVE_SUSPENDED_LIFECYCLE": lifecycle_maps.ACTIVE_SUSPENDED_STATUSES,
    "CONFIRMED_LOCKED_LIFECYCLE": lifecycle_maps.CONFIRMED_LOCKED_STATUSES,
    "CONFIRMED_SETTLED_LIFECYCLE": lifecycle_maps.CONFIRMED_SETTLED_STATUSES,
    "CONFIRMED_VOID_LIFECYCLE": lifecycle_maps.CONFIRMED_VOID_STATUSES,
    "PLANNED_WORK_LIFECYCLE": lifecycle_maps.PLANNED_WORK_STATUSES,
}


@pytest.mark.parametrize("name", sorted(MAPS))
def test_status_tuple_is_derived_from_map_keys(name: str) -> None:
    assert STATUSES[name] == tuple(MAPS[name])


@pytest.mark.parametrize("name", sorted(MAPS))
def test_every_target_is_a_declared_status(name: str) -> None:
    lifecycle = MAPS[name]
    for source, targets in lifecycle.items():
        assert source in lifecycle
        for target in targets:
            assert target in lifecycle, (name, source, target)
            assert target != source, (name, source)


@pytest.mark.parametrize("name", sorted(MAPS))
def test_every_map_has_a_terminal_status(name: str) -> None:
    assert any(not targets for targets in MAPS[name].values()), name


def test_reexports_are_the_canonical_objects() -> None:
    for name, lifecycle in MAPS.items():
        assert getattr(entity_lifecycle, name) is lifecycle
    for statuses in STATUSES.values():
        assert statuses  # derived tuples are never empty
    assert entity_lifecycle.PLANNED_TRANSITIONS is lifecycle_maps.PLANNED_ACTIVE_LIFECYCLE
    assert lifecycle_maps.PLANNED_TRANSITIONS is lifecycle_maps.PLANNED_ACTIVE_LIFECYCLE


def test_entity_wall_names_still_resolve_to_the_maps() -> None:
    assert entity.DRAFT_ACTIVE_STATUSES is lifecycle_maps.DRAFT_ACTIVE_STATUSES
    assert entity.PLANNED_STATUSES is lifecycle_maps.PLANNED_STATUSES
    assert entity.RECORDED_VERIFIED_STATUSES is lifecycle_maps.RECORDED_VERIFIED_STATUSES
    assert entity.RECORDED_VERIFIED_LIFECYCLE is lifecycle_maps.RECORDED_VERIFIED_LIFECYCLE


def test_known_lifecycle_shapes() -> None:
    assert lifecycle_maps.DRAFT_LIFECYCLE["draft"] == ("active", "terminated")
    assert lifecycle_maps.RECORDED_VERIFIED_LIFECYCLE == {
        "recorded": ("verified", "void"),
        "verified": (),
        "void": (),
    }
    assert lifecycle_maps.CONFIRMED_LOCKED_LIFECYCLE["confirmed"] == ("locked",)
    assert lifecycle_maps.PLANNED_WORK_LIFECYCLE["in_progress"] == (
        "completed",
        "cancelled",
    )
