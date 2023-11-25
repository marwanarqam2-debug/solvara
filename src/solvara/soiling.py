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

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import (
    format_kwh,
    ratio_bp,
    require_non_negative,
    require_positive,
    require_threshold_bp,
)

STATION_KINDS = ("reference_cell", "paired_module", "dust_sensor", "optical")
STATION_STATUSES = ("draft", "active", "suspended", "retired")
MEASUREMENT_METHODS = ("paired_reference", "iv_curve", "optical", "manual")
MEASUREMENT_STATUSES = ("recorded", "verified", "void")

STATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
MEASUREMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}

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

_MEASUREMENT_SELECT = (
    "SELECT soiling_measurements.*, soiling_stations.code AS station_code,"
    " soiling_stations.trigger_loss_bp AS trigger_loss_bp,"
    " sites.code AS site_code FROM soiling_measurements"
    " JOIN soiling_stations"
    " ON soiling_stations.id = soiling_measurements.station_id"
    " JOIN sites ON sites.id = soiling_stations.site_id"
)
_MEASUREMENT_SPEC: entity.Spec = (
    "code",
    ("station", "station_code"),
    ("site", "site_code"),
    "recorded_on",
    "clean_yield_wh",
    entity.kwh_field("clean_yield_kwh", "clean_yield_wh"),
    "soiled_yield_wh",
    entity.kwh_field("soiled_yield_kwh", "soiled_yield_wh"),
    "dust_density_milli_g_m2",
    entity.milli_field("dust_density_g_m2", "dust_density_milli_g_m2"),
    "rainfall_milli_mm",
    entity.milli_field("rainfall_mm", "rainfall_milli_mm"),
    "method",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
measurement_row = entity.row_lookup(
    _MEASUREMENT_SELECT, "soiling_measurements", "soiling measurement"
)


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


def require_live_station(store: Store, code: str) -> Row:
    """Station row for new obligations; retired stations take none."""
    station = station_row(store, code)
    if station["status"] == "retired":
        raise errors.ConflictError(f"soiling station {code} is retired", code="station_retired")
    return station


def require_active_station(store: Store, code: str) -> Row:
    """Station row for field activity; only active stations measure."""
    station = require_live_station(store, code)
    if station["status"] != "active":
        raise errors.ConflictError(
            f"soiling station {code} is {station['status']};"
            " measurements need an active station",
            code="station_not_active",
        )
    return station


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


def set_station_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, STATION_STATUSES, "status")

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

    return entity.lifecycle_status(
        store,
        actor,
        table="soiling_stations",
        label="soiling station",
        lookup=station_row,
        code=code,
        target=target,
        transitions=STATION_TRANSITIONS,
        audit_action="soilstation.status",
        entity="soiling_station",
        present_row=lambda s, c, _row: get_station(s, c),
        guard=guard,
    )


def present_measurement(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _MEASUREMENT_SPEC)
    clean = int(row["clean_yield_wh"])
    soiled = int(row["soiled_yield_wh"])
    loss = loss_bp(clean, soiled)
    presented["soiling_ratio_bp"] = soiling_ratio_bp(clean, soiled)
    presented["loss_bp"] = loss
    presented["lost_yield_wh"] = clean - soiled
    presented["lost_yield_kwh"] = format_kwh(clean - soiled)
    presented["trigger_loss_bp"] = int(row["trigger_loss_bp"])
    presented["exceeds_trigger"] = loss >= int(row["trigger_loss_bp"])
    return presented


get_measurement = entity.derived_presenter(measurement_row, present_measurement)

list_measurements = entity.presenting_lister(
    "list_measurements",
    _MEASUREMENT_SELECT,
    _MEASUREMENT_SPEC,
    "soiling_measurements.recorded_on, soiling_measurements.code",
    (
        ("station_code", "soiling_stations.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "soiling_measurements.status",
            validate.choice_filter(MEASUREMENT_STATUSES, "status"),
        ),
        (
            "method",
            "soiling_measurements.method",
            validate.choice_filter(MEASUREMENT_METHODS, "method"),
        ),
    ),
    get_measurement,
)


def add_measurement(
    store: Store,
    actor: str,
    *,
    code: str,
    station_code: str,
    recorded_on: str,
    clean_yield_wh: int,
    soiled_yield_wh: int,
    dust_density_milli_g_m2: int,
    rainfall_milli_mm: int,
    method: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(recorded_on, "recorded_on")
    require_positive(clean_yield_wh, "clean_yield")
    require_non_negative(soiled_yield_wh, "soiled_yield")
    if soiled_yield_wh > clean_yield_wh:
        raise errors.ValidationError(
            f"soiled yield {format_kwh(soiled_yield_wh)} kWh exceeds clean yield"
            f" {format_kwh(clean_yield_wh)} kWh; a soiled surface cannot"
            " out-yield its clean reference",
            code="soiled_above_clean",
        )
    require_non_negative(dust_density_milli_g_m2, "dust_density")
    require_non_negative(rainfall_milli_mm, "rainfall")
    method = validate.require_choice(method, MEASUREMENT_METHODS, "method")
    note = validate.optional_text(note, "note")
    with store.transaction():
        station = require_active_station(store, station_code)
        clash = store.fetch_one(
            "SELECT code FROM soiling_measurements WHERE station_id = ?"
            " AND recorded_on = ? AND method = ? AND status != 'void'"
            " ORDER BY code LIMIT 1",
            (station["id"], day.isoformat(), method),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"station {station_code} already has {method} measurement"
                f" {clash['code']} on {day}",
                code="measurement_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="soiling_measurements",
            label="soiling measurement",
            values={
                "code": code,
                "station_id": station["id"],
                "recorded_on": day.isoformat(),
                "clean_yield_wh": clean_yield_wh,
                "soiled_yield_wh": soiled_yield_wh,
                "dust_density_milli_g_m2": dust_density_milli_g_m2,
                "rainfall_milli_mm": rainfall_milli_mm,
                "method": method,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="soilmeasure.add",
            entity="soiling_measurement",
            detail=(
                f"{station_code} loss {loss_bp(clean_yield_wh, soiled_yield_wh)} bp"
                f" on {day} via {method}"
            ),
            present_row=lambda s, c: get_measurement(s, c),
        )


_MEASUREMENT_DECISION = entity.DatedDecision(
    anchor_column="recorded_on",
    audit_action="soilmeasure.status",
    before_code="verified_before_recorded",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="soiling_measurement",
    label="soiling measurement",
    message="soiling measurement {code} was recorded by {actor};" " a second person must verify it",
    on_column="verified_on",
    table="soiling_measurements",
    transitions=MEASUREMENT_TRANSITIONS,
)


def set_measurement_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """recorded -> verified (second person, dated) or void."""
    target = validate.require_choice(status, MEASUREMENT_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=measurement_row,
        get_one=get_measurement,
        code=code,
        target=target,
        on=on,
        decision=_MEASUREMENT_DECISION,
    )
