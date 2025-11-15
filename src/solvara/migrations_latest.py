"""Latest schema migrations (versions 51-73).

Split into per-range modules in round 81 and again in
round 96 (each now under 500 lines); this module
concatenates them in the original version order, so the registry schema.py builds is
byte-for-byte the same sequence of statements as before
the split. Append-only: new migrations go in a new range
module (or extend the last one while it stays small),
never edit a shipped migration in place.
"""

from __future__ import annotations

from solvara.migrations_latest_51_52 import LATEST_51_52_MIGRATIONS
from solvara.migrations_latest_53_55 import LATEST_53_55_MIGRATIONS
from solvara.migrations_latest_56_58 import LATEST_56_58_MIGRATIONS
from solvara.migrations_latest_59_61 import LATEST_59_61_MIGRATIONS
from solvara.migrations_latest_62_64 import LATEST_62_64_MIGRATIONS
from solvara.migrations_latest_65_67 import LATEST_65_67_MIGRATIONS
from solvara.migrations_latest_69 import LATEST_69_MIGRATIONS
from solvara.migrations_latest_70 import LATEST_70_MIGRATIONS
from solvara.migrations_latest_71 import LATEST_71_MIGRATIONS
from solvara.migrations_latest_72 import LATEST_72_MIGRATIONS
from solvara.migrations_latest_73 import LATEST_73_MIGRATIONS
from solvara.migrations_latest_74 import LATEST_74_MIGRATIONS
from solvara.migrations_latest_75 import LATEST_75_MIGRATIONS
from solvara.migrations_latest_76 import LATEST_76_MIGRATIONS
from solvara.migrations_latest_77 import LATEST_77_MIGRATIONS
from solvara.migrations_latest_78 import LATEST_78_MIGRATIONS
from solvara.migrations_latest_80 import LATEST_80_MIGRATIONS

LATEST_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    LATEST_51_52_MIGRATIONS
    + LATEST_53_55_MIGRATIONS
    + LATEST_56_58_MIGRATIONS
    + LATEST_59_61_MIGRATIONS
    + LATEST_62_64_MIGRATIONS
    + LATEST_65_67_MIGRATIONS
    + LATEST_69_MIGRATIONS
    + LATEST_70_MIGRATIONS
    + LATEST_71_MIGRATIONS
    + LATEST_72_MIGRATIONS
    + LATEST_73_MIGRATIONS
    + LATEST_74_MIGRATIONS
    + LATEST_75_MIGRATIONS
    + LATEST_76_MIGRATIONS
    + LATEST_77_MIGRATIONS
    + LATEST_78_MIGRATIONS
    + LATEST_80_MIGRATIONS
)
