"""Shared lifecycle maps: the state machines registers promise.

Split from entity_lifecycle at the declaration seam: these maps
and the status tuples derived from them are pure data shared
verbatim by several registers, declared once so a state-machine
change cannot drift between domains that promise the same moves.
The transition enforcement that reads them lives in
entity_lifecycle, which re-exports every name here for existing
callers.
"""

from __future__ import annotations

# Lifecycle shared by draft-first agreements: contracts and grid
# connection agreements move through exactly these states.
DRAFT_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "draft": ("active", "terminated"),
    "active": ("suspended", "expired", "terminated"),
    "suspended": ("active", "terminated"),
    "expired": (),
    "terminated": (),
}

# Further lifecycles shared verbatim by several registers, declared
# once so a state-machine change cannot drift between domains that
# promise the same moves (plots/portfolios/plants/stations, verified
# readings, planned equipment, confirmed ledgers, work orders).
DRAFT_ACTIVE_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
RECORDED_VERIFIED_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
PLANNED_ACTIVE_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "planned": ("active", "retired"),
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}
ACTIVE_SUSPENDED_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "terminated"),
    "suspended": ("active", "terminated"),
    "terminated": (),
}
CONFIRMED_LOCKED_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed",),
    "confirmed": ("locked",),
    "locked": (),
}
CONFIRMED_SETTLED_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": ("settled", "void"),
    "settled": (),
    "void": (),
}
CONFIRMED_VOID_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": (),
    "void": (),
}
PLANNED_WORK_LIFECYCLE: dict[str, tuple[str, ...]] = {
    "planned": ("approved", "cancelled"),
    "approved": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}

# Status tuples derived from the lifecycle maps above, so a register
# that promises one of these lifecycles declares its statuses once
# here instead of repeating the literal tuple in every domain module;
# deriving from the map keys keeps tuple and transitions in sync.
DRAFT_STATUSES: tuple[str, ...] = tuple(DRAFT_LIFECYCLE)
DRAFT_ACTIVE_STATUSES: tuple[str, ...] = tuple(DRAFT_ACTIVE_LIFECYCLE)
RECORDED_VERIFIED_STATUSES: tuple[str, ...] = tuple(RECORDED_VERIFIED_LIFECYCLE)
PLANNED_STATUSES: tuple[str, ...] = tuple(PLANNED_ACTIVE_LIFECYCLE)
PLANNED_TRANSITIONS = PLANNED_ACTIVE_LIFECYCLE
ACTIVE_SUSPENDED_STATUSES: tuple[str, ...] = tuple(ACTIVE_SUSPENDED_LIFECYCLE)
CONFIRMED_LOCKED_STATUSES: tuple[str, ...] = tuple(CONFIRMED_LOCKED_LIFECYCLE)
CONFIRMED_SETTLED_STATUSES: tuple[str, ...] = tuple(CONFIRMED_SETTLED_LIFECYCLE)
CONFIRMED_VOID_STATUSES: tuple[str, ...] = tuple(CONFIRMED_VOID_LIFECYCLE)
PLANNED_WORK_STATUSES: tuple[str, ...] = tuple(PLANNED_WORK_LIFECYCLE)
