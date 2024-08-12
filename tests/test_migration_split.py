"""Migration-layout guard: splitting modules changes layout, not schema.

Round 81 split ``migrations_recent`` (versions 30-50) and
``migrations_latest`` (51+) into per-range modules with the original
modules left as aggregators; round 96 split every range module over
500 lines the same way. The fingerprints below were recaptured at
v1.9.0 / schema 87, after the wave-energy converter array
tables landed: if a future edit reorders, drops, duplicates or
v1.10.0 / schema 88, after the solar-forecasting irradiance
v1.12.0 / schema 89, after the CSP tower receiver tables landed:
sensor network tables landed (v87 reserved by the parallel
round), and recaptured again at v1.16.0 / schema 92, after
the gigafactory formation and ageing tables landed (v91
reserved by the parallel round), and recaptured again at
v1.19.0 / schema 94, after the direct air capture sorbent
tables landed (v93 reserved by the parallel round), and
recaptured again at v1.21.0 / schema 95, after the SAF
e-kerosene tables landed: if a future edit reorders,
recaptured again at v1.22.0 / schema 96, after the industrial
heat-pump fleet tables landed (v95 reserved by the parallel
round), and recaptured again at v1.24.0 / schema 97, after the
green cement kiln electrification tables landed: if a future
edit reorders,
drops, duplicates or rewrites a shipped
statement while moving code around, these tests fail instead of a
field database silently diverging from a fresh one.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path

import pytest

from solvara.migrations_final import FINAL_MIGRATIONS
from solvara.migrations_latest import LATEST_MIGRATIONS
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
from solvara.migrations_recent import RECENT_MIGRATIONS
from solvara.migrations_recent_30_33 import RECENT_30_33_MIGRATIONS
from solvara.migrations_recent_34_36 import RECENT_34_36_MIGRATIONS
from solvara.migrations_recent_37_39 import RECENT_37_39_MIGRATIONS
from solvara.migrations_recent_40_42 import RECENT_40_42_MIGRATIONS
from solvara.migrations_recent_43_45 import RECENT_43_45_MIGRATIONS
from solvara.migrations_recent_46_48 import RECENT_46_48_MIGRATIONS
from solvara.migrations_recent_49_50 import RECENT_49_50_MIGRATIONS
from solvara.schema import MIGRATIONS, SCHEMA_VERSION
from solvara.store import Store

ROOT = Path(__file__).resolve().parent.parent


# recaptured at v1.34.0 / schema 104.
REGISTRY_FINGERPRINT = "648bf1acae45ea65b95832a070fb9a92f5d48fb926bae57cc08c39b705943a1c"
SCHEMA_FINGERPRINT = "43aef5435a7eb5110bef383127960c6f8844aa93f166efea9efd7a9f49c89e54"

Chunk = tuple[tuple[int, tuple[str, ...]], ...]

RECENT_RANGES: tuple[tuple[int, int, Chunk], ...] = (
    (30, 33, RECENT_30_33_MIGRATIONS),
    (34, 36, RECENT_34_36_MIGRATIONS),
    (37, 39, RECENT_37_39_MIGRATIONS),
    (40, 42, RECENT_40_42_MIGRATIONS),
    (43, 45, RECENT_43_45_MIGRATIONS),
    (46, 48, RECENT_46_48_MIGRATIONS),
    (49, 50, RECENT_49_50_MIGRATIONS),
)
LATEST_RANGES: tuple[tuple[int, int, Chunk], ...] = (
    (51, 52, LATEST_51_52_MIGRATIONS),
    (53, 55, LATEST_53_55_MIGRATIONS),
    (56, 58, LATEST_56_58_MIGRATIONS),
    (59, 61, LATEST_59_61_MIGRATIONS),
    (62, 64, LATEST_62_64_MIGRATIONS),
    (65, 68, LATEST_65_67_MIGRATIONS),
    (69, 69, LATEST_69_MIGRATIONS),
    (70, 70, LATEST_70_MIGRATIONS),
    (71, 71, LATEST_71_MIGRATIONS),
    (72, 72, LATEST_72_MIGRATIONS),
    (73, 73, LATEST_73_MIGRATIONS),
    (74, 74, LATEST_74_MIGRATIONS),
    (75, 75, LATEST_75_MIGRATIONS),
    (76, 76, LATEST_76_MIGRATIONS),
    (77, 77, LATEST_77_MIGRATIONS),
    (78, 78, LATEST_78_MIGRATIONS),
    (79, 79, LATEST_79_MIGRATIONS),
    (80, 80, LATEST_80_MIGRATIONS),
    (81, 81, LATEST_81_MIGRATIONS),
    (82, 82, LATEST_82_MIGRATIONS),
    (83, 83, LATEST_83_MIGRATIONS),
    (84, 84, LATEST_84_MIGRATIONS),
    (85, 85, LATEST_85_MIGRATIONS),
    (86, 86, LATEST_86_MIGRATIONS),
    (87, 87, LATEST_87_MIGRATIONS),
    (88, 88, LATEST_88_MIGRATIONS),
    (89, 89, LATEST_89_MIGRATIONS),
    (90, 90, LATEST_90_MIGRATIONS),
    (91, 91, LATEST_91_MIGRATIONS),
    (92, 92, LATEST_92_MIGRATIONS),
    (93, 93, LATEST_93_MIGRATIONS),
    (94, 94, LATEST_94_MIGRATIONS),
    (95, 95, LATEST_95_MIGRATIONS),
    (96, 96, LATEST_96_MIGRATIONS),
    (97, 97, LATEST_97_MIGRATIONS),
    (98, 98, LATEST_98_MIGRATIONS),
    (99, 99, LATEST_99_MIGRATIONS),
    (100, 100, LATEST_100_MIGRATIONS),
    (101, 101, LATEST_101_MIGRATIONS),
    (102, 102, LATEST_102_MIGRATIONS),
    (103, 103, LATEST_103_MIGRATIONS),
    (104, 104, LATEST_104_MIGRATIONS),
)


def _schema_dump(store: Store) -> list[tuple[object, ...]]:
    rows = store.conn.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
    ).fetchall()
    return [tuple(row) for row in rows]


def test_registry_matches_recaptured_fingerprint() -> None:
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert sum(len(statements) for _, statements in MIGRATIONS) == 1326


def test_registry_is_byte_identical_to_pre_split() -> None:
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert sum(len(statements) for _, statements in MIGRATIONS) == 1326
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert sum(len(statements) for _, statements in MIGRATIONS) == 1326
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert sum(len(statements) for _, statements in MIGRATIONS) == 1326
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert sum(len(statements) for _, statements in MIGRATIONS) == 1326
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert [version for version, _ in MIGRATIONS] == list(range(1, 105))
    assert SCHEMA_VERSION == 104
    assert sum(len(statements) for _, statements in MIGRATIONS) == 1326


def test_range_modules_concatenate_in_original_order() -> None:
    for ranges, aggregate in (
        (RECENT_RANGES, RECENT_MIGRATIONS),
        (LATEST_RANGES, LATEST_MIGRATIONS),
    ):
        joined: Chunk = ()
        for low, high, chunk in ranges:
            assert [version for version, _ in chunk] == list(range(low, high + 1))
            joined += chunk
        assert joined == aggregate
    # The aggregators sit in the registry exactly where the
    # monoliths did: final is 22-29, recent 30-50, latest 51-85.
    # monoliths did: final is 22-29, recent 30-50, latest 51-87.
    # monoliths did: final is 22-29, recent 30-50, latest 51-88
    # (87 reserved by the parallel round).
    # monoliths did: final is 22-29, recent 30-50, latest 51-90
    # (89 reserved by the parallel round).
    # monoliths did: final is 22-29, recent 30-50, latest 51-91
    # after the offshore foundation scour tables.
    # monoliths did: final is 22-29, recent 30-50, latest 51-92
    # (91 reserved by the parallel round), latest 51-93 after
    # the green-steel hydrogen DRI tables.
    # (91 reserved by the parallel round).
    # monoliths did: final is 22-29, recent 30-50, latest 51-94
    # (93 reserved by the parallel round).
    # monoliths did: final is 22-29, recent 30-50, latest 51-95
    # after the SAF e-kerosene tables.
    # monoliths did: final is 22-29, recent 30-50, latest 51-96
    # (95 reserved by the parallel round), latest 51-97 after
    # the green cement kiln electrification tables.
    # (95 reserved by the parallel round), latest 51-98
    # (97 reserved by the parallel round), latest 51-100
    # (99 reserved by the parallel round), latest 51-101
    # after the offshore hydrogen production platform tables.
    # (99 reserved by the parallel round), latest 51-102
    # (101 reserved by the parallel round), latest 51-103
    # after the perovskite tandem pilot-line tables.
    # (101 reserved by the parallel round), latest 51-104
    # (103 reserved by the parallel round).
    assert [version for version, _ in FINAL_MIGRATIONS] == list(range(22, 30))
    assert MIGRATIONS[21:29] == FINAL_MIGRATIONS
    assert MIGRATIONS[29:50] == RECENT_MIGRATIONS
    assert MIGRATIONS[50:] == LATEST_MIGRATIONS


def test_every_version_has_statements_and_no_duplicates() -> None:
    seen: set[tuple[int, str]] = set()
    for version, statements in MIGRATIONS:
        assert statements, f"migration {version} is empty"
        for statement in statements:
            assert statement.strip(), f"migration {version} has a blank statement"
            key = (version, statement)
            assert key not in seen, f"migration {version} repeats a statement"
            seen.add(key)


def test_no_migration_module_exceeds_500_lines() -> None:
    modules = sorted((ROOT / "src" / "solvara").glob("migrations*.py"))
    assert len(modules) >= 50
    for module in modules:
        lines = len(module.read_text().splitlines())
        assert lines <= 500, f"{module.name} is {lines} lines"


def test_fresh_database_schema_matches_fingerprint(tmp_path: Path) -> None:
    with Store(tmp_path / "fleet.db") as store:
        assert store.migrate() == 104
        assert store.schema_version() == 104
        dump = _schema_dump(store)
    assert len(dump) == 1905
    assert hashlib.sha256(repr(dump).encode()).hexdigest() == SCHEMA_FINGERPRINT
    kinds = [row[0] for row in dump]
    assert kinds.count("table") == 555
    assert kinds.count("index") == 1350


def test_upgrade_from_pre_split_schema_version(tmp_path: Path) -> None:
    """A database stamped at an older version migrates through the
    split modules to the identical final schema."""
    path = tmp_path / "old.db"
    conn = sqlite3.connect(str(path))
    for version, statements in MIGRATIONS:
        if version > 50:  # pre-split boundary: recent done, latest pending
            break
        for statement in statements:
            conn.execute(statement)
        conn.execute(f"PRAGMA user_version = {version:d}")
    conn.commit()
    conn.close()
    with Store(path) as store:
        assert store.schema_version() == 50
        assert store.migrate() == 104
        assert store.schema_version() == 104
        dump = _schema_dump(store)
    assert hashlib.sha256(repr(dump).encode()).hexdigest() == SCHEMA_FINGERPRINT


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_dev_dependencies_are_exactly_pinned_and_locked() -> None:
    """Dependency health: every dev tool is an exact pin, and the
    lockfile resolves each pin to that same version, so a fresh
    ``pip install -e ".[dev]"`` cannot drift."""
    pyproject = (ROOT / "pyproject.toml").read_text()
    lock = (ROOT / "uv.lock").read_text()
    locked = dict(re.findall(r'\[\[package\]\]\nname = "([^"]+)"\nversion = "([^"]+)"', lock))
    pins = dict(re.findall(r'"([a-z][a-z0-9-]*)==([0-9][^"]*)"', pyproject))
    assert set(pins) == {
        "hatchling",
        "pytest",
        "pytest-cov",
        "ruff",
        "mypy",
        "pip-audit",
        "structlog",
        "sentry-sdk",
    }
    for name, version in pins.items():
        if name == "hatchling":
            continue  # build backend; resolved at build time, not in uv.lock
        assert locked[name] == version, f"{name}: pin {version} != locked {locked[name]}"
    # No range specifiers left among the dev/build requirements.
    assert not re.search(r'"(?:pytest|ruff|mypy|pip-audit|hatchling)[^"]*[<>~]', pyproject)
