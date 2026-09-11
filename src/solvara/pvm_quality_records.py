"""Flash-test results and defect records for module batches.

Split from ``pvm_quality`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``pvm_quality``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, pvm_batches, pvm_lines, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

FLASH_STATUSES = entity.RECORDED_VERIFIED_STATUSES
FLASH_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE
DEFECT_CLASSES = (
    "microcrack",
    "snail_trail",
    "delamination",
    "hot_spot",
    "solder_joint",
    "cell_mismatch",
    "frame_damage",
    "junction_box",
    "glass_break",
    "pid",
    "other",
)
SEVERITIES = ("minor", "major", "critical")
DISPOSITIONS = ("rework", "scrap", "use_as_is", "return_to_supplier")
DEFECT_STATUSES = ("open", "contained", "resolved", "closed")
DEFECT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("contained", "resolved"),
    "contained": ("resolved",),
    "resolved": ("closed",),
    "closed": (),
}

_FLASH_SELECT = (
    "SELECT pvm_flash_tests.*, pvm_batches.code AS batch_code,"
    " pvm_stations.code AS station_code FROM pvm_flash_tests"
    " JOIN pvm_batches ON pvm_batches.id = pvm_flash_tests.batch_id"
    " JOIN pvm_stations ON pvm_stations.id = pvm_flash_tests.station_id"
)
_FLASH_SPEC: entity.Spec = (
    "code",
    ("batch", "batch_code"),
    ("station", "station_code"),
    "tested_on",
    "sample_modules",
    "passed_modules",
    "failed_modules",
    "mean_power_w",
    "min_power_w",
    "max_power_w",
    "status",
    "verified_by",
    "verified_on",
    "created_by",
    *entity.SPEC_TAIL,
)
flash_row = entity.row_lookup(_FLASH_SELECT, "pvm_flash_tests", "flash test")

_DEFECT_SELECT = (
    "SELECT pvm_defects.*, pvm_batches.code AS batch_code,"
    " pvm_stations.code AS station_code FROM pvm_defects"
    " JOIN pvm_batches ON pvm_batches.id = pvm_defects.batch_id"
    " LEFT JOIN pvm_stations ON pvm_stations.id = pvm_defects.station_id"
)
_DEFECT_SPEC: entity.Spec = (
    "code",
    ("batch", "batch_code"),
    ("station", "station_code"),
    "defect_class",
    "severity",
    "quantity",
    "disposition",
    "status",
    "detected_on",
    "resolved_by",
    "resolved_on",
    "created_by",
    *entity.SPEC_TAIL,
)
defect_row = entity.row_lookup(_DEFECT_SELECT, "pvm_defects", "defect")


def present_flash(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _FLASH_SPEC)
    presented["pass_bp"] = ratio_bp(int(row["passed_modules"]), int(row["sample_modules"]))
    batch = pvm_batches.batch_row(store, str(row["batch_code"]))
    presented["mean_vs_nameplate_bp"] = ratio_bp(
        int(row["mean_power_w"]), int(batch["module_power_w"])
    )
    presented["below_nameplate"] = int(row["mean_power_w"]) < int(batch["module_power_w"])
    return presented


get_flash = entity.derived_presenter(flash_row, present_flash)
list_flash = entity.presenting_lister(
    "list_flash",
    _FLASH_SELECT,
    _FLASH_SPEC,
    "pvm_flash_tests.tested_on, pvm_flash_tests.code",
    (
        ("batch_code", "pvm_batches.code", validate.optional_code),
        ("station_code", "pvm_stations.code", validate.optional_code),
        ("status", "pvm_flash_tests.status", validate.choice_filter(FLASH_STATUSES, "status")),
    ),
    get_flash,
)


def add_flash(
    store: Store,
    actor: str,
    *,
    code: str,
    batch_code: str,
    station_code: str,
    tested_on: str,
    sample_modules: int,
    passed_modules: int,
    failed_modules: int,
    mean_power_w: int,
    min_power_w: int,
    max_power_w: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(tested_on, "tested_on").isoformat()
    require_positive(sample_modules, "sample_modules")
    require_non_negative(passed_modules, "passed_modules")
    require_non_negative(failed_modules, "failed_modules")
    if passed_modules + failed_modules != sample_modules:
        raise errors.ValidationError(
            f"passed {passed_modules} + failed {failed_modules} does not"
            f" equal sample {sample_modules}",
            code="flash_sample_mismatch",
        )
    require_positive(mean_power_w, "mean_power")
    require_positive(min_power_w, "min_power")
    require_positive(max_power_w, "max_power")
    if not min_power_w <= mean_power_w <= max_power_w:
        raise errors.ValidationError(
            f"mean power {mean_power_w} W outside measured" f" {min_power_w}..{max_power_w} W",
            code="flash_power_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        batch = pvm_batches.batch_row(store, batch_code)
        if batch["status"] not in ("in_production", "qc_hold"):
            raise errors.ConflictError(
                f"module batch {batch_code} is {batch['status']};"
                " flash tests need a batch in production or on QC hold",
                code="batch_not_in_production",
            )
        if day < str(batch["started_on"]):
            raise errors.ValidationError(
                f"tested_on {day} precedes batch start {batch['started_on']}",
                code="flash_before_batch_start",
            )
        station = pvm_lines.station_row(store, station_code)
        if station["kind"] != "flash_test":
            raise errors.ValidationError(
                f"station {station_code} is a {station['kind']} station;"
                " flash tests need a flash_test station",
                code="station_not_flash_test",
            )
        if station["line_code"] != batch["line_code"]:
            raise errors.ConflictError(
                f"station {station_code} is on line {station['line_code']},"
                f" batch {batch_code} on {batch['line_code']}",
                code="station_line_mismatch",
            )
        if station["status"] != "active":
            raise errors.ConflictError(
                f"station {station_code} is {station['status']}",
                code="station_not_active",
            )
        totals = pvm_batches.batch_totals(store, int(batch["id"]))
        if int(totals["tested_modules"]) + sample_modules > int(batch["planned_modules"]):
            raise errors.ConflictError(
                f"sample {sample_modules} would test"
                f" {int(totals['tested_modules']) + sample_modules} modules"
                f" beyond the {batch['planned_modules']} planned",
                code="flash_over_plan",
            )
        return entity.create_row(
            store,
            actor,
            table="pvm_flash_tests",
            label="flash test",
            values={
                "code": code,
                "batch_id": batch["id"],
                "station_id": station["id"],
                "tested_on": day,
                "sample_modules": sample_modules,
                "passed_modules": passed_modules,
                "failed_modules": failed_modules,
                "mean_power_w": mean_power_w,
                "min_power_w": min_power_w,
                "max_power_w": max_power_w,
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="pvflash.add",
            entity="pvm_flash_test",
            detail=f"{passed_modules}/{sample_modules} passed for {batch_code}",
            present_row=lambda s, c: get_flash(s, c),
        )
