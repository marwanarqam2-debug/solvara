"""Soiling stations and paired-reference measurements.

A soiling station watches one array (or a whole site) with a clean
reference beside the soiled surface, so the loss is measured rather
than modelled: each measurement records the clean and soiled yield
in exact watt-hours over the same period, and the soiling ratio and
loss in basis points are always derived from those two figures,
never stored, so reported loss can never drift from the yields.
The station carries the loss threshold that should trigger a
cleaning campaign; measurements at or above it are flagged, and the
cleaning-due report reads that promise back.

Stations are drafted, activated, suspended and retired; a retired
station takes no new measurements, and retirement is refused while
unverified measurements are still open. Verification is a
second-person decision dated no earlier than the measurement, so a
loss figure that can trigger spending always passes two hands.
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.entity_lifecycle import DRAFT_ACTIVE_LIFECYCLE
from solvara.render import Payload
from solvara.soiling_measurements import (
    MEASUREMENT_METHODS as MEASUREMENT_METHODS,
    MEASUREMENT_STATUSES as MEASUREMENT_STATUSES,
    MEASUREMENT_TRANSITIONS as MEASUREMENT_TRANSITIONS,
    add_measurement as add_measurement,
    get_measurement as get_measurement,
    list_measurements as list_measurements,
    measurement_row as measurement_row,
    present_measurement as present_measurement,
    set_measurement_status as set_measurement_status,
)
from solvara.store import Row, Store
from solvara.units import (
    ratio_bp,
    require_positive,
    require_threshold_bp,
)

STATION_KINDS = ("reference_cell", "paired_module", "dust_sensor", "optical")
STATION_STATUSES = entity.DRAFT_ACTIVE_STATUSES

STATION_TRANSITIONS = DRAFT_ACTIVE_LIFECYCLE

_STATION_SELECT = (
    "SELECT soiling_stations.*, sites.code AS site_code,"
    " assets.code AS asset_code FROM soiling_stations"
    " JOIN sites ON sites.id = soiling_stations.site_id"
    " LEFT JOIN assets ON assets.id = soiling_stations.asset_id"
)
_STATION_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("asset", "asset_code"),
    "kind",
    "tilt_tenths_deg",
    entity.tenths_field("tilt_deg", "tilt_tenths_deg"),
    "trigger_loss_bp",
    entity.bp_field("trigger_loss_percent", "trigger_loss_bp"),
    "reference_capacity_w",
    entity.kw_field("reference_capacity_kw", "reference_capacity_w"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
station_row = entity.row_lookup(_STATION_SELECT, "soiling_stations", "soiling station")


def resolve_array_asset(store: Store, site: Row, asset_code: str | None) -> int | None:
    """Optional solar-array asset at ``site``, typed refusals otherwise.

    Shared by stations, cleaning campaigns and tracker fleets, so a
    foreign, non-array or decommissioned asset fails identically
    wherever it is named.
    """
    if asset_code is None:
        return None
    asset = store.fetch_one(
        "SELECT id, site_id, kind, status, rated_power_w FROM assets WHERE code = ?",
        (validate.require_code(asset_code, "asset"),),
    )
    if asset is None:
        raise errors.NotFoundError(f"asset not found: {asset_code}", code="asset_not_found")
    if int(asset["site_id"]) != int(site["id"]):
        raise errors.ConflictError(
            f"asset {asset_code} is not at site {site['code']}",
            code="asset_site_mismatch",
        )
    if asset["kind"] != "solar_array":
        raise errors.ConflictError(
            f"asset {asset_code} is a {asset['kind']}; soiling and cleaning"
            " operations need a solar array",
            code="asset_not_array",
        )
    if asset["status"] == "decommissioned":
        raise errors.ConflictError(
            f"asset {asset_code} is decommissioned", code="asset_decommissioned"
        )
    return int(asset["id"])


def soiling_ratio_bp(clean_yield_wh: int, soiled_yield_wh: int) -> int:
    """Soiled yield as a share of clean yield, in basis points."""
    ratio = ratio_bp(soiled_yield_wh, clean_yield_wh)
    if ratio is None:  # pragma: no cover - clean yield positive by CHECK
        raise errors.ValidationError("clean yield must be positive", code="non_positive_value")
    return ratio


def loss_bp(clean_yield_wh: int, soiled_yield_wh: int) -> int:
    """Soiling loss in basis points: the complement of the ratio."""
    return 10_000 - soiling_ratio_bp(clean_yield_wh, soiled_yield_wh)


require_live_station = entity.status_guard(
    station_row,
    "soiling station",
    forbidden={"retired": ("station_retired", "is retired")},
)


require_active_station = entity.status_guard(
    station_row,
    "soiling station",
    forbidden={"retired": ("station_retired", "is retired")},
    required=("active", "station_not_active", "; measurements need an active station"),
)


def present_station(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _STATION_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM soiling_measurements WHERE station_id = ?"
            "   AND status = 'recorded') AS recorded_count,"
            " (SELECT COUNT(*) FROM soiling_measurements WHERE station_id = ?"
            "   AND status = 'verified') AS verified_count,"
            " (SELECT COUNT(*) FROM cleaning_campaigns WHERE station_id = ?"
            "   AND status IN ('draft','approved','in_progress'))"
            "   AS open_campaigns",
            (row["id"],) * 3,
        )
    )
    latest = store.fetch_one(
        "SELECT code, recorded_on, clean_yield_wh, soiled_yield_wh"
        " FROM soiling_measurements WHERE station_id = ?"
        " AND status = 'verified'"
        " ORDER BY recorded_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    presented["recorded_measurements"] = int(totals["recorded_count"])
    presented["verified_measurements"] = int(totals["verified_count"])
    presented["open_campaigns"] = int(totals["open_campaigns"])
    presented["latest_measurement"] = latest["code"] if latest else None
    presented["latest_recorded_on"] = latest["recorded_on"] if latest else None
    latest_loss = (
        loss_bp(int(latest["clean_yield_wh"]), int(latest["soiled_yield_wh"])) if latest else None
    )
    presented["latest_loss_bp"] = latest_loss
    presented["cleaning_due"] = bool(
        row["status"] == "active"
        and latest_loss is not None
        and latest_loss >= int(row["trigger_loss_bp"])
    )
    return presented


get_station = entity.derived_presenter(station_row, present_station)

list_stations = entity.presenting_lister(
    "list_stations",
    _STATION_SELECT,
    _STATION_SPEC,
    "soiling_stations.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "soiling_stations.status",
            validate.choice_filter(STATION_STATUSES, "status"),
        ),
        ("kind", "soiling_stations.kind", validate.choice_filter(STATION_KINDS, "kind")),
    ),
    get_station,
)


def add_station(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    kind: str,
    tilt_tenths_deg: int,
    trigger_loss_bp: int,
    reference_capacity_w: int,
    asset_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, STATION_KINDS, "kind")
    if not 0 <= tilt_tenths_deg <= 900:
        raise errors.ValidationError(
            "tilt must be between 0 and 90 degrees", code="tilt_out_of_range"
        )
    require_threshold_bp(trigger_loss_bp, "trigger_loss")
    require_positive(reference_capacity_w, "reference_capacity")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        asset_id = resolve_array_asset(store, site, asset_code)
        return entity.create_row(
            store,
            actor,
            table="soiling_stations",
            label="soiling station",
            values={
                "code": code,
                "site_id": site["id"],
                "asset_id": asset_id,
                "kind": kind,
                "tilt_tenths_deg": tilt_tenths_deg,
                "trigger_loss_bp": trigger_loss_bp,
                "reference_capacity_w": reference_capacity_w,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="soilstation.add",
            entity="soiling_station",
            detail=f"{kind} station at {site_code} trigger {trigger_loss_bp} bp",
            present_row=lambda s, c: get_station(s, c),
        )


def _set_station_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active":
            site = sites.get_site_row(store, str(row["site_code"]))
            if site["status"] == "decommissioned":
                raise errors.ConflictError(
                    f"site {row['site_code']} is decommissioned", code="site_closed"
                )
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM soiling_measurements WHERE station_id = ?"
                    " AND status = 'recorded' ORDER BY code LIMIT 1",
                    "unverified measurement",
                    "station_measurements_open",
                ),
                (
                    "SELECT code FROM cleaning_campaigns WHERE station_id = ?"
                    " AND status IN ('draft','approved','in_progress')"
                    " ORDER BY code LIMIT 1",
                    "open cleaning campaign",
                    "station_campaigns_open",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"soiling station {code} still has {label} {found['code']}",
                        code=error,
                    )

    return guard


set_station_status = entity.status_setter(
    STATION_STATUSES,
    table="soiling_stations",
    label="soiling station",
    lookup=station_row,
    transitions=STATION_TRANSITIONS,
    audit_action="soilstation.status",
    entity="soiling_station",
    get_one=get_station,
    guard_factory=_set_station_status_guard,
)


# Measurement register, split into soiling_measurements.py;
# re-exported so callers keep the single ``soiling`` surface.

__all__ = [
    "MEASUREMENT_METHODS",
    "MEASUREMENT_STATUSES",
    "MEASUREMENT_TRANSITIONS",
    "add_measurement",
    "get_measurement",
    "list_measurements",
    "measurement_row",
    "present_measurement",
    "set_measurement_status",
]
