"""Append-only schema migrations.

Each entry is (version, statements). Migrations are contiguity-checked
and applied atomically, statement by statement, inside one transaction.
Never edit a shipped migration; add the next version instead.
"""

from __future__ import annotations

from solvara.migrations_early import EARLY_MIGRATIONS as _EARLY_MIGRATIONS
from solvara.migrations_final import FINAL_MIGRATIONS
from solvara.migrations_late import LATE_MIGRATIONS
from solvara.migrations_later import LATER_MIGRATIONS
from solvara.migrations_latest import LATEST_MIGRATIONS
from solvara.migrations_mid import MID_MIGRATIONS
from solvara.migrations_recent import RECENT_MIGRATIONS

MIGRATIONS = (
    _EARLY_MIGRATIONS
    + MID_MIGRATIONS
    + LATE_MIGRATIONS
    + LATER_MIGRATIONS
    + FINAL_MIGRATIONS
    + RECENT_MIGRATIONS
    + LATEST_MIGRATIONS
)

SCHEMA_VERSION = MIGRATIONS[-1][0]
