"""Asset lifecycle views: age, remaining life, value, timeline.

No separate lifecycle-events table: the timeline reuses the records
that already carry the history — inspections, faults, valuations
and completed repowering lines — merged in date order, so the
timeline cannot disagree with the registers it summarises.

Useful life comes from the asset's latest valuation at or before
``as_of`` when one exists, else a stated per-kind default (solar
25 years, wind 20, battery 10, inverter 15). The source is named
in every answer (``life_source``), and portfolio book value counts
only valued assets while stating how many are unvalued.
"""

from __future__ import annotations

from datetime import date

from solvara import validate
from solvara.assets import get_asset_row
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import add_months, parse_day, whole_months_between
from solvara.units import format_cents, format_kw

DEFAULT_LIFE_MONTHS = {
    "solar_array": 300,
    "wind_turbine": 240,
    "battery": 120,
    "inverter": 180,
}


def _latest_valuation(store: Store, asset_id: int, day: date) -> Row | None:
    return store.fetch_one(
        "SELECT * FROM asset_valuations WHERE asset_id = ? AND as_of <= ?"
        " ORDER BY as_of DESC, id DESC LIMIT 1",
        (asset_id, day.isoformat()),
    )


def _life(store: Store, asset: Row, day: date) -> tuple[int, str, Row | None]:
    valuation = _latest_valuation(store, int(asset["id"]), day)
    if valuation is not None:
        return int(valuation["useful_life_months"]), "valuation", valuation
    return DEFAULT_LIFE_MONTHS[str(asset["kind"])], "kind_default", None


def _asset_view(store: Store, asset: Row, day: date) -> Payload:
    life, source, valuation = _life(store, asset, day)
    installed = asset["installed_on"]
    age = whole_months_between(parse_day(str(installed)), day) if installed is not None else None
    end_of_life = add_months(parse_day(str(installed)), life) if installed is not None else None
    fault = store.fetch_one(
        "SELECT COUNT(*) AS n, MIN(date(detected_at)) AS first_day FROM faults"
        " WHERE asset_id = ? AND status IN ('open', 'acknowledged')"
        " AND date(detected_at) <= ?",
        (asset["id"], day.isoformat()),
    )
    open_faults = int(fault["n"]) if fault else 0
    longest_fault_days = (
        (day - parse_day(str(fault["first_day"]))).days
        if fault is not None and fault["first_day"] is not None
        else 0
    )
    inspection = store.fetch_one(
        "SELECT code, at, result FROM inspections WHERE asset_id = ?"
        " AND date(at) <= ? ORDER BY at DESC, id DESC LIMIT 1",
        (asset["id"], day.isoformat()),
    )
    return {
        "asset": asset["code"],
        "site": asset["site_code"],
        "kind": asset["kind"],
        "status": asset["status"],
        "rated_w": asset["rated_power_w"],
        "rated_kw": format_kw(int(asset["rated_power_w"])),
        "installed_on": installed,
        "as_of": day.isoformat(),
        "age_months": age,
        "useful_life_months": life,
        "life_source": source,
        "remaining_months": life - age if age is not None else None,
        "end_of_life_on": end_of_life.isoformat() if end_of_life else None,
        "past_end_of_life": bool(age is not None and age >= life),
        "latest_valuation": valuation["code"] if valuation else None,
        "book_value_cents": int(valuation["book_value_cents"]) if valuation else None,
        "book_value_usd": (format_cents(int(valuation["book_value_cents"])) if valuation else None),
        "impairment_cents": int(valuation["impairment_cents"]) if valuation else None,
        "open_faults": open_faults,
        "longest_open_fault_days": longest_fault_days,
        "last_inspection": inspection["code"] if inspection else None,
        "last_inspection_at": inspection["at"] if inspection else None,
        "last_inspection_result": inspection["result"] if inspection else None,
    }


def asset_lifecycle(store: Store, asset_code: str, *, as_of: str) -> Payload:
    """One asset's age, remaining life, book value and condition."""
    day = parse_day(as_of, "as_of")
    return _asset_view(store, get_asset_row(store, asset_code), day)


def asset_events(store: Store, asset_code: str) -> Payload:
    """Merged timeline from inspections, faults, valuations, repowering."""
    asset = get_asset_row(store, asset_code)
    events: list[Payload] = []
    if asset["installed_on"] is not None:
        events.append(
            {"at": asset["installed_on"], "kind": "installed", "code": asset_code, "detail": ""}
        )
    sources = (
        (
            "inspection",
            "SELECT code, date(at) AS at, result AS detail FROM inspections" " WHERE asset_id = ?",
        ),
        (
            "fault",
            "SELECT code, date(detected_at) AS at, status AS detail FROM faults"
            " WHERE asset_id = ?",
        ),
        (
            "valuation",
            "SELECT code, as_of AS at, method AS detail FROM asset_valuations"
            " WHERE asset_id = ?",
        ),
        (
            "repowering",
            "SELECT repowering_projects.code AS code,"
            " date(repowering_projects.completed_at) AS at,"
            " repowering_assets.action AS detail FROM repowering_assets"
            " JOIN repowering_projects"
            " ON repowering_projects.id = repowering_assets.project_id"
            " WHERE repowering_assets.asset_id = ?"
            " AND repowering_projects.status = 'completed'",
        ),
    )
    for kind, sql in sources:
        for row in store.fetch_all(sql, (asset["id"],)):
            events.append(
                {"at": row["at"], "kind": kind, "code": row["code"], "detail": row["detail"]}
            )
    events.sort(key=lambda event: (str(event["at"]), str(event["kind"]), str(event["code"])))
    return {"asset": asset_code, "site": asset["site_code"], "events": events, "count": len(events)}


def _fleet_views(store: Store, day: date, site_code: str | None) -> list[Payload]:
    site_filter = validate.optional_code(site_code, "site")
    rows = store.fetch_all(
        "SELECT assets.*, sites.code AS site_code FROM assets"
        " JOIN sites ON sites.id = assets.site_id"
        " WHERE assets.status != 'decommissioned'"
        " AND (? IS NULL OR sites.code = ?) ORDER BY sites.code, assets.code",
        (site_filter, site_filter),
    )
    return [_asset_view(store, row, day) for row in rows]


def _aggregate(views: list[Payload], key: str) -> list[Payload]:
    groups: dict[str, Payload] = {}
    for view in views:
        name = str(view[key])
        group = groups.setdefault(
            name,
            {
                key: name,
                "assets": 0,
                "valued_assets": 0,
                "book_value_cents": 0,
                "impairment_cents": 0,
                "past_end_of_life": 0,
            },
        )
        group["assets"] = int(group["assets"]) + 1
        if view["book_value_cents"] is not None:
            group["valued_assets"] = int(group["valued_assets"]) + 1
            group["book_value_cents"] = int(group["book_value_cents"]) + int(
                view["book_value_cents"]  # type: ignore[arg-type]
            )
            group["impairment_cents"] = int(group["impairment_cents"]) + int(
                view["impairment_cents"] or 0  # type: ignore[arg-type]
            )
        if view["past_end_of_life"]:
            group["past_end_of_life"] = int(group["past_end_of_life"]) + 1
    result = [groups[name] for name in sorted(groups)]
    for group in result:
        group["book_value_usd"] = format_cents(int(group["book_value_cents"]))
    return result


def portfolio_value(store: Store, *, as_of: str, site_code: str | None = None) -> Payload:
    """Book value by site and kind from each asset's latest valuation.

    Decommissioned assets are excluded. Unvalued assets contribute
    no book value and are counted, so the total is never silently
    understated; ``flagged`` (unvalued or past end of life) drives
    the CLI exit status.
    """
    day = parse_day(as_of, "as_of")
    views = _fleet_views(store, day, site_code)
    valued = [view for view in views if view["book_value_cents"] is not None]
    book = sum(int(view["book_value_cents"]) for view in valued)  # type: ignore[arg-type]
    impairment = sum(int(view["impairment_cents"] or 0) for view in valued)  # type: ignore[arg-type]
    past = sum(1 for view in views if view["past_end_of_life"])
    unvalued = len(views) - len(valued)
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "assets": len(views),
        "valued_assets": len(valued),
        "unvalued_assets": unvalued,
        "past_end_of_life": past,
        "book_value_cents": book,
        "book_value_usd": format_cents(book),
        "impairment_cents": impairment,
        "by_site": _aggregate(views, "site"),
        "by_kind": _aggregate(views, "kind"),
        "flagged": bool(unvalued or past),
    }


def end_of_life_report(
    store: Store, *, as_of: str, site_code: str | None = None, within_months: int = 0
) -> Payload:
    """Assets past useful life (or due within the horizon), exit-1 news.

    Remaining life uses the latest valuation's useful life, else
    the per-kind default; assets with no installed-on date cannot
    be aged and are counted separately instead of guessed.
    """
    if within_months < 0:
        raise ValidationError("within_months must not be negative", code="negative_value")
    day = parse_day(as_of, "as_of")
    views = _fleet_views(store, day, site_code)
    due = [
        view
        for view in views
        if view["remaining_months"] is not None and int(view["remaining_months"]) <= within_months  # type: ignore[arg-type]
    ]
    due.sort(key=lambda view: (int(view["remaining_months"]), str(view["asset"])))  # type: ignore[arg-type]
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "within_months": within_months,
        "assets": due,
        "count": len(due),
        "past_end_of_life": sum(1 for view in due if view["past_end_of_life"]),
        "unaged_assets": sum(1 for view in views if view["age_months"] is None),
    }
