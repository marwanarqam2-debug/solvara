"""Presentation for the availability loss attribution report.

Turns the exact watt-second buckets from ``availability_loss`` into
the payload: fleet rollup, per-cause attribution (all five categories
always present), per-site and per-kind rollups, site/kind detail and
the largest attributed events. Wh and basis points round half-up
once here; kind rollups carry fractional curtailment allocations, so
their Wh sum to the total within rounding, and they carry no gross
figure (gross is a record-level claim, presented per cause, site and
fleet). ``attributed_seconds`` is asset-seconds for outage causes
and site-seconds for curtailment. Exits 1 via ``attention_required``
when the reported fleet or any in-scope site's ``loss_bp`` is
strictly above ``--max-loss-bp``; without the flag it always exits
0, and a scope with no installed capacity (undefined share) is never
judged.
"""

from __future__ import annotations

from collections import defaultdict
from fractions import Fraction

from solvara.availability_loss import CATEGORIES, CONTEXT_KEYS, KINDS, RANK, Sweep
from solvara.availability_loss_records import run_sweep
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import format_instant
from solvara.units import format_bp, format_kwh

Number = int | Fraction


def _wh(watt_seconds: Number) -> int:
    return int(Fraction(watt_seconds, 3600) + Fraction(1, 2))


def _bp(numerator: Number, denominator: Number) -> int | None:
    if not denominator:
        return None
    return int(Fraction(numerator, denominator) * 10_000 + Fraction(1, 2))


def _scope(ws: Number, planned_ws: Number, gross_ws: Number | None, potential_ws: int) -> Payload:
    loss_bp = _bp(ws, potential_ws)
    availability_bp = _bp(potential_ws - ws, potential_ws)
    payload: Payload = {
        "potential_wh": _wh(potential_ws),
        "potential_kwh": format_kwh(_wh(potential_ws)),
        "lost_wh": _wh(ws),
        "lost_kwh": format_kwh(_wh(ws)),
        "available_wh": _wh(potential_ws - ws),
        "planned_lost_wh": _wh(planned_ws),
        "unplanned_lost_wh": _wh(ws - planned_ws),
        "loss_bp": loss_bp,
        "loss_percent": format_bp(loss_bp),
        "availability_bp": availability_bp,
        "availability_percent": format_bp(availability_bp),
    }
    if gross_ws is not None:
        payload["gross_lost_wh"] = _wh(gross_ws)
        payload["overlap_removed_wh"] = _wh(gross_ws - ws)
    return payload


def _cause_payloads(sweep: Sweep, potential_ws: int, total_ws: int) -> list[Payload]:
    rows: list[Payload] = []
    for name in CATEGORIES:
        bucket = sweep.by_cause[name]
        share_bp = _bp(bucket["ws"], total_ws)
        loss_bp = _bp(bucket["ws"], potential_ws)
        rows.append(
            {
                "cause": name,
                "precedence": RANK[name] + 1,
                "events": bucket["events"],
                "planned_events": bucket["planned_events"],
                "unplanned_events": bucket["unplanned_events"],
                "open_events": bucket["open_events"],
                "attributed_seconds": bucket["seconds"],
                "lost_wh": _wh(bucket["ws"]),
                "lost_kwh": format_kwh(_wh(bucket["ws"])),
                "planned_lost_wh": _wh(bucket["planned_ws"]),
                "unplanned_lost_wh": _wh(bucket["ws"] - bucket["planned_ws"]),
                "gross_lost_wh": _wh(bucket["gross_ws"]),
                "overlap_removed_wh": _wh(bucket["gross_ws"] - bucket["ws"]),
                "share_of_loss_bp": share_bp,
                "share_of_loss_percent": format_bp(share_bp),
                "loss_bp": loss_bp,
                "loss_percent": format_bp(loss_bp),
            }
        )
    rows.sort(key=lambda e: (-int(e["lost_wh"]), int(e["precedence"])))
    return rows


def _site_payloads(sweep: Sweep, max_loss_bp: int | None) -> list[Payload]:
    rows: list[Payload] = []
    for code, site in sweep.sites.items():
        bucket = sweep.by_site[code]
        entry: Payload = {
            "site": code,
            "status": site["status"],
            "assets": len(site["assets"]),
            "rated_w": site["rated_w"],
            **_scope(bucket["ws"], bucket["planned_ws"], bucket["gross_ws"], site["potential_ws"]),
            "causes_wh": {n: _wh(sweep.by_site_cause[(code, n)]["ws"]) for n in CATEGORIES},
            **{key: sweep.context[code][key] for key in CONTEXT_KEYS},
        }
        entry["over_max_loss"] = (
            max_loss_bp is not None
            and entry["loss_bp"] is not None
            and entry["loss_bp"] > max_loss_bp
        )
        rows.append(entry)
    rows.sort(key=lambda e: (-int(e["lost_wh"]), str(e["site"])))
    return rows


def _kind_payloads(sweep: Sweep) -> list[Payload]:
    rows: list[Payload] = []
    for kind in KINDS:
        members = [
            a for s in sweep.sites.values() for a in s["assets"].values() if a["kind"] == kind
        ]
        rated_w = sum(a["rated_w"] for a in members)
        ws = sum(sweep.kind_ws[(kind, n)] for n in CATEGORIES)
        rows.append(
            {
                "kind": kind,
                "assets": len(members),
                "rated_w": rated_w,
                **_scope(ws, sweep.kind_planned[kind], None, rated_w * sweep.window_seconds),
                "causes_wh": {n: _wh(sweep.kind_ws[(kind, n)]) for n in CATEGORIES},
            }
        )
    rows.sort(key=lambda e: (-int(e["lost_wh"]), str(e["kind"])))
    return rows


def _site_kind_payloads(sweep: Sweep) -> list[Payload]:
    rows: list[Payload] = []
    for code, site in sweep.sites.items():
        for kind in KINDS:
            members = [a for a in site["assets"].values() if a["kind"] == kind]
            if not members:
                continue
            rated_w = sum(a["rated_w"] for a in members)
            ws = sum(sweep.site_kind_ws[(code, kind, n)] for n in CATEGORIES)
            rows.append(
                {
                    "site": code,
                    "kind": kind,
                    "assets": len(members),
                    "rated_w": rated_w,
                    **_scope(
                        ws,
                        sweep.site_kind_planned[(code, kind)],
                        None,
                        rated_w * sweep.window_seconds,
                    ),
                    "causes_wh": {n: _wh(sweep.site_kind_ws[(code, kind, n)]) for n in CATEGORIES},
                }
            )
    rows.sort(key=lambda e: (-int(e["lost_wh"]), str(e["site"]), str(e["kind"])))
    return rows


def _top_events(sweep: Sweep, top: int) -> list[Payload]:
    ranked = sorted(sweep.events, key=lambda e: (-e["bucket"]["ws"], e["clipped"][0], e["code"]))
    return [
        {
            "source": e["source"],
            "code": e["code"],
            "site": e["site"],
            "asset": e["asset"],
            "kind": e["kind"],
            "cause": e["cause"],
            "record_cause": e["record_cause"],
            "planned": e["planned"],
            "open": e["open"],
            "clipped_from": format_instant(e["clipped"][0]),
            "clipped_to": format_instant(e["clipped"][1]),
            "duration_seconds": int((e["clipped"][1] - e["clipped"][0]).total_seconds()),
            "rated_w": e["rated_w"],
            "limit_w": e["limit_w"],
            "gross_lost_wh": _wh(e["gross_ws"]),
            "attributed_lost_wh": _wh(e["bucket"]["ws"]),
            "overlap_removed_wh": _wh(e["gross_ws"] - e["bucket"]["ws"]),
            "attributed_seconds": e["bucket"]["seconds"],
        }
        for e in ranked[:top]
    ]


def availability_loss_report(
    store: Store,
    *,
    start_text: str,
    end_text: str,
    site_code: str | None = None,
    max_loss_bp: int | None = None,
    top: int = 10,
) -> Payload:
    sweep = run_sweep(
        store,
        start_text=start_text,
        end_text=end_text,
        site_code=site_code,
        max_loss_bp=max_loss_bp,
        top=top,
    )
    total: dict[str, int] = defaultdict(int)
    for bucket in sweep.by_site.values():
        for key in ("ws", "planned_ws", "gross_ws"):
            total[key] += bucket[key]
    potential_ws = sum(s["potential_ws"] for s in sweep.sites.values())
    site_rows = _site_payloads(sweep, max_loss_bp)
    rollup: Payload = {
        "site_count": len(sweep.sites),
        "assets": sum(len(s["assets"]) for s in sweep.sites.values()),
        "rated_w": sum(s["rated_w"] for s in sweep.sites.values()),
        "events": sum(sweep.by_cause[n]["events"] for n in CATEGORIES),
        "outage_events": sum(1 for e in sweep.events if e["source"] == "outage"),
        "curtailment_events": sum(1 for e in sweep.events if e["source"] == "curtailment"),
        "open_outages": sum(sweep.by_cause[n]["open_events"] for n in CATEGORIES),
        "excluded_outages": sweep.excluded_outages,
        "cancelled_curtailments": sweep.cancelled_curtailments,
        **_scope(total["ws"], total["planned_ws"], total["gross_ws"], potential_ws),
        **{key: sum(sweep.context[c][key] for c in sweep.sites) for key in CONTEXT_KEYS},
    }
    sites_over = [str(e["site"]) for e in site_rows if e["over_max_loss"]]
    fleet_over = (
        max_loss_bp is not None
        and rollup["loss_bp"] is not None
        and rollup["loss_bp"] > max_loss_bp
    )
    return {
        "from": format_instant(sweep.start),
        "to": format_instant(sweep.end),
        "site": site_code,
        "window_seconds": sweep.window_seconds,
        "estimate": True,
        "max_loss_bp": max_loss_bp,
        "attention_required": fleet_over or bool(sites_over),
        "sites_over_max_loss": sites_over,
        "rollup": rollup,
        "by_cause": _cause_payloads(sweep, potential_ws, total["ws"]),
        "by_site": site_rows,
        "by_kind": _kind_payloads(sweep),
        "by_site_kind": _site_kind_payloads(sweep),
        "top_events": _top_events(sweep, top),
    }
