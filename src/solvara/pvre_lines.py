"""Dismantling lines at a PV recycling plant.

Each row is one line -- manual dismantling, mechanical
shredding and separation, thermal delamination or chemical
etching -- stated by daily capacity and the heaviest module it
accepts. The live line fleet may not exceed twice design
intake: beyond that the plant is claiming dismantling capacity
its permit envelope cannot feed. Lines move planned ->
installed -> operating, with maintenance, retirement and void;
commissioning into operating is second-person and dated, and a
line with an unverified recovery run against it may not retire
until the run is decided. Verified throughput on the line is
derived from run rows, never typed.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import pvre_plants as plants
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import ratio_bp, require_positive

LINE_KINDS = ("manual_dismantling", "mechanical", "thermal_delamination", "chemical_etching")
LINE_STATUSES = ("planned", "installed", "operating", "maintenance", "retired", "void")
LINE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("installed", "void"),
    "installed": ("operating", "retired", "void"),
    "operating": ("maintenance", "retired"),
    "maintenance": ("operating", "retired"),
    "retired": (),
    "void": (),
}

_SELECT = (
    "SELECT pvre_lines.*, pvre_plants.code AS plant_code,"
    " pvre_plants.status AS plant_status,"
    " pvre_plants.design_intake_g_day AS design_intake_g_day,"
    " sites.code AS site_code FROM pvre_lines"
    " JOIN pvre_plants ON pvre_plants.id = pvre_lines.plant_id"
    " JOIN sites ON sites.id = pvre_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "kind",
    "capacity_g_day",
    entity.tonnes_field("capacity_tonnes_day", "capacity_g_day"),
    "max_module_g",
    entity.kg_field("max_module_kg", "max_module_g"),
    "status",
    "created_by",
    "commissioned_by",
    "commissioned_on",
    *entity.SPEC_TAIL,
)
line_row = entity.row_lookup(_SELECT, "pvre_lines", "dismantling line", "pvre_line_not_found")


def present_line(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM pvre_runs WHERE line_id = ?"
            "   AND status = 'verified') AS verified_runs,"
            " (SELECT COUNT(*) FROM pvre_runs WHERE line_id = ?"
            "   AND status = 'recorded') AS unverified_runs,"
            " (SELECT COALESCE(SUM(input_g), 0) FROM pvre_runs"
            "   WHERE line_id = ? AND status = 'verified')"
            "   AS verified_input_g",
            (row["id"],) * 3,
        )
    )
    presented["capacity_bp_of_design"] = ratio_bp(
        int(row["capacity_g_day"]), int(row["design_intake_g_day"])
    )
    presented["plant_status"] = row["plant_status"]
    presented.update(
        entity.int_totals(counts, "verified_runs", "unverified_runs", "verified_input_g")
    )
    return presented


get_line = entity.derived_presenter(line_row, present_line)
list_lines = entity.presenting_lister(
    "list_lines",
    _SELECT,
    _SPEC,
    "pvre_lines.code",
    (
        ("plant_code", "pvre_plants.code", validate.optional_code),
        ("kind", "pvre_lines.kind", validate.choice_filter(LINE_KINDS, "kind")),
        ("status", "pvre_lines.status", validate.choice_filter(LINE_STATUSES, "status")),
    ),
    get_line,
)


def add_line(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    kind: str,
    capacity_g_day: int,
    max_module_g: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, LINE_KINDS, "kind")
    require_positive(capacity_g_day, "capacity")
    if not 5000 <= max_module_g <= 100_000:
        raise errors.ValidationError(
            "max module mass must be between 5 and 100 kg",
            code="pvre_max_module_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = plants.require_open_plant(store, plant_code)
        totals = plants.line_totals(store, plant["id"])
        if (
            int(totals["line_capacity_g_day"]) + capacity_g_day
            > int(plant["design_intake_g_day"]) * 2
        ):
            raise errors.ConflictError(
                f"line fleet would exceed twice design intake at {plant_code}",
                code="pvre_lines_above_envelope",
            )
        return entity.create_row(
            store,
            actor,
            table="pvre_lines",
            label="dismantling line",
            values={
                "code": code,
                "plant_id": plant["id"],
                "kind": kind,
                "capacity_g_day": capacity_g_day,
                "max_module_g": max_module_g,
                "status": "planned",
                "commissioned_by": None,
                "commissioned_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="pvreline.add",
            entity="pvre_line",
            detail=f"{kind} {capacity_g_day}g/day at {plant_code}",
            present_row=lambda s, c: get_line(s, c),
        )


def set_line_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LINE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = line_row(store, code)
        entity.check_transition(
            "dismantling line", code, str(row["status"]), target, LINE_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "operating" and row["status"] == "installed":
            entity.second_person(
                row, "created_by", actor, "dismantling line", code, "recorded", "commission it"
            )
            if row["plant_status"] == "retired":
                raise errors.ConflictError(
                    f"PV recycling plant {row['plant_code']} is retired",
                    code="pvre_plant_closed",
                )
            extra = {"commissioned_by": actor, "commissioned_on": day}
        if target == "retired":
            blockers = (
                (
                    "SELECT code FROM pvre_runs WHERE line_id = ?"
                    " AND status = 'recorded' ORDER BY code LIMIT 1",
                    "unverified recovery run",
                    "pvre_runs_unverified",
                ),
            )
            entity.require_no_blockers(store, row, "dismantling line", blockers)
        entity.apply_status_change(
            store,
            actor,
            table="pvre_lines",
            label="dismantling line",
            row=row,
            target=target,
            transitions=LINE_TRANSITIONS,
            audit_action="pvreline.status",
            entity="pvre_line",
            extra=extra,
        )
        return get_line(store, code)
