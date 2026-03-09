"""Enhanced geothermal wells: the stimulation envelope.

An EGS well fixes what every stimulation stage, microseismic
event and flow test under it is judged against: one injector,
producer or monitor borehole at one site and pad, its drilled
depth, the reservoir interval inside that depth, the target
temperature of the hot rock, and the pressure/rate envelope
stimulation may never exceed. Monitor wells flow nothing, so
their rate envelope is exactly zero; injectors and producers
must carry a positive one. One live wellbore reference per site,
so the same borehole cannot be registered twice and its stages
double-counted. Approval and retirement are second-person, and
retirement needs no pumping stage and no unverified seismic
event or flow test left open. Stage, fluid, proppant, seismic
and flow figures are derived from child rows, never typed.

Distinct from geothermal production wells (``geo_wells``, the
flowing wells of a hydrothermal plant inside its design flow)
and from geoheat boreholes (``geoheat_wells``, shallow
ground-source loops): this borehole exists to create a reservoir
by stimulation, and its envelope is a safety limit, not a
production promise.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

WELL_ROLES = ("injector", "producer", "monitor")
WELL_STATUSES = ("draft", "active", "suspended", "retired")
WELL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")

_SELECT = (
    "SELECT egs_wells.*, sites.code AS site_code"
    " FROM egs_wells"
    " JOIN sites ON sites.id = egs_wells.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "role",
    "status",
    "pad_ref",
    "wellbore_ref",
    "drilled_on",
    "depth_milli_m",
    entity.milli_field("depth_m", "depth_milli_m"),
    "reservoir_top_milli_m",
    "reservoir_bottom_milli_m",
    "target_temp_milli_c",
    entity.milli_field("target_temp_c", "target_temp_milli_c"),
    "max_pressure_milli_bar",
    entity.milli_field("max_pressure_bar", "max_pressure_milli_bar"),
    "max_rate_milli_l_s",
    entity.milli_field("max_rate_l_s", "max_rate_milli_l_s"),
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
well_row = entity.row_lookup(_SELECT, "egs_wells", "enhanced geothermal well", "egs_well_not_found")


def well_totals(store: Store, well_id: object) -> Row:
    """Child-record figures derived from stage/event/test rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM egs_stages"
            "   WHERE well_id = ? AND status <> 'void') AS stages,"
            " (SELECT COUNT(*) FROM egs_stages"
            "   WHERE well_id = ? AND status = 'completed')"
            "   AS completed_stages,"
            " (SELECT COUNT(*) FROM egs_stages"
            "   WHERE well_id = ? AND status = 'pumping')"
            "   AS pumping_stages,"
            " (SELECT COALESCE(SUM(planned_fluid_milli_m3), 0)"
            "   FROM egs_stages WHERE well_id = ?"
            "   AND status = 'completed') AS fluid_milli_m3_total,"
            " (SELECT COALESCE(SUM(planned_proppant_kg), 0)"
            "   FROM egs_stages WHERE well_id = ?"
            "   AND status = 'completed') AS proppant_kg_total,"
            " (SELECT COUNT(*) FROM egs_seismic_events"
            "   WHERE well_id = ? AND status <> 'void')"
            "   AS seismic_events,"
            " (SELECT COUNT(*) FROM egs_seismic_events"
            "   WHERE well_id = ? AND status = 'recorded')"
            "   AS unverified_events,"
            " (SELECT COUNT(*) FROM egs_seismic_events"
            "   WHERE well_id = ? AND status <> 'void'"
            "   AND magnitude_milli >= 2000) AS red_events,"
            " (SELECT COUNT(*) FROM egs_seismic_events"
            "   WHERE well_id = ? AND status <> 'void'"
            "   AND magnitude_milli >= 1000"
            "   AND magnitude_milli < 2000) AS amber_events,"
            " (SELECT MAX(magnitude_milli) FROM egs_seismic_events"
            "   WHERE well_id = ? AND status <> 'void')"
            "   AS max_magnitude_milli,"
            " (SELECT COUNT(*) FROM egs_flow_tests"
            "   WHERE well_id = ? AND status <> 'void')"
            "   AS flow_tests,"
            " (SELECT COUNT(*) FROM egs_flow_tests"
            "   WHERE well_id = ? AND status = 'verified')"
            "   AS verified_flow_tests,"
            " (SELECT rate_milli_l_s FROM egs_flow_tests"
            "   WHERE well_id = ? AND status = 'verified'"
            "   ORDER BY tested_on DESC, id DESC LIMIT 1)"
            "   AS latest_verified_rate_milli_l_s",
            (well_id,) * 13,
        )
    )


def present_well(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = well_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "stages",
            "completed_stages",
            "pumping_stages",
            "fluid_milli_m3_total",
            "proppant_kg_total",
            "seismic_events",
            "unverified_events",
            "red_events",
            "amber_events",
            "flow_tests",
            "verified_flow_tests",
        )
    )
    presented["max_magnitude_milli"] = totals["max_magnitude_milli"]
    presented["latest_verified_rate_milli_l_s"] = totals["latest_verified_rate_milli_l_s"]
    interval = int(row["reservoir_bottom_milli_m"]) - int(row["reservoir_top_milli_m"])
    presented["reservoir_interval_milli_m"] = interval
    presented["reservoir_share_bp"] = ratio_bp(interval, int(row["depth_milli_m"]))
    return presented


get_well = entity.derived_presenter(well_row, present_well)
list_wells = entity.presenting_lister(
    "list_wells",
    _SELECT,
    _SPEC,
    "egs_wells.drilled_on, egs_wells.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "role",
            "egs_wells.role",
            validate.choice_filter(WELL_ROLES, "role"),
        ),
        (
            "status",
            "egs_wells.status",
            validate.choice_filter(WELL_STATUSES, "status"),
        ),
        ("pad_ref", "egs_wells.pad_ref", validate.optional_code),
    ),
    get_well,
)


def require_open_well(store: Store, code: str) -> Row:
    """Well row for child records; retired wells take none."""
    row = well_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"enhanced geothermal well {code} is {row['status']}",
            code="egs_well_retired",
        )
    return row


def require_active_well(store: Store, code: str) -> Row:
    """Well row for a stimulation stage; only active wells pump."""
    row = require_open_well(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"enhanced geothermal well {code} is {row['status']};"
            " stimulation stages need an active well",
            code="egs_well_not_active",
        )
    return row


def _require_range(label: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"egs_{label}_out_of_range",
        )


def add_well(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    role: str,
    pad_ref: str,
    wellbore_ref: str,
    drilled_on: str,
    depth_milli_m: int,
    reservoir_top_milli_m: int,
    reservoir_bottom_milli_m: int,
    target_temp_milli_c: int,
    max_pressure_milli_bar: int,
    max_rate_milli_l_s: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    role = validate.require_choice(role, WELL_ROLES, "role")
    pad_ref = validate.require_code(pad_ref, "pad_ref")
    wellbore_ref = validate.require_code(wellbore_ref, "wellbore_ref")
    drilled = parse_day(drilled_on, "drilled_on").isoformat()
    _require_range("depth_milli_m", depth_milli_m, 500_000, 8_000_000)
    _require_range("reservoir_top_milli_m", reservoir_top_milli_m, 100_000, 7_900_000)
    _require_range(
        "reservoir_bottom_milli_m",
        reservoir_bottom_milli_m,
        100_000,
        8_000_000,
    )
    _require_range("target_temp_milli_c", target_temp_milli_c, 80_000, 400_000)
    _require_range("max_pressure_milli_bar", max_pressure_milli_bar, 10_000, 700_000)
    _require_range("max_rate_milli_l_s", max_rate_milli_l_s, 0, 500_000)
    if reservoir_top_milli_m >= reservoir_bottom_milli_m:
        raise errors.ValidationError(
            "reservoir_top_milli_m must be above" " reservoir_bottom_milli_m",
            code="egs_reservoir_interval_inverted",
        )
    if reservoir_bottom_milli_m > depth_milli_m:
        raise errors.ValidationError(
            "reservoir_bottom_milli_m cannot exceed depth_milli_m;"
            " the interval must lie inside the drilled borehole",
            code="egs_reservoir_below_depth",
        )
    if role == "monitor" and max_rate_milli_l_s != 0:
        raise errors.ValidationError(
            "a monitor well flows nothing; max_rate_milli_l_s" " must be 0",
            code="egs_monitor_well_rate",
        )
    if role != "monitor" and max_rate_milli_l_s == 0:
        raise errors.ValidationError(
            f"an {role} well needs a positive" " max_rate_milli_l_s envelope",
            code="egs_well_rate_envelope_missing",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM egs_wells WHERE site_id = ?"
            " AND wellbore_ref = ? AND status <> 'retired'",
            (site["id"], wellbore_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live well"
                f" {clash['code']} for wellbore {wellbore_ref}",
                code="egs_well_duplicate_wellbore",
            )
        return entity.create_row(
            store,
            actor,
            table="egs_wells",
            label="enhanced geothermal well",
            values={
                "code": code,
                "site_id": site["id"],
                "role": role,
                "status": "draft",
                "pad_ref": pad_ref,
                "wellbore_ref": wellbore_ref,
                "drilled_on": drilled,
                "depth_milli_m": depth_milli_m,
                "reservoir_top_milli_m": reservoir_top_milli_m,
                "reservoir_bottom_milli_m": reservoir_bottom_milli_m,
                "target_temp_milli_c": target_temp_milli_c,
                "max_pressure_milli_bar": max_pressure_milli_bar,
                "max_rate_milli_l_s": max_rate_milli_l_s,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="egswell.add",
            entity="egs_well",
            detail=f"{site_code} {role} {pad_ref} {wellbore_ref}",
            present_row=lambda s, c: get_well(s, c),
        )


def set_well_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, WELL_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = well_row(store, code)
        entity.check_transition(
            "enhanced geothermal well",
            code,
            str(row["status"]),
            target,
            WELL_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["drilled_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes drilled_on" f" {row['drilled_on']}",
                    code="egs_well_activated_before_drilled",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row,
                    "created_by",
                    actor,
                    "enhanced geothermal well",
                    code,
                    "registered",
                    "approve it",
                )
                extra = {"approved_by": actor, "approved_on": day}
        if target == "retired":
            entity.second_person(
                row,
                "created_by",
                actor,
                "enhanced geothermal well",
                code,
                "registered",
                "retire it",
            )
            if day < str(row["drilled_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes drilled_on" f" {row['drilled_on']}",
                    code="egs_well_retired_before_drilled",
                )
            entity.require_no_blockers(
                store,
                row,
                "enhanced geothermal well",
                (
                    (
                        "SELECT code FROM egs_stages"
                        " WHERE well_id = ? AND status = 'pumping'"
                        " ORDER BY code LIMIT 1",
                        "pumping stimulation stage",
                        "egs_well_stage_pumping",
                    ),
                    (
                        "SELECT code FROM egs_seismic_events"
                        " WHERE well_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified seismic event",
                        "egs_well_events_unverified",
                    ),
                    (
                        "SELECT code FROM egs_flow_tests"
                        " WHERE well_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified flow test",
                        "egs_well_flow_tests_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="egs_wells",
            label="enhanced geothermal well",
            row=row,
            target=target,
            transitions=WELL_TRANSITIONS,
            audit_action="egswell.status",
            entity="egs_well",
            extra=extra,
        )
        return get_well(store, code)


def active_share_bp(wells: list[Payload]) -> int | None:
    """Share of listed wells currently active, in basis points."""
    active = sum(1 for row in wells if row["status"] == "active")
    return ratio_bp(active, len(wells))
