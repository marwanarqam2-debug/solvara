"""BESS enclosures and their fire-suppression systems.

An enclosure is one containerised battery unit on a battery asset:
chemistry, rack count, stored energy, separation from its
neighbours and wall fire rating are the facts every fire-safety
register hangs off. Its capacity may not exceed the asset's own
capacity, and it retires only with no live suppression, open
incident or unverified thermal event outstanding. A suppression
system covers a share of the enclosure with a stated agent mass;
coverage past 100% is refused, never clamped, one live system of
a kind serves an enclosure, and the next test date derives from
the last test plus twelve months.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import assets, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import add_months, parse_day
from solvara.units import require_non_negative, require_positive

CHEMISTRIES = ("lfp", "nmc", "nca", "lto", "sodium_ion")
ENCLOSURE_STATUSES = ("planned", "active", "maintenance", "retired")
ENCLOSURE_TRANSITIONS = entity.PLANNED_ACTIVE_LIFECYCLE
SUPPRESSION_KINDS = ("clean_agent", "aerosol", "water_mist", "co2", "dry_chemical")
SUPPRESSION_STATUSES = ("draft", "active", "suspended", "retired")
SUPPRESSION_TRANSITIONS = entity.DRAFT_ACTIVE_LIFECYCLE
# Suppression proof-test interval; next_test_on derives from it.
TEST_INTERVAL_MONTHS = 12

_ENCLOSURE_SELECT = (
    "SELECT bf_enclosures.*, assets.code AS asset_code,"
    " assets.kind AS asset_kind, assets.status AS asset_status,"
    " assets.capacity_wh AS asset_capacity_wh,"
    " sites.code AS site_code, sites.status AS site_status"
    " FROM bf_enclosures JOIN assets ON assets.id = bf_enclosures.asset_id"
    " JOIN sites ON sites.id = assets.site_id"
)
_ENCLOSURE_SPEC: entity.Spec = (
    "code",
    ("asset", "asset_code"),
    ("site", "site_code"),
    "name",
    "chemistry",
    "rack_count",
    "capacity_wh",
    entity.kwh_field("capacity_kwh", "capacity_wh"),
    "separation_milli_m",
    entity.milli_field("separation_m", "separation_milli_m"),
    "fire_rating_minutes",
    "commissioned_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
enclosure_row = entity.row_lookup(_ENCLOSURE_SELECT, "bf_enclosures", "enclosure")
require_live_enclosure = entity.status_guard(
    enclosure_row,
    "enclosure",
    forbidden={"retired": ("enclosure_retired", "is retired")},
)
require_active_enclosure = entity.status_guard(
    enclosure_row,
    "enclosure",
    forbidden={"retired": ("enclosure_retired", "is retired")},
    required=("active", "enclosure_not_active", "; this needs an active enclosure"),
)


def present_enclosure(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _ENCLOSURE_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM bf_suppression WHERE enclosure_id = ?"
            "   AND status = 'active') AS active_suppression,"
            " (SELECT COUNT(*) FROM bf_thermal_events WHERE enclosure_id = ?"
            "   AND status = 'recorded') AS unverified_thermal,"
            " (SELECT COUNT(*) FROM bf_thermal_events WHERE enclosure_id = ?"
            "   AND status = 'verified' AND severity = 'critical')"
            "   AS critical_thermal,"
            " (SELECT COUNT(*) FROM bf_gas_readings WHERE enclosure_id = ?"
            "   AND status = 'verified'"
            "   AND concentration_ppm > threshold_ppm) AS gas_exceedances,"
            " (SELECT COUNT(*) FROM bf_incidents WHERE enclosure_id = ?"
            "   AND status != 'closed') AS open_incidents,"
            " (SELECT COALESCE(SUM(damage_cents), 0) FROM bf_incidents"
            "   WHERE enclosure_id = ?) AS damage_cents",
            (row["id"],) * 6,
        )
    )
    presented.update(
        entity.int_totals(
            totals,
            "active_suppression",
            "unverified_thermal",
            "critical_thermal",
            "gas_exceedances",
            "open_incidents",
            "damage_cents",
        )
    )
    presented["capacity_per_rack_wh"] = int(row["capacity_wh"]) // int(row["rack_count"])
    latest = store.fetch_one(
        "SELECT inspected_on, score_bp, critical_count"
        " FROM bf_insurance_inspections WHERE enclosure_id = ?"
        " AND status = 'verified' ORDER BY inspected_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    presented["latest_insurance_on"] = None if latest is None else latest["inspected_on"]
    presented["latest_insurance_score_bp"] = None if latest is None else int(latest["score_bp"])
    presented["insurance_due_on"] = (
        None
        if latest is None
        else add_months(parse_day(str(latest["inspected_on"])), 12).isoformat()
    )
    drill = store.fetch_one(
        "SELECT completed_on, outcome FROM bf_drills WHERE enclosure_id = ?"
        " AND status = 'completed' ORDER BY completed_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    presented["latest_drill_on"] = None if drill is None else drill["completed_on"]
    presented["latest_drill_outcome"] = None if drill is None else drill["outcome"]
    return presented


get_enclosure = entity.derived_presenter(enclosure_row, present_enclosure)
list_enclosures = entity.presenting_lister(
    "list_enclosures",
    _ENCLOSURE_SELECT,
    _ENCLOSURE_SPEC,
    "bf_enclosures.code",
    (
        ("asset_code", "assets.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("chemistry", "bf_enclosures.chemistry", validate.choice_filter(CHEMISTRIES, "chemistry")),
        (
            "status",
            "bf_enclosures.status",
            validate.choice_filter(ENCLOSURE_STATUSES, "status"),
        ),
    ),
    get_enclosure,
)


def add_enclosure(
    store: Store,
    actor: str,
    *,
    code: str,
    asset_code: str,
    name: str,
    chemistry: str,
    rack_count: int,
    capacity_wh: int,
    separation_milli_m: int,
    fire_rating_minutes: int,
    commissioned_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    chemistry = validate.require_choice(chemistry, CHEMISTRIES, "chemistry")
    require_positive(rack_count, "rack_count")
    require_positive(capacity_wh, "capacity")
    require_non_negative(separation_milli_m, "separation")
    if not 0 <= fire_rating_minutes <= 240:
        raise errors.ValidationError(
            "fire_rating_minutes must be between 0 and 240",
            code="fire_rating_out_of_range",
        )
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        asset = assets.get_asset_row(store, asset_code)
        if asset["kind"] != "battery":
            raise errors.ValidationError(
                f"asset {asset_code} is a {asset['kind']}, not a battery",
                code="asset_not_battery",
            )
        if asset["status"] == "decommissioned":
            raise errors.ConflictError(f"asset {asset_code} is decommissioned", code="asset_closed")
        if capacity_wh > int(asset["capacity_wh"]):
            raise errors.ValidationError(
                f"enclosure capacity {capacity_wh} Wh exceeds asset"
                f" {asset_code} capacity {asset['capacity_wh']} Wh;"
                " refused, not clamped",
                code="capacity_past_asset",
            )
        return entity.create_row(
            store,
            actor,
            table="bf_enclosures",
            label="enclosure",
            values={
                "code": code,
                "asset_id": asset["id"],
                "name": name,
                "chemistry": chemistry,
                "rack_count": rack_count,
                "capacity_wh": capacity_wh,
                "separation_milli_m": separation_milli_m,
                "fire_rating_minutes": fire_rating_minutes,
                "commissioned_on": commissioned,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="bfenclosure.add",
            entity="bf_enclosure",
            detail=f"{chemistry} on {asset_code}",
            present_row=lambda s, c: get_enclosure(s, c),
        )


def _enclosure_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and (
            row["asset_status"] == "decommissioned" or row["site_status"] == "decommissioned"
        ):
            raise errors.ConflictError(
                f"asset {row['asset_code']} or its site is decommissioned",
                code="asset_closed",
            )
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM bf_suppression WHERE enclosure_id = ?"
                    " AND status IN ('draft','active','suspended')"
                    " ORDER BY code LIMIT 1",
                    "live suppression system",
                    "enclosure_suppression_live",
                ),
                (
                    "SELECT code FROM bf_incidents WHERE enclosure_id = ?"
                    " AND status != 'closed' ORDER BY code LIMIT 1",
                    "open incident",
                    "enclosure_incident_open",
                ),
                (
                    "SELECT code FROM bf_thermal_events WHERE enclosure_id = ?"
                    " AND status = 'recorded' ORDER BY code LIMIT 1",
                    "unverified thermal event",
                    "enclosure_thermal_unverified",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"enclosure {code} still has {label} {found['code']}",
                        code=error,
                    )

    return guard


set_enclosure_status = entity.status_setter(
    ENCLOSURE_STATUSES,
    table="bf_enclosures",
    label="enclosure",
    lookup=enclosure_row,
    transitions=ENCLOSURE_TRANSITIONS,
    audit_action="bfenclosure.status",
    entity="bf_enclosure",
    get_one=get_enclosure,
    guard_factory=_enclosure_guard,
)

_SUPPRESSION_SELECT = (
    "SELECT bf_suppression.*, bf_enclosures.code AS enclosure_code,"
    " bf_enclosures.status AS enclosure_status FROM bf_suppression"
    " JOIN bf_enclosures ON bf_enclosures.id = bf_suppression.enclosure_id"
)
_SUPPRESSION_SPEC: entity.Spec = (
    "code",
    ("enclosure", "enclosure_code"),
    "kind",
    "agent_grams",
    entity.kg_field("agent_kg", "agent_grams"),
    "coverage_bp",
    entity.bp_field("coverage_percent", "coverage_bp"),
    "discharge_seconds",
    "installed_on",
    "last_test_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
suppression_row = entity.row_lookup(_SUPPRESSION_SELECT, "bf_suppression", "suppression system")


def present_suppression(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SUPPRESSION_SPEC)
    presented["next_test_on"] = add_months(
        parse_day(str(row["last_test_on"])), TEST_INTERVAL_MONTHS
    ).isoformat()
    presented["agent_grams_per_coverage_bp"] = int(row["agent_grams"]) // int(row["coverage_bp"])
    return presented


get_suppression = entity.derived_presenter(suppression_row, present_suppression)
list_suppression = entity.presenting_lister(
    "list_suppression",
    _SUPPRESSION_SELECT,
    _SUPPRESSION_SPEC,
    "bf_suppression.code",
    (
        ("enclosure_code", "bf_enclosures.code", validate.optional_code),
        ("kind", "bf_suppression.kind", validate.choice_filter(SUPPRESSION_KINDS, "kind")),
        (
            "status",
            "bf_suppression.status",
            validate.choice_filter(SUPPRESSION_STATUSES, "status"),
        ),
    ),
    get_suppression,
)


def add_suppression(
    store: Store,
    actor: str,
    *,
    code: str,
    enclosure_code: str,
    kind: str,
    agent_grams: int,
    coverage_bp: int,
    discharge_seconds: int,
    installed_on: str,
    last_test_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, SUPPRESSION_KINDS, "kind")
    require_positive(agent_grams, "agent")
    if not 1 <= coverage_bp <= 10000:
        raise errors.ValidationError(
            "coverage must be between 0.01% and 100%; refused, not clamped",
            code="coverage_out_of_range",
        )
    require_positive(discharge_seconds, "discharge_seconds")
    installed = parse_day(installed_on, "installed_on").isoformat()
    tested = parse_day(last_test_on, "last_test_on").isoformat()
    if tested < installed:
        raise errors.ValidationError(
            f"last_test_on {tested} precedes installed_on {installed}",
            code="tested_before_install",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        enclosure = require_live_enclosure(store, enclosure_code)
        if installed < str(enclosure["commissioned_on"]):
            raise errors.ValidationError(
                f"installed_on {installed} precedes enclosure commissioning"
                f" {enclosure['commissioned_on']}",
                code="installed_before_commissioning",
            )
        clash = store.fetch_one(
            "SELECT code FROM bf_suppression WHERE enclosure_id = ? AND kind = ?"
            " AND status != 'retired' ORDER BY code LIMIT 1",
            (enclosure["id"], kind),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"enclosure {enclosure_code} already has live {kind}"
                f" suppression {clash['code']}",
                code="suppression_kind_taken",
            )
        return entity.create_row(
            store,
            actor,
            table="bf_suppression",
            label="suppression system",
            values={
                "code": code,
                "enclosure_id": enclosure["id"],
                "kind": kind,
                "agent_grams": agent_grams,
                "coverage_bp": coverage_bp,
                "discharge_seconds": discharge_seconds,
                "installed_on": installed,
                "last_test_on": tested,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="bfsuppression.add",
            entity="bf_suppression",
            detail=f"{kind} on {enclosure_code}",
            present_row=lambda s, c: get_suppression(s, c),
        )


def _suppression_guard(_store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["enclosure_status"] == "retired":
            raise errors.ConflictError(
                f"enclosure {row['enclosure_code']} is retired",
                code="enclosure_retired",
            )

    return guard


set_suppression_status = entity.status_setter(
    SUPPRESSION_STATUSES,
    table="bf_suppression",
    label="suppression system",
    lookup=suppression_row,
    transitions=SUPPRESSION_TRANSITIONS,
    audit_action="bfsuppression.status",
    entity="bf_suppression",
    get_one=get_suppression,
    guard_factory=_suppression_guard,
)
