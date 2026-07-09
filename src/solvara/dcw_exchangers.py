"""Heat exchangers: the units that move hall heat into the loop.

An exchanger is one plate, shell-and-tube or air-coil unit in
one recovery plant, with its rated power and measured
effectiveness, approach temperature and pressure drop. The
rating may not exceed the plant's rated recovery, and the
grade is derived, never typed: prime when effectiveness,
approach and pressure drop all meet the prime band for its
kind, standard when they meet the looser band, degraded
otherwise -- a fouled plate pack shows up as a widening
approach and a rising pressure drop long before it fails
outright. The pass/fail result is derived against fixed
service floors (effectiveness and pressure drop), so a unit
can grade standard for its kind yet fail service, or grade
degraded on approach alone yet pass. Delivered figures are
derived from the delivery runs that ran through the unit.
Approval is second-person, and a degraded or failed unit may
not be approved: it is cleaned or replaced, not run.
Decommissioning needs no unverified run left open. One live
exchanger reference per plant.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import dcw_plants as plants
from solvara.dcw_plants import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

EXCHANGER_KINDS = ("plate", "shell_tube", "air_coil")
EXCHANGER_STATUSES = ("registered", "approved", "decommissioned", "rejected")
EXCHANGER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "registered": ("approved", "rejected"),
    "approved": ("decommissioned", "rejected"),
    "decommissioned": (),
    "rejected": (),
}
RESULTS = ("pass", "fail")
GRADES = ("prime", "standard", "degraded")
# Prime band: (min effectiveness bp, max approach milli-degC,
# max pressure drop milli-bar) per kind. Plate packs approach
# closest; air coils never will.
PRIME_BAND = {
    "plate": (9_000, 3_000, 80_000),
    "shell_tube": (8_500, 5_000, 60_000),
    "air_coil": (8_000, 8_000, 40_000),
}
# Standard band: in service, but no longer prime.
STANDARD_BAND = {
    "plate": (8_000, 6_000, 150_000),
    "shell_tube": (7_500, 9_000, 120_000),
    "air_coil": (7_000, 12_000, 80_000),
}
# Service floors for the pass/fail result, kind-independent.
MIN_SERVICE_EFFECTIVENESS_BP = 7_500
MAX_SERVICE_PRESSURE_DROP_MILLI_BAR = 150_000

_SELECT = (
    "SELECT dcw_exchangers.*, dcw_plants.code AS plant_code,"
    " sites.code AS site_code"
    " FROM dcw_exchangers"
    " JOIN dcw_plants ON dcw_plants.id = dcw_exchangers.plant_id"
    " JOIN sites ON sites.id = dcw_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "exchanger_ref",
    "exchanger_kind",
    "status",
    "installed_on",
    "rated_kw_milli",
    "effectiveness_bp",
    "approach_temp_milli_c",
    "pressure_drop_milli_bar",
    "grade",
    "result",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
exchanger_row = entity.row_lookup(
    _SELECT, "dcw_exchangers", "heat exchanger", "dcw_exchanger_not_found"
)


def _in_band(
    exchanger_kind: str,
    effectiveness_bp: int,
    approach_temp_milli_c: int,
    pressure_drop_milli_bar: int,
    band: dict[str, tuple[int, int, int]],
) -> bool:
    min_effectiveness, max_approach, max_drop = band[exchanger_kind]
    return (
        effectiveness_bp >= min_effectiveness
        and approach_temp_milli_c <= max_approach
        and pressure_drop_milli_bar <= max_drop
    )


def exchanger_grade(
    exchanger_kind: str,
    effectiveness_bp: int,
    approach_temp_milli_c: int,
    pressure_drop_milli_bar: int,
) -> str:
    """Prime/standard/degraded from the measured unit evidence."""
    kind = validate.require_choice(exchanger_kind, EXCHANGER_KINDS, "exchanger_kind")
    if _in_band(
        kind, effectiveness_bp, approach_temp_milli_c, pressure_drop_milli_bar, PRIME_BAND
    ):
        return "prime"
    if _in_band(
        kind,
        effectiveness_bp,
        approach_temp_milli_c,
        pressure_drop_milli_bar,
        STANDARD_BAND,
    ):
        return "standard"
    return "degraded"


def derive_result(effectiveness_bp: int, pressure_drop_milli_bar: int) -> str:
    """Pass/fail against the service floors, compared exactly."""
    ok = (
        effectiveness_bp >= MIN_SERVICE_EFFECTIVENESS_BP
        and pressure_drop_milli_bar <= MAX_SERVICE_PRESSURE_DROP_MILLI_BAR
    )
    return "pass" if ok else "fail"


def run_totals(store: Store, exchanger_id: object) -> Row:
    """Delivery figures derived from the runs through the unit."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM dcw_runs"
            "   WHERE exchanger_id = ? AND status <> 'void') AS runs,"
            " (SELECT COUNT(*) FROM dcw_runs"
            "   WHERE exchanger_id = ? AND status = 'verified')"
            "   AS verified_runs,"
            " (SELECT COALESCE(SUM(recovered_energy_kwh_milli), 0)"
            "   FROM dcw_runs"
            "   WHERE exchanger_id = ? AND status = 'verified')"
            "   AS verified_recovered_kwh_milli,"
            " (SELECT MAX(ran_on) FROM dcw_runs"
            "   WHERE exchanger_id = ? AND status <> 'void')"
            "   AS last_run_on",
            (exchanger_id,) * 4,
        )
    )


def present_exchanger(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = run_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals, "runs", "verified_runs", "verified_recovered_kwh_milli"
        )
    )
    presented["last_run_on"] = totals["last_run_on"]
    presented["passed"] = row["result"] == "pass"
    return presented


get_exchanger = entity.derived_presenter(exchanger_row, present_exchanger)
list_exchangers = entity.presenting_lister(
    "list_exchangers",
    _SELECT,
    _SPEC,
    "dcw_exchangers.installed_on, dcw_exchangers.code",
    (
        ("plant_code", "dcw_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "exchanger_kind",
            "dcw_exchangers.exchanger_kind",
            validate.choice_filter(EXCHANGER_KINDS, "exchanger_kind"),
        ),
        ("grade", "dcw_exchangers.grade", validate.choice_filter(GRADES, "grade")),
        ("result", "dcw_exchangers.result", validate.choice_filter(RESULTS, "result")),
        (
            "status",
            "dcw_exchangers.status",
            validate.choice_filter(EXCHANGER_STATUSES, "status"),
        ),
    ),
    get_exchanger,
)


def require_approved_exchanger(store: Store, code: str) -> Row:
    """Exchanger row for a delivery run; only approved units run."""
    row = exchanger_row(store, code)
    if row["status"] != "approved":
        raise errors.ConflictError(
            f"heat exchanger {code} is {row['status']};"
            " a delivery run needs an approved exchanger",
            code="dcw_exchanger_not_approved",
        )
    return row


def add_exchanger(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    exchanger_ref: str,
    exchanger_kind: str,
    installed_on: str,
    rated_kw_milli: int,
    effectiveness_bp: int,
    approach_temp_milli_c: int,
    pressure_drop_milli_bar: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    exchanger_ref = validate.require_code(exchanger_ref, "exchanger_ref")
    exchanger_kind = validate.require_choice(
        exchanger_kind, EXCHANGER_KINDS, "exchanger_kind"
    )
    installed = parse_day(installed_on, "installed_on").isoformat()
    require_range("rated_kw_milli", rated_kw_milli, 1_000, 200_000_000)
    require_range("effectiveness_bp", effectiveness_bp, 1, 10_000)
    require_range("approach_temp_milli_c", approach_temp_milli_c, 0, 20_000)
    require_range("pressure_drop_milli_bar", pressure_drop_milli_bar, 0, 500_000)
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = plants.require_open_plant(store, plant_code)
        if installed < str(plant["commissioned_on"]):
            raise errors.ValidationError(
                f"installed_on {installed} precedes plant"
                f" {plant_code}'s commissioned_on"
                f" {plant['commissioned_on']}",
                code="dcw_exchanger_before_plant",
            )
        if rated_kw_milli > int(plant["rated_recovery_kw_milli"]):
            raise errors.ValidationError(
                "rated_kw_milli exceeds the plant's rated recovery",
                code="dcw_exchanger_above_plant_rating",
            )
        clash = store.fetch_one(
            "SELECT code FROM dcw_exchangers WHERE plant_id = ?"
            " AND exchanger_ref = ? AND status <> 'rejected'",
            (plant["id"], exchanger_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"plant {plant_code} already has live exchanger"
                f" {clash['code']} for {exchanger_ref}",
                code="dcw_exchanger_duplicate_ref",
            )
        grade = exchanger_grade(
            exchanger_kind,
            effectiveness_bp,
            approach_temp_milli_c,
            pressure_drop_milli_bar,
        )
        return entity.create_row(
            store,
            actor,
            table="dcw_exchangers",
            label="heat exchanger",
            values={
                "code": code,
                "plant_id": plant["id"],
                "exchanger_ref": exchanger_ref,
                "exchanger_kind": exchanger_kind,
                "status": "registered",
                "installed_on": installed,
                "rated_kw_milli": rated_kw_milli,
                "effectiveness_bp": effectiveness_bp,
                "approach_temp_milli_c": approach_temp_milli_c,
                "pressure_drop_milli_bar": pressure_drop_milli_bar,
                "grade": grade,
                "result": derive_result(effectiveness_bp, pressure_drop_milli_bar),
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "note": note,
            },
            audit_action="dcwexchanger.add",
            entity="dcw_exchanger",
            detail=f"{plant_code} {exchanger_ref} {grade}",
            present_row=lambda s, c: get_exchanger(s, c),
        )


def set_exchanger_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, EXCHANGER_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = exchanger_row(store, code)
        entity.check_transition(
            "heat exchanger", code, str(row["status"]), target, EXCHANGER_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if day < str(row["installed_on"]):
            raise errors.ValidationError(
                f"status change on {day} precedes installed_on {row['installed_on']}",
                code="dcw_exchanger_status_before_installed",
            )
        entity.second_person(
            row, "created_by", actor, "heat exchanger", code, "registered", "change it"
        )
        if target == "approved":
            if row["grade"] == "degraded" or row["result"] != "pass":
                raise errors.ConflictError(
                    f"heat exchanger {code} is {row['grade']} / {row['result']};"
                    " it may not be approved for delivery",
                    code="dcw_exchanger_not_approvable",
                )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "decommissioned":
            entity.require_no_blockers(
                store,
                row,
                "heat exchanger",
                (
                    (
                        "SELECT code FROM dcw_runs"
                        " WHERE exchanger_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified delivery run",
                        "dcw_exchanger_runs_unverified",
                    ),
                ),
            )
        if target == "rejected":
            live = store.fetch_one(
                "SELECT code FROM dcw_runs WHERE exchanger_id = ?"
                " AND status <> 'void' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise errors.ConflictError(
                    f"heat exchanger {code} has delivery run {live['code']};"
                    " it may not be rejected",
                    code="dcw_exchanger_already_run",
                )
        entity.apply_status_change(
            store,
            actor,
            table="dcw_exchangers",
            label="heat exchanger",
            row=row,
            target=target,
            transitions=EXCHANGER_TRANSITIONS,
            audit_action="dcwexchanger.status",
            entity="dcw_exchanger",
            extra=extra,
        )
        return get_exchanger(store, code)


def pass_share_bp(exchangers: list[Payload]) -> int | None:
    """Share of listed exchangers that passed, in bp."""
    passed = sum(1 for row in exchangers if row["result"] == "pass")
    return ratio_bp(passed, len(exchangers))
