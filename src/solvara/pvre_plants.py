"""PV recycling plants: the recovery envelope itself.

A plant fixes what every dismantling line, intake batch,
recovery run and offtake certificate is judged against: the
site and permit it operates under, design intake per day, the
storage envelope a single batch may not exceed, the recovery
target verified runs must meet in aggregate, and the hazardous
cap no run may pass. Storage holds at least a day of design
intake. Approval is second-person and needs a permit reference
and operating dismantling capacity covering design intake, so
the plant is not a weighbridge waiting on lines it does not
have; going operating needs an operating line; retiring needs
every line stood down and no open batch, unverified run or
unconfirmed certificate. Line capacity, intake, verified
yields and certified mass are derived from child rows, never
typed. Distinct from battery recycling, second-life module
reuse and PV manufacturing registers.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_positive

PLANT_STATUSES = ("draft", "approved", "operating", "suspended", "retired")
PLANT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "retired"),
    "approved": ("operating", "retired"),
    "operating": ("suspended", "retired"),
    "suspended": ("operating", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "approved", "operating", "suspended")

_SELECT = (
    "SELECT pvre_plants.*, sites.code AS site_code,"
    " sites.status AS site_status FROM pvre_plants"
    " JOIN sites ON sites.id = pvre_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "status",
    "permit_ref",
    "design_intake_g_day",
    entity.tonnes_field("design_intake_tonnes_day", "design_intake_g_day"),
    "storage_capacity_g",
    entity.tonnes_field("storage_capacity_tonnes", "storage_capacity_g"),
    "recovery_target_bp",
    entity.bp_field("recovery_target_percent", "recovery_target_bp"),
    "hazardous_cap_bp",
    entity.bp_field("hazardous_cap_percent", "hazardous_cap_bp"),
    "starts_on",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
plant_row = entity.row_lookup(_SELECT, "pvre_plants", "PV recycling plant", "pvre_plant_not_found")


def line_totals(store: Store, plant_id: object) -> Row:
    """Line counts and capacity from live rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " COALESCE(SUM(status <> 'void'), 0) AS lines,"
            " COALESCE(SUM(status = 'operating'), 0) AS operating_lines,"
            " COALESCE(SUM(status = 'maintenance'), 0) AS maintenance_lines,"
            " COALESCE(SUM(CASE WHEN status NOT IN ('void','retired')"
            "   THEN capacity_g_day END), 0) AS line_capacity_g_day,"
            " COALESCE(SUM(CASE WHEN status = 'operating'"
            "   THEN capacity_g_day END), 0) AS operating_capacity_g_day"
            " FROM pvre_lines WHERE plant_id = ?",
            (plant_id,),
        )
    )


def present_plant(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    lines = line_totals(store, row["id"])
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM pvre_batches WHERE plant_id = ?"
            "   AND status <> 'rejected') AS batches,"
            " (SELECT COUNT(*) FROM pvre_batches WHERE plant_id = ?"
            "   AND status = 'quarantined') AS quarantined_batches,"
            " (SELECT COALESCE(SUM(intake_g), 0) FROM pvre_batches"
            "   WHERE plant_id = ? AND status <> 'rejected') AS intake_g,"
            " (SELECT COUNT(*) FROM pvre_runs r JOIN pvre_batches b"
            "   ON b.id = r.batch_id WHERE b.plant_id = ?"
            "   AND r.status = 'verified') AS verified_runs,"
            " (SELECT COUNT(*) FROM pvre_runs r JOIN pvre_batches b"
            "   ON b.id = r.batch_id WHERE b.plant_id = ?"
            "   AND r.status = 'recorded') AS unverified_runs,"
            " (SELECT COALESCE(SUM(r.input_g), 0) FROM pvre_runs r"
            "   JOIN pvre_batches b ON b.id = r.batch_id"
            "   WHERE b.plant_id = ? AND r.status = 'verified')"
            "   AS verified_input_g,"
            " (SELECT COALESCE(SUM(r.glass_g + r.silicon_g + r.silver_g"
            "   + r.copper_g), 0) FROM pvre_runs r"
            "   JOIN pvre_batches b ON b.id = r.batch_id"
            "   WHERE b.plant_id = ? AND r.status = 'verified')"
            "   AS recovered_g,"
            " (SELECT COALESCE(SUM(r.hazardous_g), 0) FROM pvre_runs r"
            "   JOIN pvre_batches b ON b.id = r.batch_id"
            "   WHERE b.plant_id = ? AND r.status = 'verified')"
            "   AS hazardous_g,"
            " (SELECT COUNT(*) FROM pvre_certs WHERE plant_id = ?"
            "   AND status = 'issued') AS issued_certs,"
            " (SELECT COALESCE(SUM(mass_g), 0) FROM pvre_certs"
            "   WHERE plant_id = ? AND status = 'confirmed')"
            "   AS certified_g",
            (row["id"],) * 10,
        )
    )
    presented.update(
        entity.int_totals(
            lines,
            "lines",
            "operating_lines",
            "maintenance_lines",
            "line_capacity_g_day",
            "operating_capacity_g_day",
        )
    )
    presented.update(
        entity.int_totals(
            counts,
            "batches",
            "quarantined_batches",
            "intake_g",
            "verified_runs",
            "unverified_runs",
            "verified_input_g",
            "recovered_g",
            "hazardous_g",
            "issued_certs",
            "certified_g",
        )
    )
    design = int(row["design_intake_g_day"])
    presented["operating_cover_bp"] = ratio_bp(int(lines["operating_capacity_g_day"]), design)
    presented["storage_days_milli"] = int(row["storage_capacity_g"]) * 1000 // design
    presented["recovery_bp"] = ratio_bp(int(counts["recovered_g"]), int(counts["verified_input_g"]))
    presented["hazardous_bp"] = ratio_bp(
        int(counts["hazardous_g"]), int(counts["verified_input_g"])
    )
    return presented


get_plant = entity.derived_presenter(plant_row, present_plant)
list_plants = entity.presenting_lister(
    "list_plants",
    _SELECT,
    _SPEC,
    "pvre_plants.starts_on, pvre_plants.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "pvre_plants.status", validate.choice_filter(PLANT_STATUSES, "status")),
    ),
    get_plant,
)


def require_open_plant(store: Store, code: str) -> Row:
    """Plant row for a child record; retired plants take none."""
    row = plant_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"PV recycling plant {code} is {row['status']}", code="pvre_plant_closed"
        )
    return row


def add_plant(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    design_intake_g_day: int,
    storage_capacity_g: int,
    recovery_target_bp: int,
    hazardous_cap_bp: int,
    starts_on: str,
    permit_ref: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    require_positive(design_intake_g_day, "design_intake")
    require_positive(storage_capacity_g, "storage_capacity")
    if storage_capacity_g < design_intake_g_day:
        raise errors.ValidationError(
            "storage holds less than a day of design intake",
            code="pvre_storage_below_a_day",
        )
    if not 5000 <= recovery_target_bp <= 9900:
        raise errors.ValidationError(
            "recovery target must be between 50% and 99%",
            code="pvre_recovery_target_out_of_range",
        )
    if not 10 <= hazardous_cap_bp <= 1000:
        raise errors.ValidationError(
            "hazardous cap must be between 0.1% and 10%",
            code="pvre_hazardous_cap_out_of_range",
        )
    starts = parse_day(starts_on, "starts_on").isoformat()
    permit_ref = validate.optional_text(permit_ref, "permit_ref", max_len=80)
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="pvre_plants",
            label="PV recycling plant",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "status": "draft",
                "permit_ref": permit_ref,
                "design_intake_g_day": design_intake_g_day,
                "storage_capacity_g": storage_capacity_g,
                "recovery_target_bp": recovery_target_bp,
                "hazardous_cap_bp": hazardous_cap_bp,
                "starts_on": starts,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="pvreplant.add",
            entity="pvre_plant",
            detail=f"{site_code} intake {design_intake_g_day}g/day",
            present_row=lambda s, c: get_plant(s, c),
        )


def _approval_guard(store: Store, row: Row) -> None:
    if not str(row["permit_ref"]).strip():
        raise errors.ConflictError(
            f"PV recycling plant {row['code']} has no permit_ref",
            code="pvre_permit_ref_missing",
        )
    lines = line_totals(store, row["id"])
    if int(lines["operating_capacity_g_day"]) < int(row["design_intake_g_day"]):
        raise errors.ConflictError(
            f"PV recycling plant {row['code']} operating line capacity"
            f" {lines['operating_capacity_g_day']}g/day covers less"
            " than design intake",
            code="pvre_line_capacity_too_small",
        )


def _retire_guard(store: Store, row: Row) -> None:
    blockers = (
        (
            "SELECT code FROM pvre_lines WHERE plant_id = ?"
            " AND status IN ('operating','maintenance')"
            " ORDER BY code LIMIT 1",
            "line still operating",
            "pvre_lines_operating",
        ),
        (
            "SELECT code FROM pvre_batches WHERE plant_id = ?"
            " AND status IN ('received','quarantined','accepted')"
            " ORDER BY code LIMIT 1",
            "open intake batch",
            "pvre_batches_open",
        ),
        (
            "SELECT r.code FROM pvre_runs r JOIN pvre_batches b"
            " ON b.id = r.batch_id WHERE b.plant_id = ?"
            " AND r.status = 'recorded' ORDER BY r.code LIMIT 1",
            "unverified recovery run",
            "pvre_runs_unverified",
        ),
        (
            "SELECT code FROM pvre_certs WHERE plant_id = ?"
            " AND status = 'issued' ORDER BY code LIMIT 1",
            "unconfirmed offtake certificate",
            "pvre_certs_unconfirmed",
        ),
    )
    entity.require_no_blockers(store, row, "PV recycling plant", blockers)


def set_plant_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, PLANT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = plant_row(store, code)
        entity.check_transition(
            "PV recycling plant", code, str(row["status"]), target, PLANT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.second_person(
                row, "created_by", actor, "PV recycling plant", code, "drafted", "approve it"
            )
            _approval_guard(store, row)
            extra = {"approved_by": actor, "approved_on": day}
        if target == "operating":
            if row["site_status"] == "decommissioned":
                raise errors.ConflictError(
                    f"site {row['site_code']} is decommissioned", code="site_closed"
                )
            if not int(line_totals(store, row["id"])["operating_lines"]):
                raise errors.ConflictError(
                    f"PV recycling plant {code} has no operating line",
                    code="pvre_no_operating_line",
                )
        if target == "retired":
            entity.second_person(
                row, "created_by", actor, "PV recycling plant", code, "drafted", "retire it"
            )
            if day < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes starts_on {row['starts_on']}",
                    code="pvre_retired_before_start",
                )
            _retire_guard(store, row)
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="pvre_plants",
            label="PV recycling plant",
            row=row,
            target=target,
            transitions=PLANT_TRANSITIONS,
            audit_action="pvreplant.status",
            entity="pvre_plant",
            extra=extra,
        )
        return get_plant(store, code)
