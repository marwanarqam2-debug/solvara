"""Heat-pump units: the machines that lift low-grade heat.

A unit is one industrial heat pump on one plant: the source it
draws from (waste heat, river or seawater, ground, air, sewage),
its refrigerant and compressor, rated heat and rated power -- so
rated COP is derived, never typed -- the source and sink
temperature envelope it was built for, and the minimum COP it
must hold in service. The envelope is physical, not aspirational:
the sink ceiling agrees with the refrigerant (propane and
R1234ze machines do not deliver steam temperatures; ammonia and
transcritical CO2 run hotter), the worst-case lift from coldest
source to hottest sink is capped where a single stage stops
being credible, and the promised minimum COP may not exceed
the rated COP the nameplate arithmetic gives. One live unit
reference per plant per site. Approval and retirement are
second-person, and retirement needs no unverified run or
refrigerant check left open and no loop still in service.
Child figures are derived from loop, run and check rows.

Distinct from district-heating substations (``dh_*``), geoheat
borehole fields, thermal storage and building retrofit: this
is the machine itself, judged on the COP it actually achieves.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp

SOURCE_KINDS = ("waste_heat", "river", "seawater", "ground", "air", "sewage")
REFRIGERANTS = ("r717_ammonia", "r744_co2", "r1234ze", "r290_propane")
COMPRESSOR_KINDS = ("screw", "centrifugal", "reciprocating", "scroll")
UNIT_STATUSES = ("draft", "active", "suspended", "retired")
UNIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Highest sink temperature each refrigerant credibly delivers.
MAX_SINK_TEMP_MILLI_C = {
    "r717_ammonia": 120_000,
    "r744_co2": 150_000,
    "r1234ze": 95_000,
    "r290_propane": 85_000,
}
# Worst-case lift cap: beyond 110 K a single-stage machine is
# not a credible register entry.
MAX_LIFT_MILLI_C = 110_000
# Rated COP above 8 is not credible for an industrial machine
# lifting across a real temperature difference.
MAX_RATED_COP_MILLI = 8_000

_SELECT = (
    "SELECT ihp_units.*, sites.code AS site_code"
    " FROM ihp_units"
    " JOIN sites ON sites.id = ihp_units.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "plant_ref",
    "unit_ref",
    "source_kind",
    "refrigerant",
    "compressor_kind",
    "status",
    "commissioned_on",
    "rated_heat_kw",
    "rated_power_kw",
    "source_temp_min_milli_c",
    entity.milli_field("source_temp_min_c", "source_temp_min_milli_c"),
    "source_temp_max_milli_c",
    entity.milli_field("source_temp_max_c", "source_temp_max_milli_c"),
    "sink_temp_min_milli_c",
    entity.milli_field("sink_temp_min_c", "sink_temp_min_milli_c"),
    "sink_temp_max_milli_c",
    entity.milli_field("sink_temp_max_c", "sink_temp_max_milli_c"),
    "min_cop_milli",
    entity.milli_field("min_cop", "min_cop_milli"),
    "design_life_years",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
unit_row = entity.row_lookup(_SELECT, "ihp_units", "heat-pump unit", "ihp_unit_not_found")


def require_range(label: str, value: int, low: int, high: int) -> None:
    """Shared numeric bound for the heat-pump registers."""
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"ihp_{label}_out_of_range",
        )


def rated_cop_milli(rated_heat_kw: int, rated_power_kw: int) -> int:
    """Rated heat over rated power, milli-COP."""
    return half_up_div(rated_heat_kw * 1_000, rated_power_kw)


def envelope_lift_milli_c(source_temp_min_milli_c: int, sink_temp_max_milli_c: int) -> int:
    """Worst-case lift: hottest sink over coldest source."""
    return sink_temp_max_milli_c - source_temp_min_milli_c


def sink_ceiling_milli_c(refrigerant: str) -> int:
    """Highest sink temperature the refrigerant delivers."""
    return MAX_SINK_TEMP_MILLI_C[validate.require_choice(refrigerant, REFRIGERANTS, "refrigerant")]


def unit_totals(store: Store, unit_id: object) -> Row:
    """Child-record figures derived from loop, run and check rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ihp_loops"
            "   WHERE unit_id = ? AND status = 'active')"
            "   AS active_loops,"
            " (SELECT COUNT(*) FROM ihp_runs"
            "   WHERE unit_id = ? AND status <> 'void') AS runs,"
            " (SELECT COUNT(*) FROM ihp_runs"
            "   WHERE unit_id = ? AND status = 'verified')"
            "   AS verified_runs,"
            " (SELECT COUNT(*) FROM ihp_runs"
            "   WHERE unit_id = ? AND status = 'recorded')"
            "   AS unverified_runs,"
            " (SELECT COALESCE(SUM(heat_kwh_milli), 0)"
            "   FROM ihp_runs"
            "   WHERE unit_id = ? AND status = 'verified')"
            "   AS verified_heat_kwh_milli,"
            " (SELECT COALESCE(SUM(electricity_kwh_milli"
            "   + aux_kwh_milli), 0) FROM ihp_runs"
            "   WHERE unit_id = ? AND status = 'verified')"
            "   AS verified_input_kwh_milli,"
            " (SELECT COUNT(*) FROM ihp_runs"
            "   WHERE unit_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_runs,"
            " (SELECT MAX(run_on) FROM ihp_runs"
            "   WHERE unit_id = ? AND status <> 'void')"
            "   AS last_run_on,"
            " (SELECT COUNT(*) FROM ihp_refrigerant_checks"
            "   WHERE unit_id = ? AND status <> 'void')"
            "   AS refrigerant_checks,"
            " (SELECT COUNT(*) FROM ihp_refrigerant_checks"
            "   WHERE unit_id = ? AND status = 'recorded')"
            "   AS unverified_checks,"
            " (SELECT COUNT(*) FROM ihp_refrigerant_checks"
            "   WHERE unit_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks",
            (unit_id,) * 11,
        )
    )


def present_unit(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = unit_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "active_loops",
            "runs",
            "verified_runs",
            "unverified_runs",
            "verified_heat_kwh_milli",
            "verified_input_kwh_milli",
            "failed_runs",
            "refrigerant_checks",
            "unverified_checks",
            "failed_checks",
        )
    )
    presented["last_run_on"] = totals["last_run_on"]
    presented["rated_cop_milli"] = rated_cop_milli(
        int(row["rated_heat_kw"]), int(row["rated_power_kw"])
    )
    presented["envelope_lift_milli_c"] = envelope_lift_milli_c(
        int(row["source_temp_min_milli_c"]), int(row["sink_temp_max_milli_c"])
    )
    heat = int(totals["verified_heat_kwh_milli"])
    drawn = int(totals["verified_input_kwh_milli"])
    presented["seasonal_cop_milli"] = half_up_div(heat * 1_000, drawn) if drawn else None
    presented["unverified_count"] = int(totals["unverified_runs"]) + int(
        totals["unverified_checks"]
    )
    return presented


get_unit = entity.derived_presenter(unit_row, present_unit)
list_units = entity.presenting_lister(
    "list_units",
    _SELECT,
    _SPEC,
    "ihp_units.plant_ref, ihp_units.unit_ref, ihp_units.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "source_kind",
            "ihp_units.source_kind",
            validate.choice_filter(SOURCE_KINDS, "source_kind"),
        ),
        (
            "refrigerant",
            "ihp_units.refrigerant",
            validate.choice_filter(REFRIGERANTS, "refrigerant"),
        ),
        (
            "status",
            "ihp_units.status",
            validate.choice_filter(UNIT_STATUSES, "status"),
        ),
        ("plant_ref", "ihp_units.plant_ref", validate.optional_code),
    ),
    get_unit,
)


def require_open_unit(store: Store, code: str) -> Row:
    """Unit row for child records; retired units take none."""
    row = unit_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"heat-pump unit {code} is {row['status']}",
            code="ihp_unit_retired",
        )
    return row


def require_active_unit(store: Store, code: str) -> Row:
    """Unit row for a run; only active units deliver heat."""
    row = require_open_unit(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"heat-pump unit {code} is {row['status']};" " a performance run needs an active unit",
            code="ihp_unit_not_active",
        )
    return row


def add_unit(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    plant_ref: str,
    unit_ref: str,
    source_kind: str,
    refrigerant: str,
    compressor_kind: str,
    commissioned_on: str,
    rated_heat_kw: int,
    rated_power_kw: int,
    source_temp_min_milli_c: int,
    source_temp_max_milli_c: int,
    sink_temp_min_milli_c: int,
    sink_temp_max_milli_c: int,
    min_cop_milli: int,
    design_life_years: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    source_kind = validate.require_choice(source_kind, SOURCE_KINDS, "source_kind")
    refrigerant = validate.require_choice(refrigerant, REFRIGERANTS, "refrigerant")
    compressor_kind = validate.require_choice(compressor_kind, COMPRESSOR_KINDS, "compressor_kind")
    plant_ref = validate.require_code(plant_ref, "plant_ref")
    unit_ref = validate.require_code(unit_ref, "unit_ref")
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    require_range("rated_heat_kw", rated_heat_kw, 10, 200_000)
    require_range("rated_power_kw", rated_power_kw, 5, 100_000)
    require_range("source_temp_min_milli_c", source_temp_min_milli_c, -20_000, 80_000)
    require_range("source_temp_max_milli_c", source_temp_max_milli_c, -10_000, 100_000)
    require_range("sink_temp_min_milli_c", sink_temp_min_milli_c, 20_000, 180_000)
    require_range("sink_temp_max_milli_c", sink_temp_max_milli_c, 30_000, 200_000)
    require_range("min_cop_milli", min_cop_milli, 1_000, 8_000)
    require_range("design_life_years", design_life_years, 5, 40)
    if source_temp_min_milli_c >= source_temp_max_milli_c:
        raise errors.ValidationError(
            "source_temp_min_milli_c must be below source_temp_max_milli_c",
            code="ihp_source_envelope_inverted",
        )
    if sink_temp_min_milli_c >= sink_temp_max_milli_c:
        raise errors.ValidationError(
            "sink_temp_min_milli_c must be below sink_temp_max_milli_c",
            code="ihp_sink_envelope_inverted",
        )
    ceiling = MAX_SINK_TEMP_MILLI_C[refrigerant]
    if sink_temp_max_milli_c > ceiling:
        raise errors.ValidationError(
            f"sink_temp_max_milli_c {sink_temp_max_milli_c} exceeds"
            f" the {refrigerant} ceiling {ceiling}",
            code="ihp_sink_above_refrigerant",
        )
    lift = envelope_lift_milli_c(source_temp_min_milli_c, sink_temp_max_milli_c)
    if lift > MAX_LIFT_MILLI_C:
        raise errors.ValidationError(
            f"envelope lift {lift} milli-C is above the" f" {MAX_LIFT_MILLI_C} milli-C cap",
            code="ihp_lift_too_high",
        )
    rated = rated_cop_milli(rated_heat_kw, rated_power_kw)
    if rated_heat_kw * 1_000 > MAX_RATED_COP_MILLI * rated_power_kw:
        raise errors.ValidationError(
            f"rated COP {rated} milli is above the" f" {MAX_RATED_COP_MILLI} milli cap",
            code="ihp_rated_cop_too_high",
        )
    if min_cop_milli * rated_power_kw > rated_heat_kw * 1_000:
        raise errors.ValidationError(
            f"min_cop_milli {min_cop_milli} exceeds rated COP {rated} milli",
            code="ihp_min_cop_above_rated",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM ihp_units WHERE site_id = ?"
            " AND plant_ref = ? AND unit_ref = ?"
            " AND status <> 'retired'",
            (site["id"], plant_ref, unit_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live unit"
                f" {clash['code']} for {plant_ref}/{unit_ref}",
                code="ihp_unit_duplicate_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="ihp_units",
            label="heat-pump unit",
            values={
                "code": code,
                "site_id": site["id"],
                "plant_ref": plant_ref,
                "unit_ref": unit_ref,
                "source_kind": source_kind,
                "refrigerant": refrigerant,
                "compressor_kind": compressor_kind,
                "status": "draft",
                "commissioned_on": commissioned,
                "rated_heat_kw": rated_heat_kw,
                "rated_power_kw": rated_power_kw,
                "source_temp_min_milli_c": source_temp_min_milli_c,
                "source_temp_max_milli_c": source_temp_max_milli_c,
                "sink_temp_min_milli_c": sink_temp_min_milli_c,
                "sink_temp_max_milli_c": sink_temp_max_milli_c,
                "min_cop_milli": min_cop_milli,
                "design_life_years": design_life_years,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="ihpunit.add",
            entity="ihp_unit",
            detail=f"{site_code} {source_kind} {plant_ref}/{unit_ref}",
            present_row=lambda s, c: get_unit(s, c),
        )


def set_unit_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, UNIT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = unit_row(store, code)
        entity.check_transition(
            "heat-pump unit",
            code,
            str(row["status"]),
            target,
            UNIT_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="ihp_unit_activated_before_commissioned",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row,
                    "created_by",
                    actor,
                    "heat-pump unit",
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
                "heat-pump unit",
                code,
                "registered",
                "retire it",
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="ihp_unit_retired_before_commissioned",
                )
            entity.require_no_blockers(
                store,
                row,
                "heat-pump unit",
                (
                    (
                        "SELECT code FROM ihp_loops"
                        " WHERE unit_id = ? AND status = 'active'"
                        " ORDER BY code LIMIT 1",
                        "active loop",
                        "ihp_unit_loops_active",
                    ),
                    (
                        "SELECT code FROM ihp_runs"
                        " WHERE unit_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified performance run",
                        "ihp_unit_runs_unverified",
                    ),
                    (
                        "SELECT code FROM ihp_refrigerant_checks"
                        " WHERE unit_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified refrigerant check",
                        "ihp_unit_checks_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ihp_units",
            label="heat-pump unit",
            row=row,
            target=target,
            transitions=UNIT_TRANSITIONS,
            audit_action="ihpunit.status",
            entity="ihp_unit",
            extra=extra,
        )
        return get_unit(store, code)


def active_share_bp(units: list[Payload]) -> int | None:
    """Share of listed units currently active, in bp."""
    active = sum(1 for row in units if row["status"] == "active")
    return ratio_bp(active, len(units))
