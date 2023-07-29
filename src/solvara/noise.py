"""Sensitive receptors and time-of-day noise limits.

A receptor is a dwelling (or school, hospital, office) that a site's
turbines can be heard at, recorded against its nearest turbine with
the exact distance in metres and bearing in tenths of a degree.
Bearings and sound levels are integer tenths throughout, so a limit
comparison never depends on float rounding.

Noise limits are per receptor and per time-of-day period (day
07:00-19:00, evening 19:00-23:00, night 23:00-07:00 UTC, matching
the stored instant convention). A limit is drafted, then approved
into force by a second person; two active limits for the same
receptor and period may never overlap in effective dates, so the
limit a reading is judged against is always unambiguous. Superseded
and expired limits stay readable because past readings snapshot the
limit they were judged against.
"""

from __future__ import annotations

from solvara import assets, entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_tenths

RECEPTOR_KINDS = ("dwelling", "school", "hospital", "office", "other")
RECEPTOR_STATUSES = ("active", "unoccupied", "retired")
PERIODS = ("day", "evening", "night")

RECEPTOR_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("unoccupied", "retired"),
    "unoccupied": ("active", "retired"),
    "retired": (),
}

# Sixteen-point compass, one point per 22.5 degrees, centred on north.
_COMPASS = (
    "N",
    "NNE",
    "NE",
    "ENE",
    "E",
    "ESE",
    "SE",
    "SSE",
    "S",
    "SSW",
    "SW",
    "WSW",
    "W",
    "WNW",
    "NW",
    "NNW",
)


def compass_point(bearing_tenths: int) -> str:
    """Compass point for a bearing in tenths of a degree (0..3599)."""
    if not 0 <= bearing_tenths <= 3599:
        raise errors.ValidationError(
            f"bearing must be 0..359.9 degrees: {format_tenths(bearing_tenths)}",
            code="bearing_out_of_range",
        )
    return _COMPASS[((bearing_tenths + 112) % 3600) // 225]


def period_for_hour(hour: int) -> str:
    """Time-of-day noise period for a UTC hour: day/evening/night."""
    if not 0 <= hour <= 23:
        raise errors.ValidationError(f"hour must be 0..23: {hour}", code="bad_hour")
    if 7 <= hour < 19:
        return "day"
    if 19 <= hour < 23:
        return "evening"
    return "night"


def distance_band(distance_m: int) -> str:
    """Coarse setback band used in compliance reporting."""
    if distance_m < 500:
        return "near"
    if distance_m < 1000:
        return "medium"
    return "far"


def require_turbine(store: Store, site: Row, asset_code: str) -> Row:
    """Turbine asset at ``site``; noise/flicker attach to turbines only."""
    asset = assets.get_asset_row(store, asset_code)
    if int(asset["site_id"]) != int(site["id"]):
        raise errors.ValidationError(
            f"asset {asset_code} is not at site {site['code']}",
            code="asset_site_mismatch",
        )
    if asset["kind"] != "wind_turbine":
        raise errors.ValidationError(
            f"asset {asset_code} is a {asset['kind']}, not a wind turbine",
            code="not_a_turbine",
        )
    return asset


_RECEPTOR_SELECT = (
    "SELECT noise_receptors.*, sites.code AS site_code,"
    " assets.code AS asset_code FROM noise_receptors"
    " JOIN sites ON sites.id = noise_receptors.site_id"
    " JOIN assets ON assets.id = noise_receptors.asset_id"
)
_RECEPTOR_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("turbine", "asset_code"),
    "kind",
    "name",
    "distance_m",
    "bearing_tenths",
    entity.tenths_field("bearing_deg", "bearing_tenths"),
    "households",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
receptor_row = entity.row_lookup(_RECEPTOR_SELECT, "noise_receptors", "noise receptor")


def present_receptor(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _RECEPTOR_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM noise_limits"
            "   WHERE receptor_id = ? AND status = 'active')"
            "   AS active_limits,"
            " (SELECT COUNT(*) FROM noise_readings"
            "   WHERE receptor_id = ? AND status != 'invalidated')"
            "   AS reading_count,"
            " (SELECT COUNT(*) FROM noise_readings"
            "   WHERE receptor_id = ?"
            "   AND exceedance_status IN ('open','acknowledged','mitigated'))"
            "   AS open_exceedances,"
            " (SELECT COUNT(*) FROM noise_complaints"
            "   WHERE receptor_id = ?"
            "   AND status IN ('received','acknowledged','investigating'))"
            "   AS open_complaints,"
            " (SELECT COUNT(*) FROM flicker_calendars"
            "   WHERE receptor_id = ? AND status = 'active')"
            "   AS active_calendars,"
            " (SELECT COUNT(*) FROM mitigation_actions"
            "   WHERE receptor_id = ?"
            "   AND status IN ('planned','in_progress'))"
            "   AS open_mitigations",
            (row["id"],) * 6,
        )
    )
    presented["compass"] = compass_point(int(row["bearing_tenths"]))
    presented["distance_band"] = distance_band(int(row["distance_m"]))
    for key in (
        "active_limits",
        "reading_count",
        "open_exceedances",
        "open_complaints",
        "active_calendars",
        "open_mitigations",
    ):
        presented[key] = int(totals[key])
    return presented


get_receptor = entity.derived_presenter(receptor_row, present_receptor)

list_receptors = entity.presenting_lister(
    "list_receptors",
    _RECEPTOR_SELECT,
    _RECEPTOR_SPEC,
    "noise_receptors.distance_m, noise_receptors.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("asset_code", "assets.code", validate.optional_code),
        ("status", "noise_receptors.status", validate.choice_filter(RECEPTOR_STATUSES, "status")),
        ("kind", "noise_receptors.kind", validate.choice_filter(RECEPTOR_KINDS, "kind")),
    ),
    get_receptor,
)


def require_live_receptor(store: Store, code: str) -> Row:
    """Receptor row for new obligations; retired receptors take none."""
    receptor = receptor_row(store, code)
    if receptor["status"] == "retired":
        raise errors.ConflictError(f"noise receptor {code} is retired", code="receptor_retired")
    return receptor


def add_receptor(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    asset_code: str,
    kind: str,
    name: str,
    distance_m: int,
    bearing_tenths: int,
    households: int = 1,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, RECEPTOR_KINDS, "kind")
    name = validate.require_name(name, "name")
    if not 1 <= distance_m <= 200_000:
        raise errors.ValidationError(
            f"distance_m must be 1..200000: {distance_m}", code="distance_out_of_range"
        )
    compass_point(bearing_tenths)  # range check with its stable code
    if not 1 <= households <= 10_000:
        raise errors.ValidationError(
            f"households must be 1..10000: {households}", code="households_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        turbine = require_turbine(store, site, asset_code)
        return entity.create_row(
            store,
            actor,
            table="noise_receptors",
            label="noise receptor",
            values={
                "code": code,
                "site_id": site["id"],
                "asset_id": turbine["id"],
                "kind": kind,
                "name": name,
                "distance_m": distance_m,
                "bearing_tenths": bearing_tenths,
                "households": households,
                "status": "active",
                "created_by": actor,
                "note": note,
            },
            audit_action="receptor.add",
            entity="noise_receptor",
            detail=(
                f"{kind} {distance_m} m {compass_point(bearing_tenths)}"
                f" of {asset_code} at {site_code}"
            ),
            present_row=lambda s, c: get_receptor(s, c),
        )


def set_receptor_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, RECEPTOR_STATUSES, "status")

    def guard(row: Row) -> None:
        if target != "retired":
            return
        blockers = (
            (
                "SELECT code FROM noise_readings WHERE receptor_id = ?"
                " AND exceedance_status IN ('open','acknowledged','mitigated')"
                " ORDER BY code LIMIT 1",
                "open exceedance",
                "receptor_exceedance_open",
            ),
            (
                "SELECT code FROM noise_complaints WHERE receptor_id = ?"
                " AND status IN ('received','acknowledged','investigating')"
                " ORDER BY code LIMIT 1",
                "open complaint",
                "receptor_complaint_open",
            ),
            (
                "SELECT code FROM flicker_calendars WHERE receptor_id = ?"
                " AND status = 'active' ORDER BY code LIMIT 1",
                "active flicker calendar",
                "receptor_calendar_active",
            ),
        )
        for sql, label, error in blockers:
            found = store.fetch_one(sql, (row["id"],))
            if found is not None:
                raise errors.ConflictError(
                    f"noise receptor {code} still has {label} {found['code']};"
                    " close it before retiring the receptor",
                    code=error,
                )

    return entity.lifecycle_status(
        store,
        actor,
        table="noise_receptors",
        label="noise receptor",
        lookup=receptor_row,
        code=code,
        target=target,
        transitions=RECEPTOR_TRANSITIONS,
        audit_action="receptor.status",
        entity="noise_receptor",
        present_row=lambda s, c, _row: get_receptor(s, c),
        guard=guard,
    )
