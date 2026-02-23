"""Weather stations and observations: the resource record behind yield.

A station is one instrument cluster at one site — a met mast, a
pyranometer, an anemometer, or a combined unit — sampling on a
declared interval. An observation is one coded sample of the metrics
that station kind can actually measure, stored as integer milli-units
(irradiance milli-W/m2, wind milli-m/s, temperatures milli-degC,
rainfall milli-mm; wind direction whole degrees) so aggregation and
performance arithmetic never accumulate float error.

Ranges are physical envelopes, refused rather than clamped: an
irradiance of 2000 W/m2 is a broken sensor or feed, and recording it
would poison every performance ratio downstream. Quality is
``actual``/``estimated``/``suspect``; suspect samples are kept as
evidence but excluded from aggregates in ``weather_agg``. One
observation per station per instant; duplicates conflict.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.entity_decisions import two_state_status
from solvara.entity_present import Field, present_all
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant, optional_day, optional_stamp, parse_instant
from solvara.units import format_milliunits, require_positive
from solvara.validate import choice_filter, optional_code

STATION_KINDS = ("met_mast", "pyranometer", "anemometer", "combined")
STATION_STATUSES = ("active", "retired")
OBSERVATION_QUALITIES = ("actual", "estimated", "suspect")

# Metric columns with physical envelopes (milli-units, direction whole
# degrees) and the station kinds that can measure each.
METRICS: dict[str, tuple[int, int, tuple[str, ...]]] = {
    "irradiance_wm2_milli": (0, 1_500_000, ("met_mast", "pyranometer", "combined")),
    "wind_speed_ms_milli": (0, 75_000, ("met_mast", "anemometer", "combined")),
    "wind_dir_deg": (0, 359, ("met_mast", "anemometer", "combined")),
    "ambient_temp_c_milli": (-60_000, 60_000, STATION_KINDS),
    "module_temp_c_milli": (-40_000, 110_000, ("met_mast", "pyranometer", "combined")),
    "rainfall_mm_milli": (0, 500_000, ("met_mast", "combined")),
}
# Short CLI/CSV names for the metric columns.
METRIC_FIELDS = {
    "irradiance_wm2": "irradiance_wm2_milli",
    "wind_speed_ms": "wind_speed_ms_milli",
    "wind_dir_deg": "wind_dir_deg",
    "ambient_temp_c": "ambient_temp_c_milli",
    "module_temp_c": "module_temp_c_milli",
    "rainfall_mm": "rainfall_mm_milli",
}

_STATION_SELECT = (
    "SELECT weather_stations.*, sites.code AS site_code FROM weather_stations"
    " JOIN sites ON sites.id = weather_stations.site_id"
)
_STATION_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "kind",
    "name",
    "status",
    "sample_interval_seconds",
    "installed_on",
    "note",
)
station_row = entity.row_lookup(_STATION_SELECT, "weather_stations", "weather station")
get_station = entity.presenter(station_row, _STATION_SPEC)
list_stations = entity.lister(
    "list_stations",
    _STATION_SELECT,
    _STATION_SPEC,
    "weather_stations.code",
    (
        ("site_code", "sites.code", optional_code),
        ("kind", "weather_stations.kind", choice_filter(STATION_KINDS, "kind")),
        ("status", "weather_stations.status", choice_filter(STATION_STATUSES, "status")),
    ),
)
set_station_status = two_state_status(
    lookup=station_row,
    spec=_STATION_SPEC,
    table="weather_stations",
    label="weather station",
    statuses=STATION_STATUSES,
    entity="weather_station",
    audit_action="weather.station_status",
)


def add_station(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    kind: str,
    name: str = "",
    sample_interval_seconds: int = 3600,
    installed_on: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, STATION_KINDS, "kind")
    name = validate.require_name(name or code, "name", max_len=120)
    require_positive(sample_interval_seconds, "sample_interval_seconds")
    if sample_interval_seconds > 86_400:
        raise ValidationError(
            "sample interval exceeds one day; weather is sub-daily data",
            code="interval_too_long",
        )
    installed = optional_day(installed_on, "installed_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        if site["status"] == "decommissioned":
            raise ConflictError(f"site {site_code} is decommissioned", code="site_closed")
        return entity.create_row(
            store,
            actor,
            table="weather_stations",
            label="weather station",
            values={
                "code": code,
                "site_id": site["id"],
                "kind": kind,
                "name": name,
                "status": "active",
                "sample_interval_seconds": sample_interval_seconds,
                "installed_on": installed,
                "note": note,
            },
            audit_action="weather.station_add",
            entity="weather_station",
            detail=f"{kind} at {site_code}",
            lookup=station_row,
            spec=_STATION_SPEC,
        )


_OBS_SELECT = (
    "SELECT weather_observations.*, weather_stations.code AS station_code,"
    " weather_stations.kind AS station_kind, sites.code AS site_code"
    " FROM weather_observations"
    " JOIN weather_stations ON weather_stations.id = weather_observations.station_id"
    " JOIN sites ON sites.id = weather_stations.site_id"
)
observation_row = entity.row_lookup(_OBS_SELECT, "weather_observations", "weather observation")


def _milli(row: Row, column: str) -> str | None:
    value = row[column]
    return format_milliunits(int(value)) if value is not None else None


def _formatted(column: str) -> Field:
    short = next(name for name, col in METRIC_FIELDS.items() if col == column)
    if column == "wind_dir_deg":  # whole degrees, no milli formatting
        return column

    def formatted(row: Row) -> str | None:
        return _milli(row, column)

    return (short, formatted)


_OBS_SPEC: entity.Spec = (
    "code",
    ("station", "station_code"),
    ("site", "site_code"),
    "at",
    *(field for column in METRICS for field in (column, _formatted(column))),
    "quality",
    "source",
    "note",
)
get_observation = entity.presenter(observation_row, _OBS_SPEC)


def validate_metrics(station_kind: str, values: dict[str, int | None]) -> dict[str, int | None]:
    """Range- and kind-check metrics; one measured metric is required
    (direction alone is not a measurement, nor meaningful alone)."""
    cleaned: dict[str, int | None] = {}
    for column, (low, high, kinds) in METRICS.items():
        value = values.get(column)
        if value is not None:
            if station_kind not in kinds:
                raise ValidationError(
                    f"a {station_kind} station does not measure {column}",
                    code="metric_not_measured",
                )
            if not low <= value <= high:
                raise ValidationError(
                    f"{column} {value} is outside the physical range {low}..{high}",
                    code="metric_out_of_range",
                )
        cleaned[column] = value
    measured = [c for c, v in cleaned.items() if v is not None and c != "wind_dir_deg"]
    if not measured:
        raise ValidationError(
            "an observation needs at least one measured metric", code="no_metrics"
        )
    if cleaned["wind_dir_deg"] is not None and cleaned["wind_speed_ms_milli"] is None:
        raise ValidationError(
            "wind direction without wind speed is meaningless", code="direction_without_speed"
        )
    return cleaned


def record_observation(
    store: Store,
    actor: str,
    *,
    code: str,
    station_code: str,
    at: str,
    quality: str = "actual",
    source: str = "",
    note: str = "",
    **metrics: int | None,
) -> Payload:
    """Record one observation; duplicate station+instant is a conflict."""
    code = validate.require_code(code)
    unknown = sorted(set(metrics) - set(METRICS))
    if unknown:
        raise ValidationError(f"unknown weather metric: {', '.join(unknown)}", code="bad_metric")
    quality = validate.require_choice(quality, OBSERVATION_QUALITIES, "quality")
    source = validate.optional_text(source, "source", max_len=80)
    note = validate.optional_text(note, "note")
    stamp = format_instant(parse_instant(at, "at"))
    with store.transaction():
        station = station_row(store, station_code)
        if station["status"] == "retired":
            raise ConflictError(f"station {station_code} is retired", code="station_retired")
        values = validate_metrics(str(station["kind"]), metrics)
        if store.fetch_one(
            "SELECT id FROM weather_observations WHERE station_id = ? AND at = ?",
            (station["id"], stamp),
        ):
            raise ConflictError(
                f"station {station_code} already has an observation at {stamp}",
                code="duplicate_observation",
            )
        return entity.create_row(
            store,
            actor,
            table="weather_observations",
            label="weather observation",
            values={
                "code": code,
                "station_id": station["id"],
                "at": stamp,
                **values,
                "quality": quality,
                "source": source,
                "note": note,
            },
            audit_action="weather.observe",
            entity="weather_observation",
            detail=f"{station_code} {stamp} {quality}",
            lookup=observation_row,
            spec=_OBS_SPEC,
        )


def list_observations(
    store: Store,
    *,
    station_code: str | None = None,
    site_code: str | None = None,
    since: str | None = None,
    until: str | None = None,
    quality: str | None = None,
) -> list[Payload]:
    station_code = optional_code(station_code, "station")
    site_code = optional_code(site_code, "site")
    quality = (
        validate.require_choice(quality, OBSERVATION_QUALITIES, "quality")
        if quality is not None
        else None
    )
    start, end = optional_stamp(since, "since"), optional_stamp(until, "until")
    rows = store.fetch_all(
        f"{_OBS_SELECT} WHERE (? IS NULL OR weather_stations.code = ?)"
        " AND (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR weather_observations.at >= ?)"
        " AND (? IS NULL OR weather_observations.at < ?)"
        " AND (? IS NULL OR weather_observations.quality = ?)"
        " ORDER BY weather_observations.at, weather_observations.code",
        (
            station_code,
            station_code,
            site_code,
            site_code,
            start,
            start,
            end,
            end,
            quality,
            quality,
        ),
    )
    return present_all(rows, _OBS_SPEC)


def observations_between(
    store: Store, station_id: int, start_stamp: str, end_stamp: str
) -> list[Row]:
    """Raw observation rows for one station in [start, end), oldest first."""
    return store.fetch_all(
        "SELECT * FROM weather_observations WHERE station_id = ?"
        " AND at >= ? AND at < ? ORDER BY at",
        (station_id, start_stamp, end_stamp),
    )


def site_stations(store: Store, site_id: int, *, active_only: bool = True) -> list[Row]:
    """Station rows at one site, code order, for site-level analytics."""
    return store.fetch_all(
        f"{_STATION_SELECT} WHERE weather_stations.site_id = ?"
        " AND (? = 0 OR weather_stations.status = 'active')"
        " ORDER BY weather_stations.code",
        (site_id, 1 if active_only else 0),
    )
