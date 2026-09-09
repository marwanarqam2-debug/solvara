"""Recovery plants: where a data hall's waste heat is captured.

A plant is one waste-heat recovery installation at one data
hall: it captures heat from CRAC air, a liquid cooling loop or
an immersion bath and delivers it to one sink -- a greenhouse,
an aquaculture loop, process-water preheat or absorption
cooling. It fixes rated recovery power, maximum loop flow, the
supply-temperature floor and return-temperature ceiling it
promises the sink, and the minimum share of the IT load it
promises to recover. The envelope is physical, not
aspirational: air-side capture is low-grade and small, liquid
and immersion loops run hotter and larger, so the rated power,
flow and credible supply-temperature promise are capped per
source, and a hotter source must promise a larger recovered
share because more of its heat is actually capturable. One
live plant reference per hall per site. Approval and
retirement are second-person, and retirement needs no
unverified run or water check left open and no approved
exchanger still in service. Child figures are derived from
exchanger, run and check rows.

Distinct from district heating (``dh_*``: the network beyond
the hall wall), industrial heat pumps (``ihp_*``: lifting heat
with a refrigerant cycle) and building retrofit
(``retrofit_*``: the fabric at the receiving end): this is the
capture point inside the hall, judged on the temperature and
share of IT heat it actually delivers.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.report_rows import share_checker
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day

from solvara.dcw_plants_records import (
    SOURCE_KINDS as SOURCE_KINDS,
    SINK_KINDS as SINK_KINDS,
    PLANT_STATUSES as PLANT_STATUSES,
    PLANT_TRANSITIONS as PLANT_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    MAX_RATED_KW_MILLI as MAX_RATED_KW_MILLI,
    MAX_FLOW_L_S_MILLI as MAX_FLOW_L_S_MILLI,
    MAX_SUPPLY_PROMISE_MILLI_C as MAX_SUPPLY_PROMISE_MILLI_C,
    MIN_EFFICIENCY_PROMISE_BP as MIN_EFFICIENCY_PROMISE_BP,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    plant_row as plant_row,
    require_range as require_range,
    rated_cap_kw_milli as rated_cap_kw_milli,
    flow_cap_l_s_milli as flow_cap_l_s_milli,
    supply_promise_cap_milli_c as supply_promise_cap_milli_c,
    efficiency_promise_floor_bp as efficiency_promise_floor_bp,
    plant_totals as plant_totals,
    present_plant as present_plant,
    get_plant as get_plant,
)

list_plants = entity.presenting_lister(
    "list_plants",
    _SELECT,
    _SPEC,
    "dcw_plants.hall_ref, dcw_plants.plant_ref, dcw_plants.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "source_kind",
            "dcw_plants.source_kind",
            validate.choice_filter(SOURCE_KINDS, "source_kind"),
        ),
        (
            "sink_kind",
            "dcw_plants.sink_kind",
            validate.choice_filter(SINK_KINDS, "sink_kind"),
        ),
        (
            "status",
            "dcw_plants.status",
            validate.choice_filter(PLANT_STATUSES, "status"),
        ),
        ("hall_ref", "dcw_plants.hall_ref", validate.optional_code),
    ),
    get_plant,
)


def require_open_plant(store: Store, code: str) -> Row:
    """Plant row for child records; retired plants take none."""
    row = plant_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"recovery plant {code} is {row['status']}",
            code="dcw_plant_retired",
        )
    return row


def require_active_plant(store: Store, code: str) -> Row:
    """Plant row for a delivery run; only active plants deliver."""
    row = require_open_plant(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"recovery plant {code} is {row['status']};" " a delivery run needs an active plant",
            code="dcw_plant_not_active",
        )
    return row


def add_plant(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    hall_ref: str,
    plant_ref: str,
    source_kind: str,
    sink_kind: str,
    commissioned_on: str,
    rated_recovery_kw_milli: int,
    max_flow_l_s_milli: int,
    min_supply_temp_milli_c: int,
    max_return_temp_milli_c: int,
    min_efficiency_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    source_kind = validate.require_choice(source_kind, SOURCE_KINDS, "source_kind")
    sink_kind = validate.require_choice(sink_kind, SINK_KINDS, "sink_kind")
    hall_ref = validate.require_code(hall_ref, "hall_ref")
    plant_ref = validate.require_code(plant_ref, "plant_ref")
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    require_range("rated_recovery_kw_milli", rated_recovery_kw_milli, 1_000, 200_000_000)
    require_range("max_flow_l_s_milli", max_flow_l_s_milli, 100, 2_000_000)
    require_range("min_supply_temp_milli_c", min_supply_temp_milli_c, 20_000, 70_000)
    require_range("max_return_temp_milli_c", max_return_temp_milli_c, 10_000, 60_000)
    require_range("min_efficiency_bp", min_efficiency_bp, 1_000, 9_500)
    cap = MAX_RATED_KW_MILLI[source_kind]
    if rated_recovery_kw_milli > cap:
        raise errors.ValidationError(
            f"rated_recovery_kw_milli {rated_recovery_kw_milli}"
            f" exceeds the {source_kind} cap {cap}",
            code="dcw_rated_above_source",
        )
    flow_cap = MAX_FLOW_L_S_MILLI[source_kind]
    if max_flow_l_s_milli > flow_cap:
        raise errors.ValidationError(
            f"max_flow_l_s_milli {max_flow_l_s_milli}" f" exceeds the {source_kind} cap {flow_cap}",
            code="dcw_flow_above_source",
        )
    supply_cap = MAX_SUPPLY_PROMISE_MILLI_C[source_kind]
    if min_supply_temp_milli_c > supply_cap:
        raise errors.ValidationError(
            f"min_supply_temp_milli_c {min_supply_temp_milli_c}"
            f" exceeds the credible {source_kind} promise {supply_cap}",
            code="dcw_supply_promise_too_hot",
        )
    if max_return_temp_milli_c >= min_supply_temp_milli_c:
        raise errors.ValidationError(
            "max_return_temp_milli_c must sit below"
            " min_supply_temp_milli_c or no run can deliver heat",
            code="dcw_return_not_below_supply",
        )
    floor = MIN_EFFICIENCY_PROMISE_BP[source_kind]
    if min_efficiency_bp < floor:
        raise errors.ValidationError(
            f"min_efficiency_bp {min_efficiency_bp} is below" f" the {source_kind} floor {floor}",
            code="dcw_efficiency_promise_too_low",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM dcw_plants WHERE site_id = ?"
            " AND hall_ref = ? AND plant_ref = ?"
            " AND status <> 'retired'",
            (site["id"], hall_ref, plant_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live plant"
                f" {clash['code']} for {hall_ref}/{plant_ref}",
                code="dcw_plant_duplicate_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="dcw_plants",
            label="recovery plant",
            values={
                "code": code,
                "site_id": site["id"],
                "hall_ref": hall_ref,
                "plant_ref": plant_ref,
                "source_kind": source_kind,
                "sink_kind": sink_kind,
                "status": "draft",
                "commissioned_on": commissioned,
                "rated_recovery_kw_milli": rated_recovery_kw_milli,
                "max_flow_l_s_milli": max_flow_l_s_milli,
                "min_supply_temp_milli_c": min_supply_temp_milli_c,
                "max_return_temp_milli_c": max_return_temp_milli_c,
                "min_efficiency_bp": min_efficiency_bp,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="dcwplant.add",
            entity="dcw_plant",
            detail=f"{site_code} {source_kind} {hall_ref}/{plant_ref}",
            present_row=lambda s, c: get_plant(s, c),
        )


def set_plant_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, PLANT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = plant_row(store, code)
        entity.check_transition(
            "recovery plant",
            code,
            str(row["status"]),
            target,
            PLANT_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="dcw_plant_activated_before_commissioned",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row,
                    "created_by",
                    actor,
                    "recovery plant",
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
                "recovery plant",
                code,
                "registered",
                "retire it",
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="dcw_plant_retired_before_commissioned",
                )
            entity.require_no_blockers(
                store,
                row,
                "recovery plant",
                (
                    (
                        "SELECT code FROM dcw_exchangers"
                        " WHERE plant_id = ? AND status = 'approved'"
                        " ORDER BY code LIMIT 1",
                        "approved heat exchanger",
                        "dcw_plant_exchangers_approved",
                    ),
                    (
                        "SELECT code FROM dcw_runs"
                        " WHERE plant_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified delivery run",
                        "dcw_plant_runs_unverified",
                    ),
                    (
                        "SELECT code FROM dcw_water_checks"
                        " WHERE plant_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified water check",
                        "dcw_plant_checks_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="dcw_plants",
            label="recovery plant",
            row=row,
            target=target,
            transitions=PLANT_TRANSITIONS,
            audit_action="dcwplant.status",
            entity="dcw_plant",
            extra=extra,
        )
        return get_plant(store, code)


active_share_bp = share_checker("status", "active")
