"""Energy and carbon intensity accounting by plant and month.

One record per plant per month carries production tonnes, the
renewable and grid energy behind it, hydrogen feedstock, and CO2
captured and emitted. Presentation derives the exact figures
offtake is judged on: specific energy in kWh per tonne against
the plant design, renewable share, hydrogen kilograms per tonne,
and carbon intensity in tenths of a gram CO2e per MJ from the
product's heating value against the plant limit. Nothing is
clamped: production beyond nameplate over the month, hydrogen
heavier than the product it made, or a second live record for
the same month are refused whole. Verification is second-person
after the month closes, and only verified records snapshot onto
shipments or count toward plant production.
"""

from __future__ import annotations

from solvara import ef_plants, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_month
from solvara.units import half_up_div, ratio_bp, require_non_negative, require_positive

INTENSITY_STATUSES = entity.RECORDED_VERIFIED_STATUSES
INTENSITY_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE

_INTENSITY_SELECT = (
    "SELECT ef_intensity_records.*, ef_plants.code AS plant_code,"
    " ef_plants.product AS product,"
    " ef_plants.carbon_limit_tenths_g_per_mj AS carbon_limit,"
    " ef_plants.design_specific_energy_kwh_per_tonne AS design_energy"
    " FROM ef_intensity_records"
    " JOIN ef_plants ON ef_plants.id = ef_intensity_records.plant_id"
)
_INTENSITY_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    "product",
    "period",
    "production_tonnes",
    "renewable_energy_mwh",
    "grid_energy_mwh",
    "hydrogen_tonnes",
    "co2_captured_tonnes",
    "co2_emitted_tonnes",
    "status",
    "verified_by",
    "verified_on",
    "created_by",
    *entity.SPEC_TAIL,
)
intensity_row = entity.row_lookup(_INTENSITY_SELECT, "ef_intensity_records", "intensity record")


def carbon_tenths_g_per_mj(product: str, production_tonnes: int, emitted_tonnes: int) -> int:
    """Carbon intensity in tenths of a gram CO2e per MJ, half-up.

    Emitted tonnes are 1e6 grams each; production tonnes at the
    product heating value (tenths of MJ per kg) are
    ``production * 100 * tenths`` MJ, so the single division is
    the only rounding.
    """
    tenths = ef_plants.ENERGY_CONTENT_TENTHS_MJ_PER_KG[product]
    return half_up_div(emitted_tonnes * 100_000, production_tonnes * tenths)


def present_intensity(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _INTENSITY_SPEC)
    production = int(row["production_tonnes"])
    renewable = int(row["renewable_energy_mwh"])
    total_energy = renewable + int(row["grid_energy_mwh"])
    presented["total_energy_mwh"] = total_energy
    presented["renewable_share_bp"] = ratio_bp(renewable, total_energy)
    presented["specific_energy_kwh_per_tonne"] = half_up_div(total_energy * 1000, production)
    presented["above_design_energy"] = bool(
        presented["specific_energy_kwh_per_tonne"] > int(row["design_energy"])
    )
    presented["hydrogen_kg_per_tonne"] = half_up_div(int(row["hydrogen_tonnes"]) * 1000, production)
    carbon = carbon_tenths_g_per_mj(str(row["product"]), production, int(row["co2_emitted_tonnes"]))
    presented["carbon_tenths_g_per_mj"] = carbon
    presented["carbon_g_per_mj"] = f"{carbon // 10}.{carbon % 10}"
    presented["carbon_limit_tenths_g_per_mj"] = int(row["carbon_limit"])
    presented["above_carbon_limit"] = carbon > int(row["carbon_limit"])
    captured = int(row["co2_captured_tonnes"])
    emitted = int(row["co2_emitted_tonnes"])
    presented["capture_share_bp"] = ratio_bp(captured, captured + emitted)
    return presented


get_intensity = entity.derived_presenter(intensity_row, present_intensity)


def _period_filter(text: str | None) -> str | None:
    if text is None:
        return None
    parse_month(text, "period")
    return text.strip()


list_intensity = entity.presenting_lister(
    "list_intensity",
    _INTENSITY_SELECT,
    _INTENSITY_SPEC,
    "ef_intensity_records.period, ef_intensity_records.code",
    (
        ("plant_code", "ef_plants.code", validate.optional_code),
        ("period", "ef_intensity_records.period", _period_filter),
        (
            "status",
            "ef_intensity_records.status",
            validate.choice_filter(INTENSITY_STATUSES, "status"),
        ),
    ),
    get_intensity,
)


def add_intensity(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    period: str,
    production_tonnes: int,
    renewable_energy_mwh: int,
    grid_energy_mwh: int,
    hydrogen_tonnes: int,
    co2_captured_tonnes: int,
    co2_emitted_tonnes: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    start, end = parse_month(period, "period")
    require_positive(production_tonnes, "production_tonnes")
    for value, field in (
        (renewable_energy_mwh, "renewable_energy_mwh"),
        (grid_energy_mwh, "grid_energy_mwh"),
        (hydrogen_tonnes, "hydrogen_tonnes"),
        (co2_captured_tonnes, "co2_captured_tonnes"),
        (co2_emitted_tonnes, "co2_emitted_tonnes"),
    ):
        require_non_negative(value, field)
    if renewable_energy_mwh + grid_energy_mwh == 0:
        raise errors.ValidationError(
            "an intensity record needs renewable or grid energy",
            code="energy_missing",
        )
    if hydrogen_tonnes > production_tonnes:
        raise errors.ValidationError(
            f"hydrogen {hydrogen_tonnes} t outweighs production" f" {production_tonnes} t",
            code="hydrogen_over_production",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = ef_plants.plant_row(store, plant_code)
        if plant["status"] == "retired":
            raise errors.ConflictError(
                f"e-fuel plant {plant_code} is retired", code="plant_retired"
            )
        days = (end - start).days
        nameplate = int(plant["capacity_tonnes_per_day"]) * days
        if production_tonnes > nameplate:
            raise errors.ValidationError(
                f"production {production_tonnes} t exceeds {plant_code}"
                f" nameplate {nameplate} t over {period}",
                code="production_over_nameplate",
            )
        live = store.fetch_one(
            "SELECT code FROM ef_intensity_records WHERE plant_id = ?"
            " AND period = ? AND status != 'void' ORDER BY code LIMIT 1",
            (plant["id"], period.strip()),
        )
        if live is not None:
            raise errors.ConflictError(
                f"plant {plant_code} already has live {period.strip()}"
                f" intensity record {live['code']}",
                code="intensity_period_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="ef_intensity_records",
            label="intensity record",
            values={
                "code": code,
                "plant_id": plant["id"],
                "period": period.strip(),
                "production_tonnes": production_tonnes,
                "renewable_energy_mwh": renewable_energy_mwh,
                "grid_energy_mwh": grid_energy_mwh,
                "hydrogen_tonnes": hydrogen_tonnes,
                "co2_captured_tonnes": co2_captured_tonnes,
                "co2_emitted_tonnes": co2_emitted_tonnes,
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="efintensity.add",
            entity="ef_intensity_record",
            detail=f"{period.strip()} intensity for {plant_code}:" f" {production_tonnes} t",
            present_row=lambda s, c: get_intensity(s, c),
        )


def set_intensity_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """recorded -> verified (second person, after month close) / void."""
    target = validate.require_choice(status, INTENSITY_STATUSES, "status")
    day = day_or_today(on)
    with store.transaction():
        row = intensity_row(store, code)
        entity.check_transition(
            "intensity record", code, str(row["status"]), target, INTENSITY_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "intensity record",
                code,
                "recorded",
                "verify it",
            )
            _start, end = parse_month(str(row["period"]), "period")
            if day < end.isoformat():
                raise errors.ValidationError(
                    f"verified_on {day} precedes period close {end}",
                    code="verified_before_period_end",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ef_intensity_records",
            label="intensity record",
            row=row,
            target=target,
            transitions=INTENSITY_TRANSITIONS,
            audit_action="efintensity.status",
            entity="ef_intensity_record",
            extra=extra,
        )
        return get_intensity(store, code)


def latest_verified_carbon(store: Store, plant_id: int, on: str) -> int | None:
    """Carbon intensity of the latest verified record up to ``on``.

    The record for the loading month or the most recent earlier
    month; None when the plant has no verified accounting yet, so
    a shipment can never snapshot an invented intensity.
    """
    row = store.fetch_one(
        "SELECT ef_intensity_records.*, ef_plants.product AS product"
        " FROM ef_intensity_records"
        " JOIN ef_plants ON ef_plants.id = ef_intensity_records.plant_id"
        " WHERE ef_intensity_records.plant_id = ?"
        " AND ef_intensity_records.status = 'verified'"
        " AND ef_intensity_records.period <= ?"
        " ORDER BY ef_intensity_records.period DESC,"
        " ef_intensity_records.code LIMIT 1",
        (plant_id, on[:7]),
    )
    if row is None:
        return None
    return carbon_tenths_g_per_mj(
        str(row["product"]),
        int(row["production_tonnes"]),
        int(row["co2_emitted_tonnes"]),
    )
