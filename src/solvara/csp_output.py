"""Daily CSP output records: thermal in, electric out, exact caps.

Split from ``csp_dispatch`` at the output seam: electric output is
capped by plant rating over the day and by thermal input, thermal
input by aperture times design DNI over the day, confirmation is
second-person and only confirmed/locked records feed reporting.
"""

from __future__ import annotations

from solvara import csp, entity, errors, validate
from solvara.entity_decisions import second_person_dated_status
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_kwh, ratio_bp, require_non_negative, require_positive

OUTPUT_STATUSES = ("draft", "confirmed", "locked", "void")

OUTPUT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": ("locked",),
    "locked": (),
    "void": (),
}

_OUTPUT_SELECT = (
    "SELECT csp_output_records.*, csp_plants.code AS plant_code,"
    " csp_plants.rated_power_w AS plant_rated_power_w,"
    " sites.code AS site_code FROM csp_output_records"
    " JOIN csp_plants ON csp_plants.id = csp_output_records.plant_id"
    " JOIN sites ON sites.id = csp_plants.site_id"
)
_OUTPUT_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "period_on",
    "solar_thermal_wh",
    entity.kwh_field("solar_thermal_kwh", "solar_thermal_wh"),
    "electric_wh",
    entity.kwh_field("electric_kwh", "electric_wh"),
    "auxiliary_wh",
    entity.kwh_field("auxiliary_kwh", "auxiliary_wh"),
    "operating_minutes",
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
output_row = entity.row_lookup(_OUTPUT_SELECT, "csp_output_records", "csp output record")


def present_output(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _OUTPUT_SPEC)
    electric = int(row["electric_wh"])
    thermal = int(row["solar_thermal_wh"])
    presented["conversion_bp"] = ratio_bp(electric, thermal)
    presented["capacity_factor_bp"] = ratio_bp(electric, int(row["plant_rated_power_w"]) * 24)
    presented["auxiliary_share_bp"] = ratio_bp(int(row["auxiliary_wh"]), electric)
    presented["net_electric_wh"] = electric - int(row["auxiliary_wh"])
    presented["net_electric_kwh"] = format_kwh(electric - int(row["auxiliary_wh"]))
    return presented


get_output = entity.derived_presenter(output_row, present_output)

list_outputs = entity.presenting_lister(
    "list_outputs",
    _OUTPUT_SELECT,
    _OUTPUT_SPEC,
    "csp_output_records.period_on, csp_output_records.code",
    (
        ("plant_code", "csp_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "csp_output_records.status",
            validate.choice_filter(OUTPUT_STATUSES, "status"),
        ),
    ),
    get_output,
)


def add_output(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    period_on: str,
    solar_thermal_wh: int,
    electric_wh: int,
    auxiliary_wh: int,
    operating_minutes: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(period_on, "period_on")
    require_positive(solar_thermal_wh, "solar_thermal")
    require_non_negative(electric_wh, "electric_energy")
    require_non_negative(auxiliary_wh, "auxiliary_energy")
    if not 0 <= operating_minutes <= 1440:
        raise errors.ValidationError(
            "operating minutes must be between 0 and 1440", code="minutes_out_of_range"
        )
    if electric_wh > solar_thermal_wh:
        raise errors.ValidationError(
            "electric output cannot exceed solar thermal input",
            code="electric_above_thermal",
        )
    if operating_minutes == 0 and electric_wh > 0:
        raise errors.ValidationError(
            "electric output with zero operating minutes is not" " physically recordable",
            code="output_without_operation",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = csp.require_live_plant(store, plant_code)
        if plant["status"] not in ("operating", "maintenance"):
            raise errors.ConflictError(
                f"csp plant {plant_code} is {plant['status']}; output"
                " records need an operating or maintenance plant",
                code="plant_not_operating",
            )
        if electric_wh > int(plant["rated_power_w"]) * 24:
            raise errors.ConflictError(
                f"electric output {format_kwh(electric_wh)} kWh exceeds"
                f" plant {plant_code} daily rating"
                f" {format_kwh(int(plant['rated_power_w']) * 24)} kWh",
                code="output_above_rating",
            )
        # Aperture (milli-m2) x DNI (W/m2) x 24 h, compared in
        # milli-watt-hours so the cap is exact, never rounded up.
        cap_milli_wh = int(plant["aperture_area_milli_m2"]) * int(plant["design_dni_w_m2"]) * 24
        if solar_thermal_wh * 1000 > cap_milli_wh:
            raise errors.ConflictError(
                f"solar thermal input {format_kwh(solar_thermal_wh)} kWh"
                f" exceeds plant {plant_code} aperture at design DNI"
                " over one day",
                code="thermal_above_aperture",
            )
        clash = store.fetch_one(
            "SELECT code FROM csp_output_records WHERE plant_id = ?"
            " AND period_on = ? AND status != 'void'"
            " ORDER BY code LIMIT 1",
            (plant["id"], day.isoformat()),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"plant {plant_code} already has output record" f" {clash['code']} on {day}",
                code="output_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="csp_output_records",
            label="csp output record",
            values={
                "code": code,
                "plant_id": plant["id"],
                "period_on": day.isoformat(),
                "solar_thermal_wh": solar_thermal_wh,
                "electric_wh": electric_wh,
                "auxiliary_wh": auxiliary_wh,
                "operating_minutes": operating_minutes,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="cspoutput.add",
            entity="csp_output_record",
            detail=f"{plant_code} output on {day}",
            present_row=lambda s, c: get_output(s, c),
        )


_OUTPUT_DECISION = entity.DatedDecision(
    anchor_column="period_on",
    audit_action="cspoutput.status",
    before_code="confirmed_before_period",
    by_column="confirmed_by",
    date_label="confirmed_on",
    decisive="confirmed",
    entity="csp_output_record",
    label="csp output record",
    message="csp output record {code} was recorded by {actor};" " a second person must confirm it",
    on_column="confirmed_on",
    table="csp_output_records",
    transitions=OUTPUT_TRANSITIONS,
)


def set_output_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person, dated) -> locked, or void."""
    target = validate.require_choice(status, OUTPUT_STATUSES, "status")
    return second_person_dated_status(
        store,
        actor,
        lookup=output_row,
        get_one=get_output,
        code=code,
        target=target,
        on=on,
        decision=_OUTPUT_DECISION,
    )
