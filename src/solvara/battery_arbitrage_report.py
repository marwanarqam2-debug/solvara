"""Battery arbitrage report assembly.

Scope, window and rollups around ``solvara.battery_arbitrage``:
four batched queries (sites, batteries, plans starting in the
inclusive date window, and the tariffs overlapping those plans)
feed the per-plan priced rows, per-battery and per-site rollups
(empty sites and plan-less batteries included, as in ``battery
health``), the direction split, the tariff audit list and the
chase lists.  A plan is attributed to the window by its scheduled
start and priced over its whole window, whatever its end, so a
plan straddling the window edge counts once and whole; status is
the current snapshot, never reconstructed.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from solvara import validate
from solvara.battery_arbitrage import DIRECTIONS, plan_item, tariff_spans
from solvara.battery_arbitrage_rollups import battery_item, summarise
from solvara.errors import NotFoundError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_start, format_instant, parse_day
from solvara.units import format_price_micro

_PLAN_KEYS = (
    "code asset site direction status starts_at ends_at energy_wh"
    " stored_wh tariff_kind tariffs priced_wh unpriced_wh pricing"
    " charge_cost_cents discharge_revenue_cents net_cents"
)
_BATTERY_KEYS = (
    "asset site status capacity_kwh completed_plans charge_wh"
    " discharge_wh charge_cost_cents discharge_revenue_cents"
    " net_cents round_trip_efficiency_bp equivalent_cycles_bp"
    " net_cents_per_cycle unpriced_wh flags"
)


def _pick(rows: list[Payload], keys: str) -> list[Payload]:
    picked: list[Payload] = []
    for row in rows:
        picked.append({key: row[key] for key in keys.split()})
    return picked


def _public(plan: Payload) -> Payload:
    return {key: value for key, value in plan.items() if not key.startswith("_")}


def _tariff_rows(rows: list[Row], plans: list[Payload], invalid: list[str]) -> list[Payload]:
    """Tariffs overlapping the plans, with how the pricing used each."""
    used: dict[str, dict[str, int]] = defaultdict(lambda: {"plans": 0, "watt_seconds": 0})
    for plan in plans:
        seen: set[str] = set()
        for segment in plan["segments"]:
            if segment["tariff"]:
                code = str(segment["tariff"])
                used[code]["watt_seconds"] += int(segment["watt_seconds"])
                if code not in seen:
                    used[code]["plans"] += 1
                    seen.add(code)
    return [
        {
            "tariff": row["code"],
            "site": row["site_code"],
            "kind": row["kind"],
            "price_micro_cents_per_kwh": int(row["price_micro_cents_per_kwh"]),
            "price_usd_per_kwh": format_price_micro(int(row["price_micro_cents_per_kwh"])),
            "valid_from": row["valid_from"],
            "valid_to": row["valid_to"],
            "invalid": str(row["code"]) in invalid,
            "used_plans": used[str(row["code"])]["plans"],
            "used_watt_seconds": used[str(row["code"])]["watt_seconds"],
        }
        for row in rows
    ]


def arbitrage_report(
    store: Store,
    *,
    from_on: str,
    to_on: str,
    site_code: str | None = None,
) -> Payload:
    """Snapshot; unknown ``--site`` errors, empty scope still rolls up."""
    start = parse_day(from_on, "from")
    end = parse_day(to_on, "to")
    if end < start:
        raise ValidationError("to must not be before from", code="bad_period")
    site_code = validate.optional_code(site_code, "site")
    lower = format_instant(day_start(start))
    # No representable day after the last one; the T24 bound sorts
    # after every stamp of that day and is never parsed back.
    upper = (
        "9999-12-31T24:00:00Z"
        if end == date.max
        else format_instant(day_start(end + timedelta(days=1)))
    )
    site_rows = store.fetch_all(
        "SELECT code, kind, status FROM sites WHERE (? IS NULL OR code = ?) ORDER BY code",
        (site_code, site_code),
    )
    if site_code is not None and not site_rows:
        raise NotFoundError(f"site not found: {site_code}", code="site_not_found")
    battery_rows = store.fetch_all(
        "SELECT assets.*, sites.code AS site_code FROM assets JOIN sites"
        " ON sites.id = assets.site_id WHERE assets.kind = 'battery'"
        " AND (? IS NULL OR sites.code = ?) ORDER BY sites.code, assets.code",
        (site_code, site_code),
    )
    plan_rows = store.fetch_all(
        "SELECT dispatch_plans.*, assets.code AS asset_code,"
        " assets.capacity_wh AS capacity_wh, sites.code AS site_code"
        " FROM dispatch_plans JOIN assets ON assets.id = dispatch_plans.asset_id"
        " JOIN sites ON sites.id = assets.site_id"
        " WHERE assets.kind = 'battery' AND (? IS NULL OR sites.code = ?)"
        " AND dispatch_plans.starts_at >= ? AND dispatch_plans.starts_at < ?"
        " ORDER BY dispatch_plans.starts_at, dispatch_plans.code",
        (site_code, site_code, lower, upper),
    )
    tariff_rows: list[Row] = []
    if plan_rows:
        # Tariffs overlapping the plans themselves, not just the
        # report window: a plan starting inside the window is
        # priced over its whole window past the window edge.
        first_start = min(str(row["starts_at"]) for row in plan_rows)
        last_end = max(str(row["ends_at"]) for row in plan_rows)
        tariff_rows = store.fetch_all(
            "SELECT tariffs.*, sites.code AS site_code FROM tariffs"
            " JOIN sites ON sites.id = tariffs.site_id"
            " WHERE (? IS NULL OR sites.code = ?)"
            " AND tariffs.valid_from < ?"
            " AND (tariffs.valid_to IS NULL OR tariffs.valid_to > ?)"
            " ORDER BY sites.code, tariffs.kind, tariffs.valid_from, tariffs.code",
            (site_code, site_code, last_end, first_start),
        )
    spans, invalid_tariffs = tariff_spans(tariff_rows)
    plans = [plan_item(row, spans) for row in plan_rows]
    by_asset: dict[str, list[Payload]] = defaultdict(list)
    by_site: dict[str, list[Payload]] = defaultdict(list)
    for plan in plans:
        by_asset[str(plan["asset"])].append(plan)
        by_site[str(plan["site"])].append(plan)
    batteries = [battery_item(row, by_asset[str(row["code"])]) for row in battery_rows]
    capacity_by_site = {
        str(row["code"]): sum(int(b["capacity_wh"]) for b in batteries if b["site"] == row["code"])
        for row in site_rows
    }
    sites = [
        {
            "site": str(row["code"]),
            "site_kind": row["kind"],
            "site_status": row["status"],
            "batteries": sum(1 for b in batteries if b["site"] == row["code"]),
            "capacity_wh": capacity_by_site[str(row["code"])],
            **summarise(by_site[str(row["code"])], capacity_by_site[str(row["code"])]),
            "negative_assets": [
                b["asset"] for b in batteries if b["site"] == row["code"] and b["negative_net"]
            ],
            "assets": [b["asset"] for b in batteries if b["site"] == row["code"]],
        }
        for row in site_rows
    ]
    by_direction = [
        {"direction": d, **summarise([p for p in plans if p["direction"] == d], None, gate=False)}
        for d in DIRECTIONS
    ]
    losing = [b for b in batteries if b["negative_net"]]
    known = [b for b in batteries if b["net_known"]]  # gateable batteries
    worst = min(known, key=lambda b: (int(b["net_cents"]), str(b["asset"])), default=None)
    # First extreme wins; batteries arrive site/asset sorted, so ties break by code.
    best = max(known, key=lambda b: int(b["net_cents"]), default=None)
    fleet = summarise(plans, sum(int(b["capacity_wh"]) for b in batteries))
    rollup: Payload = {  # fleet slice plus battery/site counts and extremes
        **fleet,
        "batteries": len(batteries),
        "sites": len(sites),
        "batteries_assessed": sum(1 for b in batteries if b["assessed"]),
        "batteries_negative_net": len(losing),
        "sites_negative_net": sum(1 for s in sites if s["negative_net"]),
        "worst_battery": worst["asset"] if worst else None,
        "worst_battery_net_cents": worst["net_cents"] if worst else None,
        "best_battery": best["asset"] if best else None,
        "best_battery_net_cents": best["net_cents"] if best else None,
        # Per-battery gate: the fleet aggregate cannot dilute a loser.
        "attention_required": bool(losing),
    }
    unpriced = [p for p in plans if p["status"] == "completed" and p["unpriced_wh"]]
    overlapping = sorted({c for p in plans for c in p["overlapping_tariffs"]})
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "site": site_code,
        "rules": {
            "window": "inclusive dates; a plan counts in the window its"
            " scheduled start falls in and is priced over its whole"
            " window, whatever its end or completion time",
            "value": "completed charge plans buy planned grid energy at"
            " the site import tariff, completed discharge plans sell it"
            " at the export tariff; no metered dispatch energy is"
            " stored, so this is tariff value of the dispatch, not a"
            " settlement figure",
            "pricing": "each plan window is cut at tariff-validity"
            " boundaries and priced at fixed power; exact"
            " watt-seconds x micro-cents/kWh summed unrounded and"
            " rounded half-up to whole cents once per plan, so slice"
            " cents are sums of plan cents",
            "unpriced": "a segment no tariff covers, or overlapping"
            " tariffs cover, is unpriced energy counted and named,"
            " never valued at a guessed rate; a battery with unpriced"
            " completed energy has an unknown net and warns",
            "round_trip_efficiency_bp": "window discharge grid Wh over"
            " charge grid Wh, null unless both directions completed;"
            " a true cycle efficiency only near zero net stored Wh,"
            " so inventory build/draw is flagged beside it",
            "equivalent_cycles_bp": "discharged stored Wh over nameplate"
            " capacity (site/fleet: summed nameplate in scope), as in"
            " battery soc; net_cents_per_cycle spreads the net over"
            " those cycles, half-up",
            "scheduled": "scheduled plans are priced as a separate"
            " pipeline (scheduled_* fields) and never enter the"
            " realised net; cancelled plans are counted, not priced",
            "unknown": "no completed plan: net is zero priced cents with"
            " assessed false, counted and chased, never failed",
            "snapshot": "current asset/plan status; history is not reconstructed",
            "fails_on": "a battery whose fully priced completed net is"
            " negative (exactly zero passes); the fleet aggregate"
            " cannot dilute a losing battery",
        },
        "plans": [_public(plan) for plan in plans],
        "batteries": batteries,
        "sites": sites,
        "by_direction": by_direction,
        "tariffs": _tariff_rows(tariff_rows, plans, invalid_tariffs),
        "invalid_tariffs": invalid_tariffs,
        "overlapping_tariffs": overlapping,
        "losing_batteries": _pick(
            sorted(losing, key=lambda b: (int(b["net_cents"]), str(b["asset"]))), _BATTERY_KEYS
        ),
        "unpriced_plans": _pick(unpriced, _PLAN_KEYS),
        "scheduled_plans": _pick([p for p in plans if p["status"] == "scheduled"], _PLAN_KEYS),
        "cancelled_plans": _pick([p for p in plans if p["status"] == "cancelled"], _PLAN_KEYS),
        "no_completed_plans": _pick([b for b in batteries if not b["assessed"]], _BATTERY_KEYS),
        "rollup": rollup,
        "compliant": not losing,
        "attention_required": bool(losing),
    }
