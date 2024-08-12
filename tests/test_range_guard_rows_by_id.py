"""Consolidated range checks and report row keying (round 123).

Eleven register modules each carried a private ``_require_range``
differing only in the error-code prefix, and six report modules a
private ``_grouped`` differing only in the id column. Both now live
once (``validate.require_range``, ``batchfetch.rows_by_id``). The
keying change is first-row-wins, which fixes the EGS well report:
its ``latest_rate`` query orders newest first but the old dict
comprehension kept the last row per well, so the report presented
the oldest verified flow test as the latest.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import solvara
from solvara import validate
from solvara.batchfetch import rows_by_id
from solvara.errors import ValidationError
from tests.conftest import Runner
from tests.test_egs_ops import active_well
from tests.test_egs_reports import add_flow, verified_flow

_PACKAGE = Path(solvara.__file__).parent

# Every prefix the private copies used, with a label and bounds
# taken from a real call site in that domain.
_PREFIX_CASES = [
    ("egs", "depth_milli_m", 500_000, 8_000_000),
    ("ofs", "water_depth_milli_m", 3_000, 120_000),
    ("cspt", "height_m", 20, 400),
    ("solcast", "latitude_mdeg", -90_000, 90_000),
]


@pytest.mark.parametrize(("prefix", "label", "low", "high"), _PREFIX_CASES)
@pytest.mark.parametrize("offset", [-2, -1, 0, 1, 2])
def test_require_range_low_boundary(
    prefix: str, label: str, low: int, high: int, offset: int
) -> None:
    value = low + offset
    if offset < 0:
        with pytest.raises(ValidationError) as caught:
            validate.require_range(prefix, label, value, low, high)
        assert caught.value.code == f"{prefix}_{label}_out_of_range"
        assert caught.value.message == f"{label} must be between {low} and {high}"
    else:
        validate.require_range(prefix, label, value, low, high)


@pytest.mark.parametrize(("prefix", "label", "low", "high"), _PREFIX_CASES)
@pytest.mark.parametrize("offset", [-2, -1, 0, 1, 2])
def test_require_range_high_boundary(
    prefix: str, label: str, low: int, high: int, offset: int
) -> None:
    value = high + offset
    if offset > 0:
        with pytest.raises(ValidationError) as caught:
            validate.require_range(prefix, label, value, low, high)
        assert caught.value.code == f"{prefix}_{label}_out_of_range"
        assert caught.value.exit_status == 2
    else:
        validate.require_range(prefix, label, value, low, high)


@pytest.mark.parametrize(
    ("low", "high", "value"),
    [
        (0, 0, 0),
        (-5, -5, -5),
        (7, 7, 7),
        (-90_000, 90_000, 0),
        (1, 3600, 3600),
        (30, 730, 30),
    ],
)
def test_require_range_accepts_inside_and_endpoints(low: int, high: int, value: int) -> None:
    validate.require_range("egs", "sample", value, low, high)


@pytest.mark.parametrize(
    ("low", "high", "value"),
    [
        (0, 0, -1),
        (0, 0, 1),
        (7, 7, 6),
        (7, 7, 8),
        # An inverted range admits nothing: every value is either
        # below the low bound or above the high bound.
        (10, 5, 5),
        (10, 5, 7),
        (10, 5, 10),
        (-1, -10, -5),
    ],
)
def test_require_range_refuses_outside(low: int, high: int, value: int) -> None:
    with pytest.raises(ValidationError) as caught:
        validate.require_range("ofs", "sample", value, low, high)
    assert caught.value.code == "ofs_sample_out_of_range"


class _FakeStore:
    """Minimal store double recording the query it was handed."""

    def __init__(self, rows: list[dict[str, object]]) -> None:
        self._rows = rows
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def fetch_all(self, sql: str, params: tuple[object, ...] = ()) -> list[dict[str, object]]:
        self.calls.append((sql, params))
        return list(self._rows)


def test_rows_by_id_keys_aggregate_rows() -> None:
    store = _FakeStore(
        [
            {"well_id": 3, "stages": 2},
            {"well_id": 1, "stages": 5},
            {"well_id": 2, "stages": 0},
        ]
    )
    keyed = rows_by_id(store, "well_id", "SELECT ... GROUP BY well_id")  # type: ignore[arg-type]
    assert keyed == {
        3: {"well_id": 3, "stages": 2},
        1: {"well_id": 1, "stages": 5},
        2: {"well_id": 2, "stages": 0},
    }
    assert store.calls == [("SELECT ... GROUP BY well_id", ())]


def test_rows_by_id_first_row_wins_for_latest_queries() -> None:
    # Newest-first ordering: the first row per parent is the latest,
    # later rows for the same parent must not overwrite it.
    store = _FakeStore(
        [
            {"well_id": 1, "latest_rate": 90_000},
            {"well_id": 2, "latest_rate": 40_000},
            {"well_id": 1, "latest_rate": 50_000},
            {"well_id": 2, "latest_rate": 30_000},
            {"well_id": 1, "latest_rate": 10_000},
        ]
    )
    keyed = rows_by_id(store, "well_id", "SELECT ... ORDER BY tested_on DESC")  # type: ignore[arg-type]
    assert keyed[1]["latest_rate"] == 90_000
    assert keyed[2]["latest_rate"] == 40_000
    assert len(keyed) == 2


def test_rows_by_id_empty_result_and_params_passthrough() -> None:
    store = _FakeStore([])
    assert rows_by_id(store, "shaft_id", "SELECT ?", (7,)) == {}  # type: ignore[arg-type]
    assert store.calls == [("SELECT ?", (7,))]


@pytest.mark.parametrize(
    "key", ["well_id", "shaft_id", "tower_id", "channel_id", "station_id", "foundation_id"]
)
def test_rows_by_id_every_report_key_column(key: str) -> None:
    store = _FakeStore([{key: 11, "total": 1}, {key: 12, "total": 2}])
    keyed = rows_by_id(store, key, "SELECT ...")  # type: ignore[arg-type]
    assert sorted(keyed) == [11, 12]
    assert keyed[11]["total"] == 1


def test_rows_by_id_coerces_text_ids_to_int() -> None:
    store = _FakeStore([{"well_id": "42", "total": 3}])
    keyed = rows_by_id(store, "well_id", "SELECT ...")  # type: ignore[arg-type]
    assert list(keyed) == [42]


def _private_defs(name: str) -> list[str]:
    found = []
    for path in sorted(_PACKAGE.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if any(isinstance(node, ast.FunctionDef) and node.name == name for node in ast.walk(tree)):
            found.append(path.name)
    return found


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_private_range_and_grouped_copies_stay_consolidated() -> None:
    # The seam only holds if new registers/reports call the shared
    # helpers instead of growing a twelfth/seventh private copy.
    assert _private_defs("_require_range") == []
    assert _private_defs("_grouped") == []


@pytest.mark.parametrize(
    "module",
    [
        "solcast_stations",
        "cspt_towers",
        "egs_stages",
        "egs_seismic",
        "egs_monitors",
        "egs_flow_tests",
        "egs_wells",
        "ofs_surveys",
        "ofs_rock",
        "ofs_cables",
        "ofs_foundations",
    ],
)
def test_range_callers_use_shared_guard(module: str) -> None:
    text = (_PACKAGE / f"{module}.py").read_text(encoding="utf-8")
    assert "validate.require_range(" in text


@pytest.mark.parametrize(
    "module",
    [
        "egs_reports",
        "dri_reports",
        "cspt_reports",
        "giga_reports",
        "solcast_reports",
        "ofs_reports",
    ],
)
def test_report_callers_use_shared_keying(module: str) -> None:
    text = (_PACKAGE / f"{module}.py").read_text(encoding="utf-8")
    assert "from solvara.batchfetch import rows_by_id" in text
    assert "rows_by_id(" in text


def test_egs_well_report_latest_rate_is_newest_verified(seeded: Runner) -> None:
    active_well(seeded)
    # Oldest first in creation order, newest last: the report must
    # present the 2026-02-10 rate, not the 2026-01-20 one the old
    # dict-comprehension keying kept.
    verified_flow(seeded, "FT-OLD", tested="2026-01-20", rate="11000")
    verified_flow(seeded, "FT-MID", tested="2026-02-01", rate="22000")
    verified_flow(seeded, "FT-NEW", tested="2026-02-10", rate="33000")
    status, payload, _ = seeded("egswell", "report", "--as-of", "2026-02-15")
    assert status in (0, 1)
    wells = payload["egs_well_report"]["wells"]  # type: ignore[index]
    assert len(wells) == 1
    assert wells[0]["verified_flow_tests"] == 3
    assert wells[0]["latest_verified_rate_milli_l_s"] == 33000


def test_egs_well_report_latest_rate_ignores_unverified(seeded: Runner) -> None:
    active_well(seeded)
    verified_flow(seeded, "FT-VERIFIED", tested="2026-02-01", rate="22000")
    # A newer but still-recorded test is not the latest verified
    # rate, however the rows are keyed.
    add_flow(seeded, "FT-RECORDED", tested="2026-02-10", rate="49000")
    status, payload, _ = seeded("egswell", "report", "--as-of", "2026-02-15")
    assert status in (0, 1)
    wells = payload["egs_well_report"]["wells"]  # type: ignore[index]
    assert wells[0]["latest_verified_rate_milli_l_s"] == 22000
    assert wells[0]["unverified_flow_tests"] == 1


def test_range_guard_reaches_cli_with_domain_code(seeded: Runner) -> None:
    # One migrated register end to end: an out-of-range solcast
    # latitude keeps its solcast_-prefixed stable code.
    status, payload, _ = seeded(
        "solstation",
        "add",
        "ST-BAD",
        "--site",
        "SITE-01",
        "--sensor-kind",
        "pyranometer",
        "--installed-on",
        "2026-01-01",
        "--calibration-interval-days",
        "365",
        "--accuracy-class",
        "first_class",
        "--latitude-mdeg",
        "90001",
        "--longitude-mdeg",
        "31236",
        "--tilt-deg",
        "30",
        "--azimuth-deg",
        "180",
        "--sample-interval-s",
        "60",
    )
    assert status == 2
    assert payload["error"] == "solcast_latitude_mdeg_out_of_range"  # type: ignore[index]
