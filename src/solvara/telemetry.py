"""Asset telemetry channels and samples with data-quality flags.

A channel is one measured quantity on one asset — inverter power, a
solar string's current, a turbine's wind speed, a battery's state of
charge — sampled at a declared interval. Values are stored as
integer milli-units of the channel unit, parsed exactly, so
aggregation never accumulates float error. Each channel carries
plausible bounds: a sample outside them is recorded as ``suspect``
rather than silently accepted as good or dropped, because the fact
that the sensor reported it is itself operational evidence.

Channel kinds are checked against the asset they attach to
(irradiance belongs to a solar array, wind speed to a turbine,
state of charge to a battery), and a group label lets sibling
channels — the strings of one array, the inverters of one site — be
compared for imbalance in ``telemetry_agg``.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.assets import get_asset_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_instant
from solvara.units import format_milliunits, require_positive

CHANNEL_KINDS = (
    "power",
    "energy",
    "voltage",
    "current",
    "temperature",
    "irradiance",
    "wind_speed",
    "soc",
    "frequency",
)
SAMPLE_QUALITIES = ("good", "suspect", "bad")

# Default unit and plausible bounds (milli-units) per kind. Bounds are
# deliberately wide physical envelopes, not operating targets: outside
# them a reading is suspect, inside them it is merely data.
KIND_DEFAULTS: dict[str, tuple[str, int | None, int | None]] = {
    "power": ("kW", None, None),
    "energy": ("kWh", 0, None),
    "voltage": ("V", 0, None),
    "current": ("A", None, None),
    "temperature": ("C", -60_000, 120_000),
    "irradiance": ("W/m2", 0, 1_600_000),
    "wind_speed": ("m/s", 0, 75_000),
    "soc": ("percent", 0, 100_000),
    "frequency": ("Hz", 40_000, 60_000),
}
# Which asset kinds a channel kind can measure; absent means any.
KIND_ASSETS: dict[str, tuple[str, ...]] = {
    "irradiance": ("solar_array",),
    "wind_speed": ("wind_turbine",),
    "soc": ("battery",),
}

_SELECT = (
    "SELECT telemetry_channels.*, assets.code AS asset_code,"
    " assets.kind AS asset_kind, sites.code AS site_code"
    " FROM telemetry_channels"
    " JOIN assets ON assets.id = telemetry_channels.asset_id"
    " JOIN sites ON sites.id = assets.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("asset", "asset_code"),
    ("site", "site_code"),
    "kind",
    "unit",
    "group_label",
    "sample_interval_seconds",
    "min_milli",
    "max_milli",
    "status",
)

channel_row = entity.row_lookup(_SELECT, "telemetry_channels", "telemetry channel")


def _present(row: Row) -> Payload:
    return entity.present(row, _SPEC)


def add_channel(
    store: Store,
    actor: str,
    *,
    code: str,
    asset_code: str,
    kind: str,
    sample_interval_seconds: int = 300,
    unit: str | None = None,
    group_label: str = "",
    min_milli: int | None = None,
    max_milli: int | None = None,
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CHANNEL_KINDS, "kind")
    require_positive(sample_interval_seconds, "sample_interval_seconds")
    if sample_interval_seconds > 86_400:
        raise ValidationError(
            "sample interval exceeds one day; telemetry is sub-daily data",
            code="interval_too_long",
        )
    default_unit, default_min, default_max = KIND_DEFAULTS[kind]
    unit = validate.optional_text(unit, "unit", max_len=16) or default_unit
    group_label = validate.optional_text(group_label, "group_label", max_len=64)
    low = default_min if min_milli is None else min_milli
    high = default_max if max_milli is None else max_milli
    if low is not None and high is not None and high <= low:
        raise ValidationError("channel max must exceed min", code="bad_bounds")
    stamp = format_instant(now_utc())
    with store.transaction():
        asset = get_asset_row(store, asset_code)
        allowed = KIND_ASSETS.get(kind)
        if allowed is not None and asset["kind"] not in allowed:
            raise ConflictError(
                f"a {kind} channel does not belong on a {asset['kind']}",
                code="channel_asset_mismatch",
            )
        if asset["status"] == "decommissioned":
            raise ConflictError(f"asset {asset_code} is decommissioned", code="asset_closed")
        entity.require_unique_code(store, "telemetry_channels", code, "telemetry channel")
        store.execute(
            "INSERT INTO telemetry_channels(code, asset_id, kind, unit, group_label,"
            " sample_interval_seconds, min_milli, max_milli, status, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                asset["id"],
                kind,
                unit,
                group_label,
                sample_interval_seconds,
                low,
                high,
                stamp,
                stamp,
            ),
        )
        store.audit(
            actor, "telemetry.channel_add", "telemetry_channel", code, f"{kind} on {asset_code}"
        )
        return _present(channel_row(store, code))


def retire_channel(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = channel_row(store, code)
        entity.require_status_change("telemetry channel", code, str(row["status"]), "retired")
        store.execute(
            "UPDATE telemetry_channels SET status = 'retired', updated_at = ? WHERE id = ?",
            (format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "telemetry.channel_retire", "telemetry_channel", str(row["code"]))
        return _present(channel_row(store, code))


def get_channel(store: Store, code: str) -> Payload:
    return _present(channel_row(store, code))


list_channels = entity.lister(
    "list_channels",
    _SELECT,
    _SPEC,
    "telemetry_channels.code",
    (
        ("asset_code", "assets.code", validate.optional_code),
        ("kind", "telemetry_channels.kind", validate.choice_filter(CHANNEL_KINDS, "kind")),
        (
            "status",
            "telemetry_channels.status",
            validate.choice_filter(("active", "retired"), "status"),
        ),
    ),
)


def _present_sample(row: Row) -> Payload:
    return {
        "channel": row["channel_code"],
        "at": row["at"],
        "value_milli": int(row["value_milli"]),
        "value": format_milliunits(int(row["value_milli"])),
        "unit": row["unit"],
        "quality": row["quality"],
        "out_of_range": bool(row["out_of_range"]),
        "source": row["source"],
    }


_SAMPLE_SELECT = (
    "SELECT telemetry_samples.*, telemetry_channels.code AS channel_code,"
    " telemetry_channels.unit AS unit,"
    " CASE WHEN (telemetry_channels.min_milli IS NOT NULL"
    "   AND telemetry_samples.value_milli < telemetry_channels.min_milli)"
    "  OR (telemetry_channels.max_milli IS NOT NULL"
    "   AND telemetry_samples.value_milli > telemetry_channels.max_milli)"
    " THEN 1 ELSE 0 END AS out_of_range"
    " FROM telemetry_samples"
    " JOIN telemetry_channels ON telemetry_channels.id = telemetry_samples.channel_id"
)


def record_sample(
    store: Store,
    actor: str,
    *,
    channel_code: str,
    at: str,
    value_milli: int,
    quality: str = "good",
    source: str = "",
) -> Payload:
    """Record one sample; out-of-bounds values are forced suspect.

    The caller may downgrade quality (a known-bad sensor), but may
    not upgrade an out-of-bounds value to good: the bounds are the
    channel's physical envelope, and claiming otherwise would hide
    exactly the anomalies data-quality reporting exists to surface.
    """
    moment = parse_instant(at, "at")
    quality = validate.require_choice(quality, SAMPLE_QUALITIES, "quality")
    source = validate.optional_text(source, "source", max_len=80)
    stamp = format_instant(moment)
    with store.transaction():
        channel = channel_row(store, channel_code)
        if channel["status"] == "retired":
            raise ConflictError(f"channel {channel_code} is retired", code="channel_retired")
        low, high = channel["min_milli"], channel["max_milli"]
        out_of_range = (low is not None and value_milli < int(low)) or (
            high is not None and value_milli > int(high)
        )
        effective_quality = "suspect" if out_of_range and quality == "good" else quality
        existing = store.fetch_one(
            "SELECT id FROM telemetry_samples WHERE channel_id = ? AND at = ?",
            (channel["id"], stamp),
        )
        if existing is not None:
            raise ConflictError(
                f"channel {channel_code} already has a sample at {stamp}",
                code="duplicate_sample",
            )
        store.execute(
            "INSERT INTO telemetry_samples(channel_id, at, value_milli, quality,"
            " source, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                channel["id"],
                stamp,
                value_milli,
                effective_quality,
                source,
                format_instant(now_utc()),
            ),
        )
        store.audit(
            actor,
            "telemetry.sample_add",
            "telemetry_channel",
            str(channel["code"]),
            f"{stamp} {value_milli} {effective_quality}",
        )
        row = store.fetch_one(
            f"{_SAMPLE_SELECT} WHERE telemetry_samples.channel_id = ?"
            " AND telemetry_samples.at = ?",
            (channel["id"], stamp),
        )
        return _present_sample(entity.require_row(row, "telemetry sample", stamp))


def list_samples(
    store: Store,
    channel_code: str,
    *,
    since: str | None = None,
    until: str | None = None,
    quality: str | None = None,
) -> list[Payload]:
    channel = channel_row(store, channel_code)
    quality = (
        validate.require_choice(quality, SAMPLE_QUALITIES, "quality")
        if quality is not None
        else None
    )
    since_stamp = format_instant(parse_instant(since, "since")) if since else None
    until_stamp = format_instant(parse_instant(until, "until")) if until else None
    rows = store.fetch_all(
        f"{_SAMPLE_SELECT} WHERE telemetry_samples.channel_id = ?"
        " AND (? IS NULL OR telemetry_samples.at >= ?)"
        " AND (? IS NULL OR telemetry_samples.at < ?)"
        " AND (? IS NULL OR telemetry_samples.quality = ?)"
        " ORDER BY telemetry_samples.at",
        (
            channel["id"],
            since_stamp,
            since_stamp,
            until_stamp,
            until_stamp,
            quality,
            quality,
        ),
    )
    return [_present_sample(row) for row in rows]


def samples_between(store: Store, channel: Row, start: str, end: str) -> list[Row]:
    """Raw sample rows for aggregation, oldest first."""
    return store.fetch_all(
        "SELECT at, value_milli, quality FROM telemetry_samples"
        " WHERE channel_id = ? AND at >= ? AND at < ? ORDER BY at",
        (channel["id"], start, end),
    )
