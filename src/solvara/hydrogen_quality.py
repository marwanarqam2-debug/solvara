"""Hydrogen quality tests against storage vessels or production runs.

Each test samples exactly one source — a storage vessel's inventory
or one day's production record — and records purity, contaminants
and a pass/fail result from a named tester. A pass below 99.0%
purity is refused as inconsistent; fuel-cell grade (>= 99.9%) is
derived and flagged on every presentation, since that threshold is
what offtake buyers for fuel-cell fleets contract against. A fail
at high purity stays recordable: contaminants, not purity, are
often the reason.
"""

from __future__ import annotations

from solvara import entity, hydrogen, hydrogen_storage, validate
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import mean_int, ratio_bp

RESULTS = ("pass", "fail")
PASS_MINIMUM_BP = 9_900
FUEL_CELL_MINIMUM_BP = 9_990

_SELECT = (
    "SELECT quality_tests.*, hydrogen_storage.code AS storage_code,"
    " hydrogen_production.code AS production_code,"
    " COALESCE(storage_sites.code, production_sites.code) AS site_code"
    " FROM quality_tests"
    " LEFT JOIN hydrogen_storage ON hydrogen_storage.id = quality_tests.storage_id"
    " LEFT JOIN sites AS storage_sites ON storage_sites.id = hydrogen_storage.site_id"
    " LEFT JOIN hydrogen_production"
    "   ON hydrogen_production.id = quality_tests.production_id"
    " LEFT JOIN electrolysers ON electrolysers.id = hydrogen_production.electrolyser_id"
    " LEFT JOIN sites AS production_sites"
    "   ON production_sites.id = electrolysers.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("storage", "storage_code"),
    ("production", "production_code"),
    ("site", "site_code"),
    "test_on",
    "purity_bp",
    entity.bp_field("purity_percent", "purity_bp"),
    "contaminants",
    "result",
    "tester",
    "note",
    "created_at",
)
quality_row = entity.row_lookup(_SELECT, "quality_tests", "quality test")


def grade(purity_bp: int) -> str:
    """Purity grade label: fuel_cell, industrial or substandard."""
    if purity_bp >= FUEL_CELL_MINIMUM_BP:
        return "fuel_cell"
    if purity_bp >= PASS_MINIMUM_BP:
        return "industrial"
    return "substandard"


def present_quality(row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    purity = int(row["purity_bp"])
    presented["fuel_cell_grade"] = purity >= FUEL_CELL_MINIMUM_BP
    presented["grade"] = grade(purity)
    presented["source_kind"] = "storage" if row["storage_id"] is not None else "production"
    return presented


def get_quality_test(store: Store, code: str) -> Payload:
    return present_quality(quality_row(store, code))


def list_quality_tests(
    store: Store,
    *,
    storage_code: str | None = None,
    production_code: str | None = None,
    result: str | None = None,
) -> list[Payload]:
    rows = entity.list_filtered(
        store,
        _SELECT,
        _SPEC,
        "quality_tests.test_on, quality_tests.code",
        (
            ("hydrogen_storage.code", validate.optional_code(storage_code)),
            ("hydrogen_production.code", validate.optional_code(production_code)),
            (
                "quality_tests.result",
                validate.optional_choice(result, RESULTS, "result"),
            ),
        ),
    )
    return [get_quality_test(store, str(row["code"])) for row in rows]


def add_quality_test(
    store: Store,
    actor: str,
    *,
    code: str,
    test_on: str,
    purity_bp: int,
    result: str,
    tester: str,
    storage_code: str | None = None,
    production_code: str | None = None,
    contaminants: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(test_on, "test_on")
    result = validate.require_choice(result, RESULTS, "result")
    tester = validate.require_name(tester, "tester")
    if not 0 <= purity_bp <= 10_000:
        raise ValidationError("purity must be between 0% and 100%", code="percent_out_of_range")
    if result == "pass" and purity_bp < PASS_MINIMUM_BP:
        raise ValidationError(
            f"purity {purity_bp / 100:.2f}% cannot pass; the pass floor"
            f" is {PASS_MINIMUM_BP / 100:.2f}%",
            code="purity_below_pass_floor",
        )
    if (storage_code is None) == (production_code is None):
        raise ValidationError(
            "a quality test samples exactly one of --storage or --production",
            code="quality_source_required",
        )
    contaminants = validate.optional_text(contaminants, "contaminants")
    note = validate.optional_text(note, "note")
    with store.transaction():
        storage_id: object = None
        production_id: object = None
        source = ""
        if storage_code is not None:
            storage = hydrogen_storage.storage_row(store, storage_code)
            if int(storage["inventory_kg_milli"]) <= 0:
                raise ValidationError(
                    f"hydrogen storage {storage_code} is empty; nothing to sample",
                    code="storage_empty",
                )
            storage_id = storage["id"]
            source = f"storage {storage_code}"
        if production_code is not None:
            production = hydrogen.production_row(store, production_code)
            if day.isoformat() < str(production["period_on"]):
                raise ValidationError(
                    f"test_on {day} precedes production period" f" {production['period_on']}",
                    code="test_before_production",
                )
            production_id = production["id"]
            source = f"production {production_code}"
        return entity.create_row(
            store,
            actor,
            table="quality_tests",
            label="quality test",
            values={
                "code": code,
                "storage_id": storage_id,
                "production_id": production_id,
                "test_on": day.isoformat(),
                "purity_bp": purity_bp,
                "contaminants": contaminants,
                "result": result,
                "tester": tester,
                "note": note,
            },
            audit_action="h2quality.add",
            entity="quality_test",
            detail=f"{result} {purity_bp / 100:.2f}% on {source}",
            present_row=lambda s, c: get_quality_test(s, c),
        )


def quality_summary(
    store: Store, *, storage_code: str | None = None, site_code: str | None = None
) -> Payload:
    """Pass/fuel-cell rates and latest result per sampled source."""
    tests = list_quality_tests(store, storage_code=storage_code)
    if site_code is not None:
        tests = [test for test in tests if test["site"] == site_code]
    passed = [test for test in tests if test["result"] == "pass"]
    fuel_cell = [test for test in tests if test["fuel_cell_grade"]]
    latest: dict[str, Payload] = {}
    for test in tests:  # chronological, so later rows overwrite
        key = str(test["storage"] or test["production"])
        latest[key] = test
    return {
        "storage": storage_code,
        "site": site_code,
        "test_count": len(tests),
        "pass_count": len(passed),
        "fail_count": len(tests) - len(passed),
        "pass_bp": ratio_bp(len(passed), len(tests)),
        "fuel_cell_count": len(fuel_cell),
        "mean_purity_bp": mean_int([int(test["purity_bp"]) for test in tests]),
        "min_purity_bp": min((int(test["purity_bp"]) for test in tests), default=None),
        "failed": bool(latest) and any(test["result"] == "fail" for test in latest.values()),
        "latest": [
            {
                "source": source,
                "source_kind": test["source_kind"],
                "site": test["site"],
                "test": test["code"],
                "test_on": test["test_on"],
                "purity_bp": test["purity_bp"],
                "grade": test["grade"],
                "result": test["result"],
            }
            for source, test in sorted(latest.items())
        ],
    }
