"""EV charging tariffs and time-of-use price bands.

An EV tariff is the price promise for charging at one site: a retail,
fleet or roaming kind, an energy price, an optional export price for
vehicle-to-grid energy sold back during the session, and a flat
session fee. Validity is a date window and the lifecycle is
draft -> active <-> suspended -> retired; two active tariffs of one
kind at one site may not overlap, so the price a driver sees is never
ambiguous. Time-of-use bands override the energy price by minute of
day (UTC, matching session timestamps) without touching the session
fee or export price; bands on one tariff may not overlap either.

A session naming an EV tariff snapshots the resolved energy price,
export price and session fee at start, so later tariff or band edits
never rewrite a recorded session's cost.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import require_open_site
from solvara.store import Row, Store
from solvara.timeutil import parse_day, parse_instant
from solvara.units import require_non_negative
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
)

TARIFF_KINDS = ("retail", "fleet", "roaming")
TARIFF_STATUSES = ("draft", "active", "suspended", "retired")
BAND_STATUSES = ("active", "retired")

TARIFF_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
BAND_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    "retired": (),
}

_TARIFF_SELECT = (
    "SELECT ev_tariffs.*, sites.code AS site_code FROM ev_tariffs"
    " JOIN sites ON sites.id = ev_tariffs.site_id"
)
_TARIFF_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "kind",
    "price_micro_cents_per_kwh",
    entity.price_field("price_usd_per_kwh", "price_micro_cents_per_kwh"),
    "export_price_micro_cents_per_kwh",
    entity.price_field(
        "export_price_usd_per_kwh", "export_price_micro_cents_per_kwh", optional=True
    ),
    "session_fee_cents",
    entity.cents_field("session_fee_usd", "session_fee_cents"),
    "valid_from",
    "valid_to",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
tariff_row = entity.row_lookup(_TARIFF_SELECT, "ev_tariffs", "ev tariff")


def _tariff_totals(store: Store, tariff_id: object) -> Payload:
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ev_tariff_bands WHERE tariff_id = ?"
            "   AND status = 'active') AS active_bands,"
            " (SELECT COUNT(*) FROM charging_sessions"
            "   WHERE tariff_reference = (SELECT code FROM ev_tariffs"
            "     WHERE id = ?)) AS sessions",
            (tariff_id, tariff_id),
        )
    )
    return {
        "active_bands": int(counts["active_bands"]),
        "session_count": int(counts["sessions"]),
    }


def get_tariff(store: Store, code: str) -> Payload:
    row = tariff_row(store, code)
    return {**entity.present(row, _TARIFF_SPEC), **_tariff_totals(store, row["id"])}


list_tariffs = entity.presenting_lister(
    "list_tariffs",
    _TARIFF_SELECT,
    _TARIFF_SPEC,
    "ev_tariffs.valid_from, ev_tariffs.code",
    (
        ("site_code", "sites.code", optional_code),
        ("kind", "ev_tariffs.kind", choice_filter(TARIFF_KINDS, "kind")),
        ("status", "ev_tariffs.status", choice_filter(TARIFF_STATUSES, "status")),
    ),
    get_tariff,
)


def add_tariff(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    kind: str,
    price_micro_cents_per_kwh: int,
    export_price_micro_cents_per_kwh: int | None = None,
    session_fee_cents: int = 0,
    valid_from: str,
    valid_to: str | None = None,
    note: str = "",
) -> Payload:
    code = require_code(code)
    kind = require_choice(kind, TARIFF_KINDS, "kind")
    require_non_negative(price_micro_cents_per_kwh, "price")
    if export_price_micro_cents_per_kwh is not None:
        require_non_negative(export_price_micro_cents_per_kwh, "export_price")
    require_non_negative(session_fee_cents, "session_fee")
    start = parse_day(valid_from, "valid_from")
    end = parse_day(valid_to, "valid_to") if valid_to else None
    if end is not None and end <= start:
        raise ValidationError("valid_to must be after valid_from", code="bad_period")
    with store.transaction():
        site = require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="ev_tariffs",
            label="ev tariff",
            values={
                "code": code,
                "site_id": site["id"],
                "kind": kind,
                "price_micro_cents_per_kwh": price_micro_cents_per_kwh,
                "export_price_micro_cents_per_kwh": export_price_micro_cents_per_kwh,
                "session_fee_cents": session_fee_cents,
                "valid_from": start.isoformat(),
                "valid_to": end.isoformat() if end else None,
                "status": "draft",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="evtariff.add",
            entity="ev_tariff",
            detail=f"{kind} at {site_code} from {start.isoformat()}",
            present_row=lambda s, c: get_tariff(s, c),
        )


def _tariff_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target != "active":
            return
        clash = store.fetch_one(
            "SELECT code FROM ev_tariffs WHERE site_id = ? AND kind = ?"
            " AND status = 'active' AND id != ?"
            " AND valid_from < COALESCE(?, '9999-12-31')"
            " AND ? < COALESCE(valid_to, '9999-12-31')"
            " ORDER BY code LIMIT 1",
            (row["site_id"], row["kind"], row["id"], row["valid_to"], row["valid_from"]),
        )
        if clash is not None:
            raise ConflictError(
                f"ev tariff {code} overlaps active {row['kind']} tariff"
                f" {clash['code']} at {row['site_code']}",
                code="tariff_overlap",
            )

    return guard


set_tariff_status = entity.status_setter(
    TARIFF_STATUSES,
    table="ev_tariffs",
    label="ev tariff",
    lookup=tariff_row,
    transitions=TARIFF_TRANSITIONS,
    audit_action="evtariff.status",
    entity="ev_tariff",
    get_one=get_tariff,
    guard_factory=_tariff_status_guard,
)


_BAND_SELECT = (
    "SELECT ev_tariff_bands.*, ev_tariffs.code AS tariff_code,"
    " sites.code AS site_code FROM ev_tariff_bands"
    " JOIN ev_tariffs ON ev_tariffs.id = ev_tariff_bands.tariff_id"
    " JOIN sites ON sites.id = ev_tariffs.site_id"
)
_BAND_SPEC: entity.Spec = (
    "code",
    ("tariff", "tariff_code"),
    ("site", "site_code"),
    "start_minute",
    "end_minute",
    ("start_time", lambda row: _minute_label(int(row["start_minute"]))),
    ("end_time", lambda row: _minute_label(int(row["end_minute"]))),
    "price_micro_cents_per_kwh",
    entity.price_field("price_usd_per_kwh", "price_micro_cents_per_kwh"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
band_row = entity.row_lookup(_BAND_SELECT, "ev_tariff_bands", "ev tariff band")
get_band = entity.presenter(band_row, _BAND_SPEC)
list_bands = entity.lister(
    "list_bands",
    _BAND_SELECT,
    _BAND_SPEC,
    "ev_tariff_bands.start_minute, ev_tariff_bands.code",
    (
        ("tariff_code", "ev_tariffs.code", optional_code),
        ("site_code", "sites.code", optional_code),
        ("status", "ev_tariff_bands.status", choice_filter(BAND_STATUSES, "status")),
    ),
)


def _minute_label(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def parse_minute(text: str, field: str) -> int:
    """Parse an HH:MM wall-clock minute; 24:00 only as a band end."""
    parts = text.strip().split(":")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        raise ValidationError(f"{field} is not HH:MM: {text!r}", code="bad_time")
    hour, minute = int(parts[0]), int(parts[1])
    if minute > 59 or hour > 24 or (hour == 24 and minute != 0):
        raise ValidationError(f"{field} is not a time of day: {text!r}", code="bad_time")
    return hour * 60 + minute


def add_band(
    store: Store,
    actor: str,
    *,
    code: str,
    tariff_code: str,
    start_minute: int,
    end_minute: int,
    price_micro_cents_per_kwh: int,
    note: str = "",
) -> Payload:
    code = require_code(code)
    require_non_negative(price_micro_cents_per_kwh, "price")
    if not 0 <= start_minute < end_minute <= 1440:
        raise ValidationError(
            "band window must satisfy 00:00 <= start < end <= 24:00",
            code="bad_period",
        )
    with store.transaction():
        tariff = tariff_row(store, tariff_code)
        if tariff["status"] == "retired":
            raise ConflictError(f"ev tariff {tariff_code} is retired", code="tariff_retired")
        clash = store.fetch_one(
            "SELECT code FROM ev_tariff_bands WHERE tariff_id = ?"
            " AND status = 'active' AND start_minute < ? AND ? < end_minute"
            " ORDER BY code LIMIT 1",
            (tariff["id"], end_minute, start_minute),
        )
        if clash is not None:
            raise ConflictError(
                f"band {_minute_label(start_minute)}..{_minute_label(end_minute)}"
                f" overlaps active band {clash['code']} on tariff {tariff_code}",
                code="band_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="ev_tariff_bands",
            label="ev tariff band",
            values={
                "code": code,
                "tariff_id": tariff["id"],
                "start_minute": start_minute,
                "end_minute": end_minute,
                "price_micro_cents_per_kwh": price_micro_cents_per_kwh,
                "status": "active",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="evtariff.band_add",
            entity="ev_tariff_band",
            detail=(
                f"{_minute_label(start_minute)}..{_minute_label(end_minute)}" f" on {tariff_code}"
            ),
            present_row=lambda s, c: get_band(s, c),
        )


set_band_status = entity.status_setter(
    BAND_STATUSES,
    table="ev_tariff_bands",
    label="ev tariff band",
    lookup=band_row,
    transitions=BAND_TRANSITIONS,
    audit_action="evtariff.band_status",
    entity="ev_tariff_band",
    get_one=get_band,
)


def resolve_tariff(
    store: Store, *, tariff_code: str, site_id: object, site_code: str, starts_stamp: str
) -> tuple[int, int, int]:
    """Snapshot (price, export price, session fee) for one session.

    The tariff must be active, belong to the charger site and cover
    the session start date; an active time-of-use band covering the
    start minute overrides the energy price only.
    """
    tariff = tariff_row(store, tariff_code)
    if tariff["status"] != "active":
        raise ConflictError(
            f"ev tariff {tariff_code} is {tariff['status']};" " only active tariffs price sessions",
            code="tariff_not_active",
        )
    if int(tariff["site_id"]) != int(site_id):  # type: ignore[arg-type]
        raise ValidationError(
            f"ev tariff {tariff_code} belongs to {tariff['site_code']},"
            f" not the charger site {site_code}",
            code="tariff_wrong_site",
        )
    day = starts_stamp[:10]
    if day < str(tariff["valid_from"]) or (tariff["valid_to"] and day >= str(tariff["valid_to"])):
        raise ValidationError(
            f"ev tariff {tariff_code} is not valid on {day}",
            code="tariff_not_valid",
        )
    moment = parse_instant(starts_stamp, "starts_at")
    minute = moment.hour * 60 + moment.minute
    band = store.fetch_one(
        "SELECT price_micro_cents_per_kwh FROM ev_tariff_bands"
        " WHERE tariff_id = ? AND status = 'active'"
        " AND start_minute <= ? AND ? < end_minute",
        (tariff["id"], minute, minute),
    )
    price = (
        int(band["price_micro_cents_per_kwh"])
        if band is not None
        else int(tariff["price_micro_cents_per_kwh"])
    )
    export = tariff["export_price_micro_cents_per_kwh"]
    return price, price if export is None else int(export), int(tariff["session_fee_cents"])
