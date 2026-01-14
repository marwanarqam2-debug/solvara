"""Recovery runs: the dismantling mass balance.

One row closes one day of dismantling one accepted intake
batch on one operating line: input mass, the recovered glass,
silicon, silver and copper yields, the hazardous fraction
routed to licensed disposal, and inert residue. The balance
must close -- yields plus hazardous plus residue may not
exceed input, and the unexplained remainder may not exceed
two percent of input, so material cannot quietly leave off
the books. Each yield is banded against what a module
actually contains (glass at most eighty-five percent, silicon
fifteen, silver one, copper ten, residue forty), and the
hazardous share may not pass the plant cap. Input may not
exceed the line daily capacity or what remains of the batch.
Recovery against the plant target is derived, never typed,
and shortfalls surface in the plant report rather than being
refused here: a poor run is evidence, not an error. One live
run per batch, line and date; verification is second-person,
dated no earlier than the run.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import pvre_batches as batches
from solvara import pvre_lines as lines
from solvara.entity_decisions import dated_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

RUN_STATUSES = ("recorded", "verified", "void")
RUN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
MAX_UNEXPLAINED_BP = 200
# Widest share of input each output fraction may claim, in bp.
YIELD_CAPS_BP = {
    "glass_g": 8500,
    "silicon_g": 1500,
    "silver_g": 100,
    "copper_g": 1000,
    "residue_g": 4000,
}
MATERIALS = ("glass", "silicon", "silver", "copper")

_SELECT = (
    "SELECT pvre_runs.*, pvre_batches.code AS batch_code,"
    " pvre_batches.plant_id AS plant_id,"
    " pvre_batches.module_kind AS module_kind,"
    " pvre_lines.code AS line_code,"
    " pvre_plants.code AS plant_code,"
    " pvre_plants.recovery_target_bp AS recovery_target_bp,"
    " pvre_plants.hazardous_cap_bp AS hazardous_cap_bp,"
    " sites.code AS site_code FROM pvre_runs"
    " JOIN pvre_batches ON pvre_batches.id = pvre_runs.batch_id"
    " JOIN pvre_lines ON pvre_lines.id = pvre_runs.line_id"
    " JOIN pvre_plants ON pvre_plants.id = pvre_batches.plant_id"
    " JOIN sites ON sites.id = pvre_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("batch", "batch_code"),
    ("line", "line_code"),
    ("plant", "plant_code"),
    ("site", "site_code"),
    "module_kind",
    "run_on",
    "input_g",
    entity.tonnes_field("input_tonnes", "input_g"),
    "glass_g",
    entity.tonnes_field("glass_tonnes", "glass_g"),
    "silicon_g",
    entity.tonnes_field("silicon_tonnes", "silicon_g"),
    "silver_g",
    entity.kg_field("silver_kg", "silver_g"),
    "copper_g",
    entity.tonnes_field("copper_tonnes", "copper_g"),
    "hazardous_g",
    entity.tonnes_field("hazardous_tonnes", "hazardous_g"),
    "residue_g",
    entity.tonnes_field("residue_tonnes", "residue_g"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
run_row = entity.row_lookup(_SELECT, "pvre_runs", "recovery run", "pvre_run_not_found")


def recovered_g(row: Row) -> int:
    """Glass plus silicon plus silver plus copper yields."""
    return int(row["glass_g"]) + int(row["silicon_g"]) + int(row["silver_g"]) + int(row["copper_g"])


def present_run(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    input_g = int(row["input_g"])
    recovered = recovered_g(row)
    outputs = recovered + int(row["hazardous_g"]) + int(row["residue_g"])
    presented["recovered_g"] = recovered
    presented["recovery_bp"] = ratio_bp(recovered, input_g)
    presented["recovery_target_bp"] = int(row["recovery_target_bp"])
    presented["target_met"] = (ratio_bp(recovered, input_g) or 0) >= int(row["recovery_target_bp"])
    presented["hazardous_bp"] = ratio_bp(int(row["hazardous_g"]), input_g)
    presented["hazardous_cap_bp"] = int(row["hazardous_cap_bp"])
    presented["unexplained_g"] = input_g - outputs
    presented["unexplained_bp"] = ratio_bp(input_g - outputs, input_g)
    for material in MATERIALS:
        presented[f"{material}_yield_bp"] = ratio_bp(int(row[f"{material}_g"]), input_g)
    return presented


get_run = entity.derived_presenter(run_row, present_run)
list_runs = entity.presenting_lister(
    "list_runs",
    _SELECT,
    _SPEC,
    "pvre_runs.run_on, pvre_runs.code",
    (
        ("batch_code", "pvre_batches.code", validate.optional_code),
        ("line_code", "pvre_lines.code", validate.optional_code),
        ("status", "pvre_runs.status", validate.choice_filter(RUN_STATUSES, "status")),
    ),
    get_run,
)


def add_run(
    store: Store,
    actor: str,
    *,
    code: str,
    batch_code: str,
    line_code: str,
    run_on: str,
    input_g: int,
    glass_g: int,
    silicon_g: int,
    silver_g: int,
    copper_g: int,
    hazardous_g: int,
    residue_g: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    require_positive(input_g, "input")
    outputs = {
        "glass_g": glass_g,
        "silicon_g": silicon_g,
        "silver_g": silver_g,
        "copper_g": copper_g,
        "hazardous_g": hazardous_g,
        "residue_g": residue_g,
    }
    for field, value in outputs.items():
        require_non_negative(value, field.removesuffix("_g"))
    total_out = sum(outputs.values())
    if total_out > input_g:
        raise errors.ValidationError(
            "yields plus hazardous plus residue exceed input; the balance cannot close",
            code="pvre_run_balance_negative_loss",
        )
    if (input_g - total_out) * 10_000 > input_g * MAX_UNEXPLAINED_BP:
        raise errors.ValidationError(
            "unexplained mass exceeds two percent of input",
            code="pvre_run_unexplained_too_high",
        )
    for field, cap_bp in YIELD_CAPS_BP.items():
        share_bp = ratio_bp(outputs[field], input_g)
        if share_bp is not None and share_bp > cap_bp:
            raise errors.ValidationError(
                f"{field.removesuffix('_g')} is {share_bp}bp of input;"
                f" {cap_bp}bp is the most a module fraction may claim",
                code="pvre_run_yield_above_band",
            )
    run_day = parse_day(run_on, "run_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        batch = batches.batch_row(store, batch_code)
        if batch["status"] != "accepted":
            raise errors.ConflictError(
                f"intake batch {batch_code} is {batch['status']};" " runs need an accepted batch",
                code="pvre_batch_not_accepted",
            )
        line = lines.line_row(store, line_code)
        if int(line["plant_id"]) != int(batch["plant_id"]):
            raise errors.ConflictError(
                f"line {line_code} does not belong to plant {batch['plant_code']}",
                code="pvre_run_line_other_plant",
            )
        if line["status"] != "operating":
            raise errors.ConflictError(
                f"dismantling line {line_code} is {line['status']};" " runs need an operating line",
                code="pvre_line_not_operating",
            )
        if run_day < str(batch["received_on"]):
            raise errors.ValidationError(
                f"run_on {run_day} precedes batch received_on {batch['received_on']}",
                code="pvre_run_before_batch",
            )
        hazardous_bp = ratio_bp(hazardous_g, input_g)
        plant_cap = store.fetch_one(
            "SELECT hazardous_cap_bp FROM pvre_plants WHERE id = ?", (batch["plant_id"],)
        )
        cap_bp = int(entity.require_written(plant_cap)["hazardous_cap_bp"])
        if hazardous_bp is not None and hazardous_bp > cap_bp:
            raise errors.ConflictError(
                f"hazardous fraction is {hazardous_bp}bp of input;" f" the plant cap is {cap_bp}bp",
                code="pvre_run_hazardous_above_cap",
            )
        if input_g > int(line["capacity_g_day"]):
            raise errors.ConflictError(
                f"run input exceeds the daily capacity of line {line_code}",
                code="pvre_run_above_line_capacity",
            )
        totals = batches.run_totals(store, batch["id"])
        if int(totals["run_input_g"]) + input_g > int(batch["intake_g"]):
            raise errors.ConflictError(
                f"run input exceeds what remains of batch {batch_code}",
                code="pvre_run_above_batch_remaining",
            )
        clash = store.fetch_one(
            "SELECT code FROM pvre_runs WHERE batch_id = ? AND line_id = ?"
            " AND run_on = ? AND status <> 'void' ORDER BY code LIMIT 1",
            (batch["id"], line["id"], run_day),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"run {clash['code']} already covers {batch_code}" f" on {line_code} on {run_day}",
                code="pvre_run_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="pvre_runs",
            label="recovery run",
            values={
                "code": code,
                "batch_id": batch["id"],
                "line_id": line["id"],
                "run_on": run_day,
                "input_g": input_g,
                **outputs,
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="pvrerun.add",
            entity="pvre_run",
            detail=f"{batch_code} on {line_code} {run_day} input {input_g}g",
            present_row=lambda s, c: get_run(s, c),
        )


_RUN_DECISION = entity.DatedDecision(
    anchor_column="run_on",
    audit_action="pvrerun.status",
    before_code="pvre_run_verified_before_run",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="pvre_run",
    label="recovery run",
    message="recovery run {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="pvre_runs",
    transitions=RUN_TRANSITIONS,
)
set_run_status = dated_status_setter(
    RUN_STATUSES, lookup=run_row, get_one=get_run, decision=_RUN_DECISION
)
