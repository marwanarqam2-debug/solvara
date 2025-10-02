"""Round-96 split submodules are exact slices of their aggregators.

``test_migration_split`` pins the whole registry fingerprint; this
suite pins the new layout underneath it. Each range module that
exceeded 500 lines kept its first versions in place and moved the
rest verbatim into smaller range modules. For every moved chunk:

- its versions are contiguous and in ascending order;
- it appears in the aggregator tuple at exactly its version offset,
  statement for statement;
- the aggregator still covers the full original range with no gap
  or overlap between the kept and moved pieces;
- every resulting module file is at most 500 lines.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import (
    migrations_final,
    migrations_final_26_29,
    migrations_latest_51_52,
    migrations_latest_52,
    migrations_latest_53_55,
    migrations_latest_54,
    migrations_latest_55,
    migrations_latest_56_58,
    migrations_latest_58,
    migrations_latest_59_61,
    migrations_latest_60_61,
    migrations_recent_30_33,
    migrations_recent_32_33,
    migrations_recent_34_36,
    migrations_recent_35,
    migrations_recent_36,
    migrations_recent_37_39,
    migrations_recent_39,
    migrations_recent_40_42,
    migrations_recent_42,
    migrations_recent_43_45,
    migrations_recent_44,
    migrations_recent_45,
    migrations_recent_46_48,
    migrations_recent_47,
    migrations_recent_48,
)

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "src" / "solvara"

Chunk = tuple[tuple[int, tuple[str, ...]], ...]

# (aggregator module, aggregator export, full range,
#  [(moved module, moved export, moved range), ...])
SPLITS = (
    (
        migrations_final,
        "FINAL_MIGRATIONS",
        (22, 29),
        ((migrations_final_26_29, "FINAL_26_29_MIGRATIONS", (26, 29)),),
    ),
    (
        migrations_recent_30_33,
        "RECENT_30_33_MIGRATIONS",
        (30, 33),
        ((migrations_recent_32_33, "RECENT_32_33_MIGRATIONS", (32, 33)),),
    ),
    (
        migrations_recent_34_36,
        "RECENT_34_36_MIGRATIONS",
        (34, 36),
        (
            (migrations_recent_35, "RECENT_35_MIGRATIONS", (35, 35)),
            (migrations_recent_36, "RECENT_36_MIGRATIONS", (36, 36)),
        ),
    ),
    (
        migrations_recent_37_39,
        "RECENT_37_39_MIGRATIONS",
        (37, 39),
        ((migrations_recent_39, "RECENT_39_MIGRATIONS", (39, 39)),),
    ),
    (
        migrations_recent_40_42,
        "RECENT_40_42_MIGRATIONS",
        (40, 42),
        ((migrations_recent_42, "RECENT_42_MIGRATIONS", (42, 42)),),
    ),
    (
        migrations_recent_43_45,
        "RECENT_43_45_MIGRATIONS",
        (43, 45),
        (
            (migrations_recent_44, "RECENT_44_MIGRATIONS", (44, 44)),
            (migrations_recent_45, "RECENT_45_MIGRATIONS", (45, 45)),
        ),
    ),
    (
        migrations_recent_46_48,
        "RECENT_46_48_MIGRATIONS",
        (46, 48),
        (
            (migrations_recent_47, "RECENT_47_MIGRATIONS", (47, 47)),
            (migrations_recent_48, "RECENT_48_MIGRATIONS", (48, 48)),
        ),
    ),
    (
        migrations_latest_51_52,
        "LATEST_51_52_MIGRATIONS",
        (51, 52),
        ((migrations_latest_52, "LATEST_52_MIGRATIONS", (52, 52)),),
    ),
    (
        migrations_latest_53_55,
        "LATEST_53_55_MIGRATIONS",
        (53, 55),
        (
            (migrations_latest_54, "LATEST_54_MIGRATIONS", (54, 54)),
            (migrations_latest_55, "LATEST_55_MIGRATIONS", (55, 55)),
        ),
    ),
    (
        migrations_latest_56_58,
        "LATEST_56_58_MIGRATIONS",
        (56, 58),
        ((migrations_latest_58, "LATEST_58_MIGRATIONS", (58, 58)),),
    ),
    (
        migrations_latest_59_61,
        "LATEST_59_61_MIGRATIONS",
        (59, 61),
        ((migrations_latest_60_61, "LATEST_60_61_MIGRATIONS", (60, 61)),),
    ),
)


def _chunk(module: object, export: str) -> Chunk:
    chunk: Chunk = getattr(module, export)
    return chunk


@pytest.mark.parametrize(
    ("aggregator", "export", "full", "moved"),
    SPLITS,
    ids=[f"{export.lower()}" for _, export, _, _ in SPLITS],
)
def test_split_aggregator_covers_full_range(
    aggregator: object,
    export: str,
    full: tuple[int, int],
    moved: tuple[tuple[object, str, tuple[int, int]], ...],
) -> None:
    chunk = _chunk(aggregator, export)
    assert [version for version, _ in chunk] == list(range(full[0], full[1] + 1))
    # Kept versions are the prefix before the first moved version.
    first_moved = moved[0][2][0]
    kept = [version for version, _ in chunk if version < first_moved]
    assert kept == list(range(full[0], first_moved))
    assert kept, "the aggregator must keep its first versions in place"


@pytest.mark.parametrize(
    ("aggregator", "export", "full", "moved"),
    SPLITS,
    ids=[f"{export.lower()}" for _, export, _, _ in SPLITS],
)
def test_moved_chunks_are_exact_slices(
    aggregator: object,
    export: str,
    full: tuple[int, int],
    moved: tuple[tuple[object, str, tuple[int, int]], ...],
) -> None:
    chunk = _chunk(aggregator, export)
    for module, moved_export, span in moved:
        piece = _chunk(module, moved_export)
        assert [version for version, _ in piece] == list(range(span[0], span[1] + 1))
        offset = span[0] - full[0]
        assert chunk[offset : offset + len(piece)] == piece
        # The aggregator re-exports the identical tuple object.
        assert getattr(aggregator, moved_export) is piece


def test_split_modules_are_at_most_500_lines() -> None:
    names = []
    for aggregator, _, _, moved in SPLITS:
        names.append(aggregator.__name__.rsplit(".", 1)[-1])  # type: ignore[attr-defined]
        names.extend(
            module.__name__.rsplit(".", 1)[-1]  # type: ignore[attr-defined]
            for module, _, _ in moved
        )
    assert len(names) == 26  # 11 aggregators + 15 moved range modules
    for name in names:
        lines = len((PACKAGE / f"{name}.py").read_text().splitlines())
        assert lines <= 500, f"{name}.py is {lines} lines"


def test_moved_statements_are_not_shared_between_versions() -> None:
    """No statement object leaks into two versions during the move."""
    owners: dict[int, int] = {}
    for aggregator, export, _, _ in SPLITS:
        for version, statements in _chunk(aggregator, export):
            for statement in statements:
                assert owners.setdefault(id(statement), version) == version
