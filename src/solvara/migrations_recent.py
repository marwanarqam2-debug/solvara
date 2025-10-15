"""Recent schema migrations (versions 30-50).

Split into per-range modules in round 81 and again in
round 96 (each now under 500 lines); this module
concatenates them in the original version order, so the registry schema.py builds is
byte-for-byte the same sequence of statements as before
the split. Append-only: new migrations go in a new range
module (or extend the last one while it stays small),
never edit a shipped migration in place.
"""

from __future__ import annotations

from solvara.migrations_recent_30_33 import RECENT_30_33_MIGRATIONS
from solvara.migrations_recent_34_36 import RECENT_34_36_MIGRATIONS
from solvara.migrations_recent_37_39 import RECENT_37_39_MIGRATIONS
from solvara.migrations_recent_40_42 import RECENT_40_42_MIGRATIONS
from solvara.migrations_recent_43_45 import RECENT_43_45_MIGRATIONS
from solvara.migrations_recent_46_48 import RECENT_46_48_MIGRATIONS
from solvara.migrations_recent_49_50 import RECENT_49_50_MIGRATIONS

RECENT_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    RECENT_30_33_MIGRATIONS
    + RECENT_34_36_MIGRATIONS
    + RECENT_37_39_MIGRATIONS
    + RECENT_40_42_MIGRATIONS
    + RECENT_43_45_MIGRATIONS
    + RECENT_46_48_MIGRATIONS
    + RECENT_49_50_MIGRATIONS
)
