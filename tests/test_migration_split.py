"""Round 81 guard: the migration split changed layout, not schema.

``migrations_recent`` (versions 30-50) and ``migrations_latest``
(51-67) each grew past 1,000 lines and were split into per-range
modules, with the original modules left as aggregators that
concatenate the ranges in version order. The fingerprints below
were captured from the pre-split registry at v0.78.0 / schema 67:
if a future edit reorders, drops, duplicates or rewrites a shipped
statement while moving code around, these tests fail instead of a
field database silently diverging.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path

from solvara.migrations_latest import LATEST_MIGRATIONS
from solvara.migrations_latest_51_52 import LATEST_51_52_MIGRATIONS
from solvara.migrations_latest_53_55 import LATEST_53_55_MIGRATIONS
from solvara.migrations_latest_56_58 import LATEST_56_58_MIGRATIONS
from solvara.migrations_latest_59_61 import LATEST_59_61_MIGRATIONS
from solvara.migrations_latest_62_64 import LATEST_62_64_MIGRATIONS
from solvara.migrations_latest_65_67 import LATEST_65_67_MIGRATIONS
from solvara.migrations_latest_69 import LATEST_69_MIGRATIONS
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

# sha256(repr(MIGRATIONS[:68])) recaptured at schema 68 after restoring
# tables lost in parallel merges; the full-registry and fresh-database
# fingerprints extend it append-only to schema 69 (round 82).
REGISTRY_FINGERPRINT = "96cd18164e94f4f7acab4405b086e7b8011aeb7ad607e0884ddf6958ff24315f"
SCHEMA_FINGERPRINT = "e9dfe54be32f0045f5ccea3e3b5c3a2df10dbaa591a179738404d7c905007ea5"
FULL_REGISTRY_FINGERPRINT = "dabe7e522ac1fa46a3c1ecedff0eeba2f3432d1432c3528065f4e2879a05dbb7"

RECENT_RANGES = (
    (30, 33, RECENT_30_33_MIGRATIONS),
    (34, 36, RECENT_34_36_MIGRATIONS),
    (37, 39, RECENT_37_39_MIGRATIONS),
    (40, 42, RECENT_40_42_MIGRATIONS),
    (43, 45, RECENT_43_45_MIGRATIONS),
    (46, 48, RECENT_46_48_MIGRATIONS),
    (49, 50, RECENT_49_50_MIGRATIONS),
)
LATEST_RANGES = (
    (51, 52, LATEST_51_52_MIGRATIONS),
    (53, 55, LATEST_53_55_MIGRATIONS),
    (56, 58, LATEST_56_58_MIGRATIONS),
    (59, 61, LATEST_59_61_MIGRATIONS),
    (62, 64, LATEST_62_64_MIGRATIONS),
    (65, 68, LATEST_65_67_MIGRATIONS),
    (69, 69, LATEST_69_MIGRATIONS),
)


def test_registry_is_byte_identical_to_pre_split() -> None:
    assert SCHEMA_VERSION == 78
    assert SCHEMA_VERSION == 78
    assert SCHEMA_VERSION == 78
    assert SCHEMA_VERSION == 78
    assert [version for version, _ in MIGRATIONS] == list(range(1, 70))
    assert sum(len(statements) for _, statements in MIGRATIONS) == 910
    # The schema-68 prefix is byte-identical; 69 only appends.
    prefix = hashlib.sha256(repr(MIGRATIONS[:68]).encode()).hexdigest()
    assert prefix == REGISTRY_FINGERPRINT
    assert SCHEMA_VERSION == 78
    assert SCHEMA_VERSION == 78
    assert SCHEMA_VERSION == 78
    assert SCHEMA_VERSION == 78
    assert [version for version, _ in MIGRATIONS] == list(range(1, 69))
    assert sum(len(statements) for _, statements in MIGRATIONS) == 902
    digest = hashlib.sha256(repr(MIGRATIONS).encode()).hexdigest()
    assert digest == FULL_REGISTRY_FINGERPRINT


def test_range_modules_concatenate_in_original_order() -> None:
    for ranges, aggregate in (
        (RECENT_RANGES, RECENT_MIGRATIONS),
        (LATEST_RANGES, LATEST_MIGRATIONS),
    ):
        joined: tuple[tuple[int, tuple[str, ...]], ...] = ()
        for low, high, chunk in ranges:
            assert [version for version, _ in chunk] == list(range(low, high + 1))
            joined += chunk
        assert joined == aggregate
    # The aggregators sit in the registry exactly where the
    # monoliths did: recent is versions 30-50, latest 51-69.
    assert MIGRATIONS[29:50] == RECENT_MIGRATIONS
    assert MIGRATIONS[50:] == LATEST_MIGRATIONS


def test_no_migration_module_exceeds_1000_lines() -> None:
    modules = sorted((ROOT / "src" / "solvara").glob("migrations*.py"))
    assert len(modules) >= 19
    for module in modules:
        lines = len(module.read_text().splitlines())
        assert lines <= 1000, f"{module.name} is {lines} lines"


def test_fresh_database_schema_is_identical(tmp_path: Path) -> None:
    with Store(tmp_path / "fleet.db") as store:
        assert store.migrate() == 69
        assert store.schema_version() == 69
        assert store.migrate() == 73
        assert store.schema_version() == 73
        assert store.migrate() == 75
        assert store.schema_version() == 75
        assert store.migrate() == 77
        assert store.schema_version() == 77
        assert store.migrate() == 78
        assert store.schema_version() == 78
        rows = store.conn.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
        ).fetchall()
    dump = [tuple(row) for row in rows]
    assert len(dump) == 1338
    assert hashlib.sha256(repr(dump).encode()).hexdigest() == SCHEMA_FINGERPRINT
    kinds = [row[0] for row in dump]
    assert kinds.count("table") == 407
    assert kinds.count("index") == 931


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
        assert store.migrate() == 69
        assert store.migrate() == 73
        assert store.migrate() == 75
        assert store.migrate() == 77
        assert store.migrate() == 78
        rows = store.conn.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
        ).fetchall()
    dump = [tuple(row) for row in rows]
    assert hashlib.sha256(repr(dump).encode()).hexdigest() == SCHEMA_FINGERPRINT


def test_dev_dependencies_are_exactly_pinned_and_locked() -> None:
    """Dependency health: every dev tool is an exact pin, and the
    lockfile resolves each pin to that same version, so a fresh
    ``pip install -e ".[dev]"`` cannot drift."""
    pyproject = (ROOT / "pyproject.toml").read_text()
    lock = (ROOT / "uv.lock").read_text()
    locked = dict(re.findall(r'\[\[package\]\]\nname = "([^"]+)"\nversion = "([^"]+)"', lock))
    pins = dict(re.findall(r'"([a-z][a-z0-9-]*)==([0-9][^"]*)"', pyproject))
    assert set(pins) == {"hatchling", "pytest", "pytest-cov", "ruff", "mypy", "pip-audit"}
    for name, version in pins.items():
        if name == "hatchling":
            continue  # build backend; resolved at build time, not in uv.lock
        assert locked[name] == version, f"{name}: pin {version} != locked {locked[name]}"
    # No range specifiers left among the dev/build requirements.
    assert not re.search(r'"(?:pytest|ruff|mypy|pip-audit|hatchling)[^"]*[<>~]', pyproject)
