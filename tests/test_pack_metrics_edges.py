"""Report-pack KPI edges: weighted ratios and calendar-end periods.

``pack_metrics`` had no direct tests. Two seams matter: the
rated-weighted basis-point mean (half-up once, unrated and
zero-weight sites skipped, ``None`` when nothing can be weighted)
and the half-open period arithmetic. A pack whose period ends on
9999-12-31 was accepted at add time but could never generate:
the energy/people lines took the period end through
``day_bounds``, which computes the following midnight and
overflows, even though only the start of the end day is needed.
``timeutil.day_start`` is exact at ``date.max``.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from solvara import pack_metrics
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_start
from tests.conftest import Runner, ok


def _site(bp: int | None, weight: int) -> Payload:
    return {"capacity_factor_bp": bp, "operating_rated_w": weight}


@pytest.mark.parametrize(
    ("sites", "expected"),
    [
        ([], None),
        ([_site(None, 100)], None),
        ([_site(5000, 0)], None),
        ([_site(5000, -10)], None),
        ([_site(5000, 100)], 5000),
        # Rated weighting, not a plain mean: the big site dominates.
        ([_site(10000, 300), _site(0, 100)], 7500),
        # Unrated / unweighted sites are skipped, not zero-filled.
        ([_site(None, 900), _site(4000, 100), _site(9000, 0)], 4000),
        # Half-up once at the end: 1 bp over 2 W of 3 W total is
        # 0.666..., and an exact half rounds up, never to even.
        ([_site(1, 2), _site(0, 1)], 1),
        ([_site(1, 1), _site(0, 1)], 1),
        ([_site(1, 1), _site(0, 2)], 0),
    ],
)
def test_weighted_bp(sites: list[Payload], expected: int | None) -> None:
    assert (
        pack_metrics._weighted_bp(sites, "capacity_factor_bp", "operating_rated_w") == expected
    )


def test_day_start_at_calendar_ends() -> None:
    assert day_start(date.max).isoformat() == "9999-12-31T00:00:00+00:00"
    assert day_start(date.min).isoformat() == "0001-01-01T00:00:00+00:00"


def _lines(tmp_path: Path, start: date, end: date) -> list[pack_metrics.Line]:
    with Store(tmp_path / "pack.db") as store:
        store.migrate()
        return pack_metrics.compute_lines(store, start=start, end=end)


def test_empty_store_lines_are_sorted_and_unique(tmp_path: Path) -> None:
    lines = _lines(tmp_path, date(2026, 1, 1), date(2026, 2, 1))
    assert lines == sorted(lines)
    assert len({(section, metric) for section, metric, _v, _u in lines}) == len(lines)
    by_key = {(section, metric): value for section, metric, value, _u in lines}
    assert by_key[("capacity", "sites_total")] == 0
    assert by_key[("energy", "generation_wh")] == 0
    assert by_key[("finance", "budgets_checked")] == 0
    # No site can be weighted, so no ratio lines are frozen.
    assert ("energy", "capacity_factor_bp") not in by_key
    assert ("energy", "availability_bp") not in by_key
    assert ("capacity", "operating_bp") not in by_key


@pytest.mark.parametrize(
    ("start", "end"),
    [(date.min, date(1, 1, 2)), (date(9999, 12, 1), date.max)],
)
def test_period_at_calendar_ends(tmp_path: Path, start: date, end: date) -> None:
    lines = _lines(tmp_path, start, end)
    assert len(lines) == len(_lines(tmp_path, date(2026, 1, 1), date(2026, 2, 1)))


def test_empty_period_is_refused(tmp_path: Path) -> None:
    with Store(tmp_path / "pack.db") as store:
        store.migrate()
        with pytest.raises(ValidationError) as caught:
            pack_metrics.compute_lines(store, start=date(2026, 2, 1), end=date(2026, 2, 1))
    assert caught.value.code == "bad_period"


def test_pack_ending_at_date_max_generates(run: Runner) -> None:
    ok(
        run,
        "pack add PACK-MAX --title T"
        " --period-start 9999-12-01 --period-end 9999-12-31",
    )
    status, payload, _ = run("pack", "generate", "PACK-MAX")
    assert status == 0
    pack = payload["pack"]  # type: ignore[index]
    assert pack["status"] == "generated" and pack["line_count"] > 0
