"""BESS enclosures and their fire-suppression systems.

Split from ``bessfire_enclosures`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``bessfire_enclosures``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.entity_lifecycle import (
    DRAFT_ACTIVE_LIFECYCLE,
    PLANNED_ACTIVE_LIFECYCLE,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.validity import horizon_months

CHEMISTRIES = ("lfp", "nmc", "nca", "lto", "sodium_ion")
ENCLOSURE_STATUSES = entity.PLANNED_STATUSES
ENCLOSURE_TRANSITIONS = PLANNED_ACTIVE_LIFECYCLE
SUPPRESSION_KINDS = ("clean_agent", "aerosol", "water_mist", "co2", "dry_chemical")
SUPPRESSION_STATUSES = entity.DRAFT_ACTIVE_STATUSES
SUPPRESSION_TRANSITIONS = DRAFT_ACTIVE_LIFECYCLE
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
        else horizon_months(parse_day(str(latest["inspected_on"])), 12).isoformat()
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
