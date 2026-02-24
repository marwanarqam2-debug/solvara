"""CSP towers: the structure every receiver ledger hangs from.

A tower binds one tower-technology plant to one of its heliostat
fields and one of its receivers, and fixes the envelope the child
ledgers are judged against: structure height and receiver
elevation, how many aim points the aiming strategy may use, the
design and limiting receiver flux, and how often heliostats must
be recalibrated and receiver panels stress-checked. One live
tower per receiver, so a receiver cannot be aimed at from two
structures at once. Approval is second-person and needs a
verified passing flux map and a verified passing (or conditional)
thermal-stress check covering the approval date: a tower never
operates on an unmapped flux distribution or an unchecked
receiver, and returning from suspension re-checks that cover.
Retiring is second-person and needs no unverified child record.
Child figures are derived from calibration/stress/flux rows,
never typed.
"""

from __future__ import annotations

from solvara import csp, csp_fields, csp_thermal, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

TOWER_STATUSES = ("draft", "active", "suspended", "retired")
TOWER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")

_SELECT = (
    "SELECT cspt_towers.*, csp_plants.code AS plant_code,"
    " heliostat_fields.code AS field_code,"
    " heliostat_fields.mirror_count AS mirror_count,"
    " csp_receivers.code AS receiver_code, sites.code AS site_code"
    " FROM cspt_towers"
    " JOIN csp_plants ON csp_plants.id = cspt_towers.plant_id"
    " JOIN heliostat_fields ON heliostat_fields.id = cspt_towers.field_id"
    " JOIN csp_receivers ON csp_receivers.id = cspt_towers.receiver_id"
    " JOIN sites ON sites.id = csp_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("field", "field_code"),
    ("receiver", "receiver_code"),
    ("site", "site_code"),
    "status",
    "commissioned_on",
    "height_m",
    "receiver_elevation_m",
    "aim_point_count",
    "design_flux_kw_m2",
    "max_flux_kw_m2",
    "calibration_interval_days",
    "stress_interval_days",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
tower_row = entity.row_lookup(_SELECT, "cspt_towers", "csp tower", "cspt_tower_not_found")


def tower_totals(store: Store, tower_id: object) -> Row:
    """Child-record figures derived from the three tower ledgers."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM cspt_calibrations"
            "   WHERE tower_id = ? AND status <> 'void')"
            "   AS calibrations,"
            " (SELECT COUNT(*) FROM cspt_calibrations"
            "   WHERE tower_id = ? AND status = 'verified'"
            "   AND result IN ('pass','conditional'))"
            "   AS verified_calibrations,"
            " (SELECT COUNT(DISTINCT heliostat_ref)"
            "   FROM cspt_calibrations WHERE tower_id = ?"
            "   AND status = 'verified'"
            "   AND result IN ('pass','conditional'))"
            "   AS calibrated_heliostats,"
            " (SELECT MAX(expires_on) FROM cspt_calibrations"
            "   WHERE tower_id = ? AND status = 'verified'"
            "   AND result IN ('pass','conditional'))"
            "   AS calibration_expires_on,"
            " (SELECT COUNT(*) FROM cspt_stress_checks"
            "   WHERE tower_id = ? AND status <> 'void')"
            "   AS stress_checks,"
            " (SELECT MAX(next_due_on) FROM cspt_stress_checks"
            "   WHERE tower_id = ? AND status = 'verified'"
            "   AND result IN ('pass','conditional'))"
            "   AS stress_next_due_on,"
            " (SELECT COUNT(*) FROM cspt_flux_maps"
            "   WHERE tower_id = ? AND status <> 'void') AS flux_maps,"
            " (SELECT MAX(expires_on) FROM cspt_flux_maps"
            "   WHERE tower_id = ? AND status = 'verified'"
            "   AND result = 'pass') AS flux_expires_on,"
            " (SELECT COUNT(*) FROM cspt_calibrations"
            "   WHERE tower_id = ? AND status = 'recorded')"
            "  + (SELECT COUNT(*) FROM cspt_stress_checks"
            "   WHERE tower_id = ? AND status = 'recorded')"
            "  + (SELECT COUNT(*) FROM cspt_flux_maps"
            "   WHERE tower_id = ? AND status = 'recorded')"
            "   AS unverified_records",
            (tower_id,) * 11,
        )
    )


def present_tower(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = tower_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "calibrations",
            "verified_calibrations",
            "calibrated_heliostats",
            "stress_checks",
            "flux_maps",
            "unverified_records",
        )
    )
    presented["calibration_expires_on"] = totals["calibration_expires_on"]
    presented["stress_next_due_on"] = totals["stress_next_due_on"]
    presented["flux_expires_on"] = totals["flux_expires_on"]
    presented["mirror_count"] = int(row["mirror_count"])
    presented["calibrated_bp"] = ratio_bp(
        int(totals["calibrated_heliostats"]), int(row["mirror_count"])
    )
    presented["flux_headroom_kw_m2"] = int(row["max_flux_kw_m2"]) - int(row["design_flux_kw_m2"])
    return presented


get_tower = entity.derived_presenter(tower_row, present_tower)
list_towers = entity.presenting_lister(
    "list_towers",
    _SELECT,
    _SPEC,
    "cspt_towers.commissioned_on, cspt_towers.code",
    (
        ("plant_code", "csp_plants.code", validate.optional_code),
        ("field_code", "heliostat_fields.code", validate.optional_code),
        ("receiver_code", "csp_receivers.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "cspt_towers.status", validate.choice_filter(TOWER_STATUSES, "status")),
    ),
    get_tower,
)


def require_open_tower(store: Store, code: str) -> Row:
    """Tower row for a child record; retired towers take none."""
    row = tower_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"csp tower {code} is {row['status']}",
            code="cspt_tower_retired",
        )
    return row


def _require_range(label: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"cspt_{label}_out_of_range",
        )


def add_tower(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    field_code: str,
    receiver_code: str,
    commissioned_on: str,
    height_m: int,
    receiver_elevation_m: int,
    aim_point_count: int,
    design_flux_kw_m2: int,
    max_flux_kw_m2: int,
    calibration_interval_days: int = 180,
    stress_interval_days: int = 365,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    _require_range("height_m", height_m, 20, 400)
    _require_range("receiver_elevation_m", receiver_elevation_m, 10, 400)
    _require_range("aim_point_count", aim_point_count, 1, 500)
    _require_range("design_flux_kw_m2", design_flux_kw_m2, 50, 2000)
    _require_range("max_flux_kw_m2", max_flux_kw_m2, 50, 2500)
    _require_range("calibration_interval_days", calibration_interval_days, 7, 730)
    _require_range("stress_interval_days", stress_interval_days, 7, 730)
    if receiver_elevation_m > height_m:
        raise errors.ValidationError(
            "receiver_elevation_m cannot exceed height_m: the receiver"
            " sits on the tower, not above it",
            code="cspt_receiver_above_tower",
        )
    if max_flux_kw_m2 < design_flux_kw_m2:
        raise errors.ValidationError(
            "max_flux_kw_m2 must be at least design_flux_kw_m2",
            code="cspt_flux_limit_below_design",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = csp.require_live_plant(store, plant_code)
        if plant["technology"] != "tower":
            raise errors.ConflictError(
                f"csp plant {plant_code} is {plant['technology']};"
                " only tower plants carry a receiver tower",
                code="cspt_plant_not_tower",
            )
        field = csp_fields.require_live_field(store, field_code)
        receiver = csp_thermal.require_live_receiver(store, receiver_code)
        for label, row in (("field", field), ("receiver", receiver)):
            if int(row["plant_id"]) != int(plant["id"]):
                raise errors.ConflictError(
                    f"{label} {row['code']} is not at plant {plant_code}",
                    code=f"cspt_{label}_plant_mismatch",
                )
        clash = store.fetch_one(
            "SELECT code FROM cspt_towers WHERE receiver_id = ?" " AND status <> 'retired'",
            (receiver["id"],),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"receiver {receiver_code} already sits on live tower {clash['code']}",
                code="cspt_receiver_already_towered",
            )
        return entity.create_row(
            store,
            actor,
            table="cspt_towers",
            label="csp tower",
            values={
                "code": code,
                "plant_id": plant["id"],
                "field_id": field["id"],
                "receiver_id": receiver["id"],
                "status": "draft",
                "commissioned_on": commissioned,
                "height_m": height_m,
                "receiver_elevation_m": receiver_elevation_m,
                "aim_point_count": aim_point_count,
                "design_flux_kw_m2": design_flux_kw_m2,
                "max_flux_kw_m2": max_flux_kw_m2,
                "calibration_interval_days": calibration_interval_days,
                "stress_interval_days": stress_interval_days,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="csptower.add",
            entity="cspt_tower",
            detail=f"{plant_code} {receiver_code} {height_m}m",
            present_row=lambda s, c: get_tower(s, c),
        )


def _covering(store: Store, table: str, day: str, tower_id: object) -> Row | None:
    results = "'pass'" if table == "cspt_flux_maps" else "'pass','conditional'"
    start = "mapped_on" if table == "cspt_flux_maps" else "checked_on"
    end = "expires_on" if table == "cspt_flux_maps" else "next_due_on"
    return store.fetch_one(
        f"SELECT code, {end} AS until_on FROM {table}"  # noqa: S608 - fixed names
        f" WHERE tower_id = ? AND status = 'verified'"
        f" AND result IN ({results}) AND {start} <= ? AND {end} >= ?"
        f" ORDER BY {end} DESC LIMIT 1",
        (tower_id, day, day),
    )


def set_tower_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, TOWER_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = tower_row(store, code)
        entity.check_transition("csp tower", code, str(row["status"]), target, TOWER_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="cspt_activated_before_commissioned",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row,
                    "created_by",
                    actor,
                    "csp tower",
                    code,
                    "registered",
                    "approve it",
                )
                extra = {"approved_by": actor, "approved_on": day}
            if _covering(store, "cspt_flux_maps", day, row["id"]) is None:
                raise errors.ConflictError(
                    f"csp tower {code} has no verified passing flux map"
                    f" covering {day}; map and verify before operating",
                    code="cspt_flux_not_covering",
                )
            if _covering(store, "cspt_stress_checks", day, row["id"]) is None:
                raise errors.ConflictError(
                    f"csp tower {code} has no verified passing"
                    f" thermal-stress check covering {day}; check and"
                    " verify before operating",
                    code="cspt_stress_not_covering",
                )
        if target == "retired":
            entity.second_person(
                row,
                "created_by",
                actor,
                "csp tower",
                code,
                "registered",
                "retire it",
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="cspt_retired_before_commissioned",
                )
            blockers = tuple(
                (
                    f"SELECT code FROM {table} WHERE tower_id = ?"  # noqa: S608
                    " AND status = 'recorded' ORDER BY code LIMIT 1",
                    label,
                    f"cspt_{table[5:]}_unverified",
                )
                for table, label in (
                    ("cspt_calibrations", "unverified heliostat calibration"),
                    ("cspt_stress_checks", "unverified stress check"),
                    ("cspt_flux_maps", "unverified flux map"),
                )
            )
            entity.require_no_blockers(store, row, "csp tower", blockers)
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="cspt_towers",
            label="csp tower",
            row=row,
            target=target,
            transitions=TOWER_TRANSITIONS,
            audit_action="csptower.status",
            entity="cspt_tower",
            extra=extra,
        )
        return get_tower(store, code)
