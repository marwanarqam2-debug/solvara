"""Latest schema migrations (versions 51-104), concatenated in
version order from per-range modules (each under 500 lines).
Append-only: new migrations go in a new range module, never
edit a shipped migration in place.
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
from solvara.migrations_latest_79 import LATEST_79_MIGRATIONS
from solvara.migrations_latest_80 import LATEST_80_MIGRATIONS
from solvara.migrations_latest_81 import LATEST_81_MIGRATIONS
from solvara.migrations_latest_82 import LATEST_82_MIGRATIONS
from solvara.migrations_latest_83 import LATEST_83_MIGRATIONS
from solvara.migrations_latest_84 import LATEST_84_MIGRATIONS
from solvara.migrations_latest_85 import LATEST_85_MIGRATIONS
from solvara.migrations_latest_86 import LATEST_86_MIGRATIONS
from solvara.migrations_latest_87 import LATEST_87_MIGRATIONS
from solvara.migrations_latest_88 import LATEST_88_MIGRATIONS
from solvara.migrations_latest_89 import LATEST_89_MIGRATIONS
from solvara.migrations_latest_90 import LATEST_90_MIGRATIONS
from solvara.migrations_latest_91 import LATEST_91_MIGRATIONS
from solvara.migrations_latest_92 import LATEST_92_MIGRATIONS
from solvara.migrations_latest_93 import LATEST_93_MIGRATIONS
from solvara.migrations_latest_94 import LATEST_94_MIGRATIONS
from solvara.migrations_latest_95 import LATEST_95_MIGRATIONS
from solvara.migrations_latest_96 import LATEST_96_MIGRATIONS
from solvara.migrations_latest_97 import LATEST_97_MIGRATIONS
from solvara.migrations_latest_98 import LATEST_98_MIGRATIONS
from solvara.migrations_latest_99 import LATEST_99_MIGRATIONS
from solvara.migrations_latest_100 import LATEST_100_MIGRATIONS
from solvara.migrations_latest_101 import LATEST_101_MIGRATIONS
from solvara.migrations_latest_102 import LATEST_102_MIGRATIONS
from solvara.migrations_latest_103 import LATEST_103_MIGRATIONS
from solvara.migrations_latest_104 import LATEST_104_MIGRATIONS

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
    + LATEST_79_MIGRATIONS
    + LATEST_80_MIGRATIONS
    + LATEST_81_MIGRATIONS
    + LATEST_82_MIGRATIONS
    + LATEST_83_MIGRATIONS
    + LATEST_84_MIGRATIONS
    + LATEST_85_MIGRATIONS
    + LATEST_86_MIGRATIONS
    + LATEST_87_MIGRATIONS
    + LATEST_88_MIGRATIONS
    + LATEST_89_MIGRATIONS
    + LATEST_90_MIGRATIONS
    + LATEST_91_MIGRATIONS
    + LATEST_92_MIGRATIONS
    + LATEST_93_MIGRATIONS
    + LATEST_94_MIGRATIONS
    + LATEST_95_MIGRATIONS
    + LATEST_96_MIGRATIONS
    + LATEST_97_MIGRATIONS
    + LATEST_98_MIGRATIONS
    + LATEST_99_MIGRATIONS
    + LATEST_100_MIGRATIONS
    + LATEST_101_MIGRATIONS
    + LATEST_102_MIGRATIONS
    + LATEST_103_MIGRATIONS
    + LATEST_104_MIGRATIONS
)
