"""Kiln lines: the electrified cement kilns themselves.

A line is one kiln on one plant: its kiln kind, how its burning
zone is heated electrically (plasma, induction, resistive or
microwave), rated clinker output and rated electric power -- so
specific electric energy at full output is derived, never
typed -- the burning temperature it can hold, and the two
promises batches are judged against: a minimum electric share
of heat input and a maximum carbon intensity per tonne of
clinker. The temperature ceiling agrees with the heating kind
(microwave and resistive elements do not hold plasma
temperatures), specific energy is capped where the nameplate
stops being credible, and a fully electric promise
(10000 bp) is allowed only where the temperature can actually
be held electrically. One live line reference per plant per
site. Approval and retirement are second-person, and
retirement needs no active fuel lot and no unverified batch or
emissions check left open. Child figures are derived from lot,
batch and check rows.

Distinct from carbon capture, green-steel direct reduction and
building retrofit: this is the kiln itself, judged on the
clinker it actually makes and what that clinker cost in carbon.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.report_rows import share_checker
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day

from solvara.gck_lines_records import (
    KILN_KINDS as KILN_KINDS,
    HEATING_KINDS as HEATING_KINDS,
    LINE_STATUSES as LINE_STATUSES,
    LINE_TRANSITIONS as LINE_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    MAX_BURNING_TEMP_MILLI_C as MAX_BURNING_TEMP_MILLI_C,
    MIN_BURNING_TEMP_MILLI_C as MIN_BURNING_TEMP_MILLI_C,
    MAX_SPECIFIC_KWH_T_MILLI as MAX_SPECIFIC_KWH_T_MILLI,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    line_row as line_row,
    require_range as require_range,
    specific_kwh_t_milli as specific_kwh_t_milli,
    burning_ceiling_milli_c as burning_ceiling_milli_c,
    line_totals as line_totals,
    present_line as present_line,
    get_line as get_line,
)

list_lines = entity.presenting_lister(
    "list_lines",
    _SELECT,
    _SPEC,
    "gck_kiln_lines.plant_ref, gck_kiln_lines.line_ref, gck_kiln_lines.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "kiln_kind",
            "gck_kiln_lines.kiln_kind",
            validate.choice_filter(KILN_KINDS, "kiln_kind"),
        ),
        (
            "heating_kind",
            "gck_kiln_lines.heating_kind",
            validate.choice_filter(HEATING_KINDS, "heating_kind"),
        ),
        (
            "status",
            "gck_kiln_lines.status",
            validate.choice_filter(LINE_STATUSES, "status"),
        ),
        ("plant_ref", "gck_kiln_lines.plant_ref", validate.optional_code),
    ),
    get_line,
)


require_open_line = entity.status_guard(
    line_row, "kiln line", forbidden={"retired": ("gck_line_retired", "is retired")}
)
require_active_line = entity.status_guard(
    line_row,
    "kiln line",
    forbidden={"retired": ("gck_line_retired", "is retired")},
    required=("active", "gck_line_not_active", "; a clinker batch needs an active line"),
)


def add_line(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    plant_ref: str,
    line_ref: str,
    kiln_kind: str,
    heating_kind: str,
    commissioned_on: str,
    rated_clinker_tpd: int,
    rated_power_kw: int,
    max_burning_temp_milli_c: int,
    min_electric_share_bp: int,
    max_carbon_milli_kg_t: int,
    design_life_years: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kiln_kind = validate.require_choice(kiln_kind, KILN_KINDS, "kiln_kind")
    heating_kind = validate.require_choice(heating_kind, HEATING_KINDS, "heating_kind")
    plant_ref = validate.require_code(plant_ref, "plant_ref")
    line_ref = validate.require_code(line_ref, "line_ref")
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    require_range("rated_clinker_tpd", rated_clinker_tpd, 50, 20_000)
    require_range("rated_power_kw", rated_power_kw, 500, 500_000)
    require_range("max_burning_temp_milli_c", max_burning_temp_milli_c, 1_300_000, 1_650_000)
    require_range("min_electric_share_bp", min_electric_share_bp, 1_000, 10_000)
    require_range("max_carbon_milli_kg_t", max_carbon_milli_kg_t, 50_000, 900_000)
    require_range("design_life_years", design_life_years, 5, 60)
    if max_burning_temp_milli_c < MIN_BURNING_TEMP_MILLI_C:
        raise errors.ValidationError(
            f"max_burning_temp_milli_c {max_burning_temp_milli_c} is below"
            f" the {MIN_BURNING_TEMP_MILLI_C} milli-C clinkering floor",
            code="gck_burning_temp_too_low",
        )
    ceiling = MAX_BURNING_TEMP_MILLI_C[heating_kind]
    if max_burning_temp_milli_c > ceiling:
        raise errors.ValidationError(
            f"max_burning_temp_milli_c {max_burning_temp_milli_c} exceeds"
            f" the {heating_kind} ceiling {ceiling}",
            code="gck_burning_temp_above_heating",
        )
    specific = specific_kwh_t_milli(rated_power_kw, rated_clinker_tpd)
    if rated_power_kw * 24_000 > MAX_SPECIFIC_KWH_T_MILLI * rated_clinker_tpd:
        raise errors.ValidationError(
            f"specific electric energy {specific} milli-kWh/t is above"
            f" the {MAX_SPECIFIC_KWH_T_MILLI} cap",
            code="gck_specific_energy_too_high",
        )
    if min_electric_share_bp == 10_000 and heating_kind == "microwave":
        raise errors.ValidationError(
            "a fully electric promise needs a heating kind that holds"
            " clinkering temperature without a support flame",
            code="gck_fully_electric_unsupported",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM gck_kiln_lines WHERE site_id = ?"
            " AND plant_ref = ? AND line_ref = ?"
            " AND status <> 'retired'",
            (site["id"], plant_ref, line_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live kiln line"
                f" {clash['code']} for {plant_ref}/{line_ref}",
                code="gck_line_duplicate_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="gck_kiln_lines",
            label="kiln line",
            values={
                "code": code,
                "site_id": site["id"],
                "plant_ref": plant_ref,
                "line_ref": line_ref,
                "kiln_kind": kiln_kind,
                "heating_kind": heating_kind,
                "status": "draft",
                "commissioned_on": commissioned,
                "rated_clinker_tpd": rated_clinker_tpd,
                "rated_power_kw": rated_power_kw,
                "max_burning_temp_milli_c": max_burning_temp_milli_c,
                "min_electric_share_bp": min_electric_share_bp,
                "max_carbon_milli_kg_t": max_carbon_milli_kg_t,
                "design_life_years": design_life_years,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="gckline.add",
            entity="gck_kiln_line",
            detail=f"{site_code} {heating_kind} {plant_ref}/{line_ref}",
            present_row=lambda s, c: get_line(s, c),
        )


def set_line_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LINE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = line_row(store, code)
        entity.check_transition("kiln line", code, str(row["status"]), target, LINE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "active" and row["status"] == "draft":
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes commissioned_on {row['commissioned_on']}",
                    code="gck_line_activated_before_commissioned",
                )
            entity.second_person(
                row, "created_by", actor, "kiln line", code, "registered", "approve it"
            )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "retired":
            entity.second_person(
                row, "created_by", actor, "kiln line", code, "registered", "retire it"
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes commissioned_on {row['commissioned_on']}",
                    code="gck_line_retired_before_commissioned",
                )
            entity.require_no_blockers(
                store,
                row,
                "kiln line",
                (
                    (
                        "SELECT code FROM gck_fuel_lots"
                        " WHERE line_id = ? AND status = 'active'"
                        " ORDER BY code LIMIT 1",
                        "active fuel lot",
                        "gck_line_fuel_active",
                    ),
                    (
                        "SELECT code FROM gck_clinker_batches"
                        " WHERE line_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified clinker batch",
                        "gck_line_batches_unverified",
                    ),
                    (
                        "SELECT code FROM gck_emissions_checks"
                        " WHERE line_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified emissions check",
                        "gck_line_checks_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="gck_kiln_lines",
            label="kiln line",
            row=row,
            target=target,
            transitions=LINE_TRANSITIONS,
            audit_action="gckline.status",
            entity="gck_kiln_line",
            extra=extra,
        )
        return get_line(store, code)


active_share_bp = share_checker("status", "active")
