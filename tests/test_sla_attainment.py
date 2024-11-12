"""SLA attainment report (``contract sla``).

Contracts carry no SLA terms, so attainment joins the commitments at
each contract's site: availability guarantees (guaranteed percent,
LD rate/cap) and complaint response deadlines (ack 2 days, resolve
7/14/30 by severity). This deepens ``guarantee report`` (active
guarantees as of a day) and ``complaint sla`` (open complaints
only): a whole half-open window per contract and per site, settled
guarantees and closed complaints included, credits priced, exit 1
on any breach.

Most tests share one register built through the CLI (the report is
read-only, so sharing is safe): a hand-designed January-April
dataset plus generated May/June complaints and outages. An oracle
recomputes the whole payload from the dataset tables, so
window/site sweeps assert full-payload equality, while focused
tests pin literal values, exit codes, error codes and text
rendering. Mutation flows (settling, acknowledging, activating,
adding an outage) use fresh seeded registers.
"""

from __future__ import annotations

import contextlib
import io
import json
import random
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pytest

from solvara.cli import main
from tests.conftest import Runner, err_status, ok

UTC = timezone.utc

# site -> [(asset, rated_w, installed)] ; planned assets (turbines
# carrying receptors, PV-03) are outside the installed base.
ASSETS: dict[str, list[tuple[str, int, bool]]] = {
    "SITE-01": [("PV-01", 500_000, True), ("BAT-01", 250_000, True), ("T-01", 3_000_000, False)],
    "SITE-02": [("PV-02", 1_000_000, True), ("T-02", 3_000_000, False)],
    "SITE-03": [("PV-03", 400_000, False), ("T-03", 3_000_000, False)],
    "SITE-04": [],
}
ASSET_SITE = {asset: site for site, rows in ASSETS.items() for asset, _w, _i in rows}

# (code, site, counterparty, kind, status, starts, ends, cycle, fee_cents)
Contract = tuple[str, str, str, str, str, str, str, str, int]
CONTRACTS: list[Contract] = [
    (
        "PPA-01",
        "SITE-01",
        "BuyerA",
        "ppa",
        "active",
        "2026-01-01",
        "2026-07-01",
        "monthly",
        100_000,
    ),
    (
        "SVC-01",
        "SITE-01",
        "OmCo",
        "service",
        "active",
        "2026-02-01",
        "2026-05-01",
        "quarterly",
        300_000,
    ),
    ("PPA-02", "SITE-02", "BuyerB", "ppa", "active", "2026-01-15", "2026-04-15", "monthly", 50_000),
    (
        "OLD-02",
        "SITE-02",
        "LeaseCo",
        "lease",
        "expired",
        "2025-06-01",
        "2026-02-15",
        "annual",
        600_000,
    ),
    (
        "SVC-03",
        "SITE-03",
        "OmCo",
        "service",
        "suspended",
        "2026-01-01",
        "2026-06-01",
        "annual",
        1_200_000,
    ),
    (
        "DRAFT-01",
        "SITE-01",
        "BuyerA",
        "offtake",
        "draft",
        "2026-01-01",
        "2026-12-01",
        "monthly",
        10_000,
    ),
    (
        "TERM-02",
        "SITE-02",
        "BuyerB",
        "offtake",
        "terminated",
        "2026-01-01",
        "2026-12-01",
        "monthly",
        10_000,
    ),
    ("FUT-04", "SITE-04", "BuyerC", "ppa", "active", "2026-09-01", "2027-03-01", "monthly", 25_000),
]

# (code, site, contractor, status, start, end, guaranteed_bp, rate_cents, cap_cents)
Guarantee = tuple[str, str, str, str, str, str, int, int, int | None]
GUARANTEES: list[Guarantee] = [
    ("GUA-01", "SITE-01", "CON-01", "active", "2026-02-01", "2026-03-01", 9500, 200, None),
    ("GUA-02", "SITE-01", "CON-02", "settled", "2026-01-01", "2026-02-01", 9800, 100, 5_000),
    ("GUA-03", "SITE-02", "CON-01", "active", "2026-01-01", "2026-04-01", 9900, 300, 20_000),
    ("GUA-04", "SITE-03", "CON-01", "active", "2026-02-01", "2026-03-01", 9500, 200, None),
    ("GUA-05", "SITE-02", "CON-02", "draft", "2026-02-01", "2026-03-01", 9500, 200, None),
    ("GUA-06", "SITE-01", "CON-02", "void", "2026-02-01", "2026-03-01", 9500, 200, None),
    ("GUA-07", "SITE-02", "CON-02", "active", "2026-04-01", "2026-05-01", 9000, 50, None),
    ("GUA-08", "SITE-01", "CON-01", "active", "2026-05-01", "2026-07-01", 9600, 150, 40_000),
]
# Settled LD for GUA-02, filled by the oracle arithmetic in tests:
# January measured 9892bp against 9800 guaranteed, so no shortfall.
SETTLED_LD = {"GUA-02": 0}

# (code, asset, starts_at, ends_at or None for open, planned)
Outage = tuple[str, str, str, str | None, bool]
OUTAGES: list[Outage] = [
    ("OUT-01", "PV-01", "2026-02-02T00:00:00Z", "2026-02-03T00:00:00Z", False),
    ("OUT-02", "PV-01", "2026-02-02T12:00:00Z", "2026-02-03T12:00:00Z", False),
    ("OUT-03", "BAT-01", "2026-02-10T00:00:00Z", "2026-02-12T00:00:00Z", False),
    ("OUT-04", "PV-01", "2026-02-05T00:00:00Z", "2026-02-06T00:00:00Z", True),
    ("OUT-05", "PV-02", "2026-01-20T00:00:00Z", "2026-01-21T00:00:00Z", False),
    ("OUT-06", "PV-02", "2026-02-20T00:00:00Z", "2026-03-02T00:00:00Z", False),
    ("OUT-07", "PV-02", "2026-04-10T00:00:00Z", "2026-04-11T00:00:00Z", False),
    ("OUT-08", "BAT-01", "2026-01-05T00:00:00Z", "2026-01-06T00:00:00Z", False),
    ("OUT-09", "PV-01", "2026-03-15T00:00:00Z", "2026-03-16T00:00:00Z", False),
    ("OUT-10", "PV-02", "2026-03-20T00:00:00Z", "2026-03-25T00:00:00Z", False),
]

# (code, site, received, severity, ack_on, resolve_on, status)
Complaint = tuple[str, str, str, str, str | None, str | None, str]
COMPLAINTS: list[Complaint] = [
    ("CMP-01", "SITE-01", "2026-02-02", "critical", "2026-02-03", "2026-02-08", "closed"),
    ("CMP-02", "SITE-01", "2026-02-02", "major", "2026-02-06", "2026-02-20", "closed"),
    ("CMP-03", "SITE-01", "2026-02-25", "minor", None, None, "received"),
    ("CMP-04", "SITE-02", "2026-01-20", "critical", "2026-01-22", "2026-01-26", "closed"),
    ("CMP-05", "SITE-02", "2026-02-10", "minor", None, None, "rejected"),
    ("CMP-06", "SITE-03", "2026-02-05", "major", "2026-02-07", None, "investigating"),
    ("CMP-07", "SITE-01", "2026-03-10", "minor", "2026-03-11", "2026-04-05", "closed"),
    ("CMP-08", "SITE-02", "2026-04-12", "critical", "2026-04-20", None, "investigating"),
    ("CMP-09", "SITE-01", "2026-01-10", "major", "2026-01-12", "2026-01-30", "closed"),
    ("CMP-10", "SITE-03", "2026-02-27", "critical", "2026-03-02", None, "investigating"),
]
RESOLVE_DAYS = {"critical": 7, "major": 14, "minor": 30}


def _generated() -> tuple[list[Outage], list[Complaint]]:
    """Deterministic May/June outages and complaints at SITE-01/02."""
    rng = random.Random(20260225)
    outages: list[Outage] = []
    for index in range(18):
        asset = rng.choice(("PV-01", "BAT-01", "PV-02"))
        start = datetime(2026, 5, 1, tzinfo=UTC) + timedelta(
            days=rng.randint(0, 55), hours=rng.choice((0, 6, 12))
        )
        end = start + timedelta(hours=rng.choice((4, 12, 24, 49, 96)))
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        outages.append(
            (f"GEN-O{index:02d}", asset, start.strftime(fmt), end.strftime(fmt), index % 5 == 4)
        )
    outages.append(("GEN-OPEN", "BAT-01", "2026-06-20T00:00:00Z", None, False))
    complaints: list[Complaint] = []
    for index in range(24):
        site = rng.choice(("SITE-01", "SITE-01", "SITE-02"))
        received = date(2026, 5, 1) + timedelta(days=rng.randint(0, 55))
        severity = rng.choice(("minor", "major", "critical"))
        ack_delay = rng.choice((None, 0, 1, 2, 3, 6))
        ack = received + timedelta(days=ack_delay) if ack_delay is not None else None
        resolve = None
        status = "received"
        if ack is not None:
            status = "investigating"
            if rng.random() < 0.7:
                resolve = ack + timedelta(days=rng.randint(1, 35))
                status = "closed"
        complaints.append(
            (
                f"GEN-C{index:02d}",
                site,
                received.isoformat(),
                severity,
                ack.isoformat() if ack else None,
                resolve.isoformat() if resolve else None,
                status,
            )
        )
    return outages, complaints


GEN_OUTAGES, GEN_COMPLAINTS = _generated()
ALL_OUTAGES = OUTAGES + GEN_OUTAGES
ALL_COMPLAINTS = COMPLAINTS + GEN_COMPLAINTS


def _day(text: str) -> date:
    return date.fromisoformat(text)


def _ratio_bp(numerator: int, denominator: int) -> int | None:
    if denominator == 0:
        return None
    quotient, remainder = divmod(abs(numerator) * 10_000, denominator)
    if remainder * 2 >= denominator:
        quotient += 1
    return quotient if numerator >= 0 else -quotient


def _mean(values: list[int]) -> int | None:
    if not values:
        return None
    quotient, remainder = divmod(sum(values), len(values))
    return quotient + (1 if remainder * 2 >= len(values) else 0)


def _format_bp(bp: int | None) -> str:
    if bp is None:
        return "n/a"
    return f"{bp // 100}.{bp % 100:02d}%"


def _format_cents(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


Interval = tuple[date, date]


def _intersect(a: Interval, b: Interval) -> Interval | None:
    start, end = max(a[0], b[0]), min(a[1], b[1])
    return (start, end) if start < end else None


def _merge(intervals: list[Interval]) -> list[Interval]:
    merged: list[Interval] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _union_seconds(spans: list[tuple[datetime, datetime]]) -> int:
    merged: list[tuple[datetime, datetime]] = []
    for start, end in sorted(spans):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return sum(int((end - start).total_seconds()) for start, end in merged)


def _measure(site: str, intervals: list[Interval]) -> dict:  # type: ignore[type-arg]
    assets = [(a, w) for a, w, installed in ASSETS[site] if installed]
    total_rated = sum(w for _a, w in assets)
    days = sum((end - start).days for start, end in intervals)
    result: dict = {  # type: ignore[type-arg]
        "measured_days": days,
        "measured_from": min(s for s, _e in intervals).isoformat(),
        "measured_to": max(e for _s, e in intervals).isoformat(),
        "installed_rated_w": total_rated,
        "asset_count": len(assets),
        "unplanned_outage_seconds": 0,
        "planned_outage_seconds": 0,
        "measured_bp": None,
        "capacity_missing": total_rated <= 0,
    }
    if total_rated <= 0:
        return result
    spans = [
        (datetime.combine(s, time.min, tzinfo=UTC), datetime.combine(e, time.min, tzinfo=UTC))
        for s, e in intervals
    ]
    weighted_down = 0
    for asset, rated in assets:
        for planned in (False, True):
            clipped: list[tuple[datetime, datetime]] = []
            for _code, outage_asset, starts, ends, is_planned in ALL_OUTAGES:
                if outage_asset != asset or is_planned != planned:
                    continue
                start = datetime.strptime(starts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
                end = (
                    datetime.strptime(ends, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
                    if ends
                    else spans[-1][1]
                )
                clipped += [
                    (max(start, lo), min(end, hi))
                    for lo, hi in spans
                    if max(start, lo) < min(end, hi)
                ]
            down = _union_seconds(clipped)
            key = "planned_outage_seconds" if planned else "unplanned_outage_seconds"
            result[key] += down
            if not planned:
                weighted_down += rated * down
    denominator = total_rated * days * 86_400
    result["measured_bp"] = _ratio_bp(denominator - weighted_down, denominator)
    return result


def _guarantee_entry(guarantee: Guarantee, intervals: list[Interval], shared: bool) -> dict:  # type: ignore[type-arg]
    code, site, contractor, status, start, end, guaranteed, rate, cap = guarantee
    merged = _merge(intervals)
    measured = _measure(site, merged)
    measured_bp = measured["measured_bp"]
    shortfall = max(0, guaranteed - measured_bp) if measured_bp is not None else None
    uncapped = shortfall * rate if shortfall is not None else None
    credit = min(uncapped, cap) if uncapped is not None and cap is not None else (uncapped or 0)
    return {
        "guarantee": code,
        "contractor": contractor,
        "status": status,
        "period_start": start,
        "period_end": end,
        **measured,
        "measured_percent": _format_bp(measured_bp),
        "guaranteed_bp": guaranteed,
        "guaranteed_percent": _format_bp(guaranteed),
        "shortfall_bp": shortfall,
        "breach": bool(shortfall),
        "partial_period": merged != [(_day(start), _day(end))],
        "shared": shared,
        "ld_rate_cents_per_bp": rate,
        "ld_cap_cents": cap,
        "credit_uncapped_cents": uncapped,
        "credit_cents": credit,
        "credit_usd": _format_cents(credit),
        "credit_capped": bool(cap is not None and uncapped is not None and credit < uncapped),
        "settled_ld_cents": SETTLED_LD.get(code) if status == "settled" else None,
    }


def _response(rows: list[Complaint], window_end: date) -> tuple[dict, list[dict]]:  # type: ignore[type-arg]
    summary: dict = {  # type: ignore[type-arg]
        "complaints": len(rows),
        "rejected_complaints": sum(1 for r in rows if r[6] == "rejected"),
        "open_complaints": sum(
            1 for r in rows if r[6] in ("received", "acknowledged", "investigating")
        ),
    }
    breaches: list[dict] = []  # type: ignore[type-arg]
    for kind, due_days, done_index in (("ack", 2, 4), ("resolve", None, 5)):
        evaluated = on_time = pending = 0
        durations: list[int] = []
        worst_late = 0
        for row in rows:
            if row[6] == "rejected":
                continue
            received = _day(row[2])
            due = received + timedelta(days=due_days or RESOLVE_DAYS[row[3]])
            done_text = row[done_index]
            done = _day(done_text) if done_text else None
            inside = done if done is not None and done < window_end else None
            if inside is not None:
                durations.append((inside - received).days)
            if inside is None and due >= window_end:
                pending += 1
                continue
            evaluated += 1
            if inside is not None and inside <= due:
                on_time += 1
                continue
            days_late = (inside - due).days if inside is not None else (window_end - due).days
            worst_late = max(worst_late, days_late)
            breaches.append(
                {
                    "type": kind,
                    "complaint": row[0],
                    "site": row[1],
                    "severity": row[3],
                    "received_on": row[2],
                    "due_on": due.isoformat(),
                    "actual_on": done_text if inside is not None else None,
                    "days_late": days_late,
                }
            )
        summary.update(
            {
                f"{kind}_evaluated": evaluated,
                f"{kind}_on_time": on_time,
                f"{kind}_breaches": evaluated - on_time,
                f"{kind}_pending": pending,
                f"{kind}_attainment_bp": _ratio_bp(on_time, evaluated),
                f"mean_days_to_{kind}": _mean(durations),
                f"max_{kind}_days_late": worst_late,
            }
        )
    summary["response_breaches"] = summary["ack_breaches"] + summary["resolve_breaches"]
    return summary, breaches


def oracle(from_on: str, to_on: str, site: str | None = None) -> dict:  # type: ignore[type-arg]
    """Recompute the expected payload from the dataset tables."""
    start, end = _day(from_on), _day(to_on)
    window: Interval = (start, end)
    excluded = {"draft": 0, "terminated": 0}
    scoped: list[tuple[Contract, Interval]] = []
    for contract in sorted(CONTRACTS, key=lambda c: (c[1], c[0])):
        if site is not None and contract[1] != site:
            continue
        overlap = _intersect(window, (_day(contract[5]), _day(contract[6])))
        if overlap is None:
            continue
        if contract[4] in ("active", "suspended", "expired"):
            scoped.append((contract, overlap))
        else:
            excluded[contract[4]] += 1
    guarantee_contracts: dict[str, list[tuple[Contract, Interval]]] = {}
    for guarantee in GUARANTEES:
        if guarantee[3] not in ("active", "settled"):
            continue
        hits = [
            (contract, hit)
            for contract, overlap in scoped
            if contract[1] == guarantee[1]
            and (hit := _intersect(overlap, (_day(guarantee[4]), _day(guarantee[5])))) is not None
        ]
        if hits:
            guarantee_contracts[guarantee[0]] = hits
    live_guarantees = [
        g for g in sorted(GUARANTEES, key=lambda g: (g[1], g[0])) if g[0] in guarantee_contracts
    ]
    complaint_contracts: dict[str, list[str]] = {}
    for complaint in ALL_COMPLAINTS:
        received = _day(complaint[2])
        if not start <= received < end:
            continue
        codes = [
            contract[0]
            for contract, overlap in scoped
            if contract[1] == complaint[1] and overlap[0] <= received < overlap[1]
        ]
        if codes:
            complaint_contracts[complaint[0]] = codes
    live_complaints = [
        c
        for c in sorted(ALL_COMPLAINTS, key=lambda c: (c[1], c[2], c[0]))
        if c[0] in complaint_contracts
    ]
    deduped = {
        g[0]: _guarantee_entry(
            g,
            [hit for _c, hit in guarantee_contracts[g[0]]],
            len(guarantee_contracts[g[0]]) > 1,
        )
        for g in live_guarantees
    }
    periods_per_year = {"monthly": 12, "quarterly": 4, "annual": 1}
    contract_entries: list[dict] = []  # type: ignore[type-arg]
    for contract, overlap in scoped:
        entries = [
            _guarantee_entry(g, [hit], len(guarantee_contracts[g[0]]) > 1)
            for g in live_guarantees
            for hit_contract, hit in guarantee_contracts[g[0]]
            if hit_contract[0] == contract[0]
        ]
        mine = [c for c in live_complaints if contract[0] in complaint_contracts[c[0]]]
        response, _b = _response(mine, end)
        credit = sum(e["credit_cents"] for e in entries)
        annualised = contract[8] * periods_per_year[contract[7]]
        contract_entries.append(
            {
                "contract": contract[0],
                "site": contract[1],
                "counterparty": contract[2],
                "kind": contract[3],
                "status": contract[4],
                "starts_on": contract[5],
                "ends_on": contract[6],
                "overlap_from": overlap[0].isoformat(),
                "overlap_to": overlap[1].isoformat(),
                "overlap_days": (overlap[1] - overlap[0]).days,
                "fixed_fee_cents": contract[8],
                "billing_cycle": contract[7],
                "annualised_fixed_fee_cents": annualised,
                "guarantees": entries,
                "guarantee_count": len(entries),
                "breached_guarantees": sum(1 for e in entries if e["breach"]),
                "unmeasurable_guarantees": sum(1 for e in entries if e["capacity_missing"]),
                "worst_shortfall_bp": max(
                    (e["shortfall_bp"] for e in entries if e["shortfall_bp"] is not None),
                    default=None,
                ),
                "credit_exposure_cents": credit,
                "credit_exposure_usd": _format_cents(credit),
                "credit_share_of_annualised_bp": _ratio_bp(credit, annualised),
                "response": response,
                "compliant": not any(e["breach"] for e in entries)
                and response["response_breaches"] == 0,
            }
        )
    fleet_response, response_breaches = _response(live_complaints, end)
    for breach in response_breaches:
        breach["contracts"] = complaint_contracts[breach["complaint"]]
    availability_breaches = [
        {
            "type": "availability",
            "guarantee": e["guarantee"],
            "site": g[1],
            "contractor": e["contractor"],
            "contracts": [c[0] for c, _h in guarantee_contracts[g[0]]],
            "guaranteed_bp": e["guaranteed_bp"],
            "measured_bp": e["measured_bp"],
            "shortfall_bp": e["shortfall_bp"],
            "credit_cents": e["credit_cents"],
            "measured_from": e["measured_from"],
            "measured_to": e["measured_to"],
            "partial_period": e["partial_period"],
        }
        for g in live_guarantees
        if (e := deduped[g[0]])["breach"]
    ]
    availability_breaches.sort(key=lambda b: (-b["credit_cents"], b["guarantee"]))
    response_breaches.sort(key=lambda b: (-b["days_late"], b["complaint"], b["type"]))
    sites: list[dict] = []  # type: ignore[type-arg]
    for site_code in sorted({c[1] for c, _o in scoped}):
        site_contracts = [c for c in contract_entries if c["site"] == site_code]
        site_guarantees = [deduped[g[0]] for g in live_guarantees if g[1] == site_code]
        response, _b = _response([c for c in live_complaints if c[1] == site_code], end)
        credit = sum(e["credit_cents"] for e in site_guarantees)
        sites.append(
            {
                "site": site_code,
                "contracts": len(site_contracts),
                "breached_contracts": sum(1 for c in site_contracts if not c["compliant"]),
                "guarantees": len(site_guarantees),
                "breached_guarantees": sum(1 for e in site_guarantees if e["breach"]),
                "unmeasurable_guarantees": sum(1 for e in site_guarantees if e["capacity_missing"]),
                "worst_shortfall_bp": max(
                    (e["shortfall_bp"] for e in site_guarantees if e["shortfall_bp"] is not None),
                    default=None,
                ),
                "credit_exposure_cents": credit,
                "credit_exposure_usd": _format_cents(credit),
                "response": response,
                "compliant": not any(e["breach"] for e in site_guarantees)
                and response["response_breaches"] == 0,
            }
        )
    credit_total = sum(e["credit_cents"] for e in deduped.values())
    breaches = availability_breaches + response_breaches
    return {
        "from": from_on,
        "to": to_on,
        "window_days": (end - start).days,
        "site": site,
        "compliant": not breaches,
        "breach_count": len(breaches),
        "availability_breach_count": len(availability_breaches),
        "response_breach_count": len(response_breaches),
        "contracts_in_scope": len(contract_entries),
        "contracts_excluded": excluded,
        "breached_contracts": sum(1 for c in contract_entries if not c["compliant"]),
        "guarantees_evaluated": len(deduped),
        "breached_guarantees": sum(1 for e in deduped.values() if e["breach"]),
        "unmeasurable_guarantees": sum(1 for e in deduped.values() if e["capacity_missing"]),
        "partial_guarantees": sum(1 for e in deduped.values() if e["partial_period"]),
        "shared_guarantees": sum(1 for e in deduped.values() if e["shared"]),
        "settled_guarantees": sum(1 for g in live_guarantees if g[3] == "settled"),
        "settled_ld_cents": sum(
            SETTLED_LD.get(g[0], 0) for g in live_guarantees if g[3] == "settled"
        ),
        "credit_exposure_cents": credit_total,
        "credit_exposure_usd": _format_cents(credit_total),
        "response": fleet_response,
        "contracts": contract_entries,
        "sites": sites,
        "breaches": breaches,
    }


class Shared:
    """One CLI-built register; SLA calls against it are reads."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def __call__(
        self, *argv: str, actor: str = "ops.lead", as_json: bool = True
    ) -> tuple[int, object, str]:
        args = ["--db", str(self.db_path), "--actor", actor]
        if as_json:
            args.append("--json")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = main([*args, *argv])
        text = out.getvalue() if status == 0 or out.getvalue() else err.getvalue()
        payload: object = json.loads(text) if as_json and text.strip() else None
        return status, payload, out.getvalue() + err.getvalue()

    def must(self, *argv: str, actor: str = "ops.lead") -> dict:  # type: ignore[type-arg]
        status, payload, text = self(*argv, actor=actor)
        assert status == 0, (argv, text)
        return payload  # type: ignore[return-value]

    def sla(self, from_on: str, to_on: str, site: str | None = None) -> tuple[int, dict]:  # type: ignore[type-arg]
        argv = ["contract", "sla", "--from", from_on, "--to", to_on]
        if site:
            argv += ["--site", site]
        status, payload, text = self(*argv)
        assert isinstance(payload, dict) and "contract_sla" in payload, text
        return status, payload["contract_sla"]


def _usd(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def _build(shared: Shared) -> None:
    for site, kind in (
        ("SITE-01", "hybrid"),
        ("SITE-02", "hybrid"),
        ("SITE-03", "hybrid"),
        ("SITE-04", "solar"),
    ):
        shared.must("site", "add", site, "--name", site, "--kind", kind, "--grid-limit-kw", "5000")
    asset_kinds = {"PV": "solar_array", "BAT": "battery", "T": "wind_turbine"}
    for site, rows in ASSETS.items():
        for asset, rated_w, installed in rows:
            kind = asset_kinds[asset.split("-")[0]]
            argv = [
                "asset",
                "add",
                asset,
                "--site",
                site,
                "--kind",
                kind,
                "--name",
                asset,
                "--rated-kw",
                str(rated_w // 1000),
            ]
            if kind == "battery":
                argv += ["--capacity-kwh", "1000"]
            shared.must(*argv)
            if installed:
                shared.must("asset", "status", asset, "installed")
                shared.must("asset", "status", asset, "operating")
    for site in ("SITE-01", "SITE-02", "SITE-03"):
        shared.must("site", "status", site, "commissioning")
        if site != "SITE-03":  # no operating assets: stays commissioning
            shared.must("site", "status", site, "operating")
        shared.must(
            "receptor",
            "add",
            f"REC-{site[-2:]}",
            "--site",
            site,
            "--turbine",
            f"T-{site[-2:]}",
            "--kind",
            "dwelling",
            "--name",
            "Cottage",
            "--distance-m",
            "620",
            "--bearing-deg",
            "45.0",
        )
    for code in ("CON-01", "CON-02"):
        shared.must("contractor", "add", code, "--name", code, "--kind", "om_provider")
    for contract in CONTRACTS:
        code, site, counterparty, kind, status, starts, ends, cycle, fee = contract
        shared.must(
            "contract",
            "add",
            code,
            "--site",
            site,
            "--counterparty",
            counterparty,
            "--kind",
            kind,
            "--starts-on",
            starts,
            "--ends-on",
            ends,
            "--billing-cycle",
            cycle,
            "--fixed-fee-usd",
            _usd(fee),
        )
        if status != "draft":
            shared.must("contract", "status", code, "active")
        if status in ("suspended", "expired", "terminated"):
            shared.must("contract", "status", code, status)
    for guarantee in GUARANTEES:
        code, site, contractor, status, start, end, guaranteed, rate, cap = guarantee
        argv = [
            "guarantee",
            "add",
            code,
            "--site",
            site,
            "--contractor",
            contractor,
            "--period-start",
            start,
            "--period-end",
            end,
            "--guaranteed-percent",
            _usd(guaranteed),
            "--ld-rate-usd-per-bp",
            _usd(rate),
        ]
        if cap is not None:
            argv += ["--ld-cap-usd", _usd(cap)]
        shared.must(*argv, actor="creator")
        if status != "draft":
            shared.must("guarantee", "activate", code, actor="creator")
        if status == "void":
            shared.must("guarantee", "void", code, actor="creator")
        if status == "settled":
            shared.must("guarantee", "measure", code, "--as-of", end, actor="measurer")
            shared.must("guarantee", "settle", code, "--on", end, actor="settler")
    for code, asset, starts, ends, planned in ALL_OUTAGES:
        argv = ["outage", "add", code, "--asset", asset, "--starts-at", starts]
        if ends:
            argv += ["--ends-at", ends]
        if planned:
            argv.append("--planned")
        shared.must(*argv)
    for complaint in ALL_COMPLAINTS:
        code, site, received, severity, ack, resolve, status = complaint
        shared.must(
            "complaint",
            "add",
            code,
            "--receptor",
            f"REC-{site[-2:]}",
            "--received-on",
            received,
            "--complainant",
            "Ann",
            "--channel",
            "email",
            "--category",
            "noise",
            "--severity",
            severity,
            "--description",
            "Loud",
        )
        if status == "rejected":
            shared.must(
                "complaint",
                "status",
                code,
                "rejected",
                "--on",
                received,
                "--findings",
                "NotOurTurbine",
                actor="env.lead",
            )
            continue
        if ack is None:
            continue
        shared.must("complaint", "status", code, "acknowledged", "--on", ack)
        shared.must("complaint", "status", code, "investigating", "--on", ack, actor="env.lead")
        if resolve is not None:
            shared.must(
                "complaint",
                "status",
                code,
                "resolved",
                "--on",
                resolve,
                "--findings",
                "BarrierAgreed",
            )
            shared.must("complaint", "status", code, "closed", "--on", resolve, actor="env.lead")


@pytest.fixture(scope="module")
def shared(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Shared]:
    register = Shared(tmp_path_factory.mktemp("sla") / "solvara.db")
    _build(register)
    yield register


def _contract(report: dict, code: str) -> dict:  # type: ignore[type-arg]
    return next(c for c in report["contracts"] if c["contract"] == code)


def _guarantee(contract: dict, code: str) -> dict:  # type: ignore[type-arg]
    return next(g for g in contract["guarantees"] if g["guarantee"] == code)


WINDOWS = [
    ("2026-01-01", "2026-02-01"),
    ("2026-02-01", "2026-03-01"),
    ("2026-03-01", "2026-04-01"),
    ("2026-04-01", "2026-05-01"),
    ("2026-05-01", "2026-06-01"),
    ("2026-06-01", "2026-07-01"),
    ("2026-01-01", "2026-07-01"),
    ("2026-01-15", "2026-02-15"),
    ("2026-02-10", "2026-03-20"),
    ("2026-02-01", "2026-02-02"),
    ("2026-07-01", "2026-08-01"),
    ("2025-06-01", "2025-07-01"),
    ("2026-09-01", "2026-10-01"),
]


@pytest.mark.parametrize(("from_on", "to_on"), WINDOWS)
def test_oracle_full_payload_fleet(shared: Shared, from_on: str, to_on: str) -> None:
    status, report = shared.sla(from_on, to_on)
    expected = oracle(from_on, to_on)
    assert report == expected
    assert status == (0 if expected["compliant"] else 1)


@pytest.mark.parametrize("site", ["SITE-01", "SITE-02", "SITE-03", "SITE-04"])
@pytest.mark.parametrize(("from_on", "to_on"), WINDOWS[:8])
def test_oracle_full_payload_by_site(shared: Shared, site: str, from_on: str, to_on: str) -> None:
    status, report = shared.sla(from_on, to_on, site)
    expected = oracle(from_on, to_on, site)
    assert report == expected
    assert status == (0 if expected["compliant"] else 1)
    assert report["site"] == site
    assert all(c["site"] == site for c in report["contracts"])


def test_february_literals(shared: Shared) -> None:
    status, report = shared.sla("2026-02-01", "2026-03-01")
    assert status == 1
    assert report["window_days"] == 28
    assert report["contracts_in_scope"] == 5
    assert report["contracts_excluded"] == {"draft": 1, "terminated": 1}
    assert [c["contract"] for c in report["contracts"]] == [
        "PPA-01",
        "SVC-01",
        "OLD-02",
        "PPA-02",
        "SVC-03",
    ]
    assert report["guarantees_evaluated"] == 3  # draft/void guarantees excluded
    assert report["settled_guarantees"] == 0
    assert report["unmeasurable_guarantees"] == 1
    assert report["shared_guarantees"] == 2
    # GUA-01 February: PV-01 union outage 36h (overlaps counted once),
    # BAT-01 48h, planned 24h reported but not charged.
    # Weighted down = 500*36 + 250*48 = 30000 kW-h of 750*672 = 504000.
    gua01 = _guarantee(_contract(report, "PPA-01"), "GUA-01")
    assert gua01["measured_bp"] == 9405
    assert gua01["measured_percent"] == "94.05%"
    assert gua01["guaranteed_percent"] == "95.00%"
    assert gua01["shortfall_bp"] == 95
    assert gua01["breach"] is True
    assert gua01["partial_period"] is False
    assert gua01["shared"] is True
    assert gua01["unplanned_outage_seconds"] == (36 + 48) * 3600
    assert gua01["planned_outage_seconds"] == 24 * 3600
    assert gua01["installed_rated_w"] == 750_000
    assert gua01["asset_count"] == 2
    assert gua01["credit_cents"] == 95 * 200
    assert gua01["credit_usd"] == "190.00"
    assert gua01["credit_capped"] is False
    # The same guarantee is attributed to SVC-01 identically in
    # February (both contracts cover the whole guarantee period)...
    svc_gua01 = _guarantee(_contract(report, "SVC-01"), "GUA-01")
    assert svc_gua01 == gua01
    # ...but the fleet credit counts it once.
    site01 = next(s for s in report["sites"] if s["site"] == "SITE-01")
    assert site01["credit_exposure_cents"] == 95 * 200
    assert site01["contracts"] == 2
    assert site01["guarantees"] == 1
    # GUA-03 at SITE-02 measured over February slice of Jan-Apr period:
    # PV-02 down Feb 20 - Mar 1 = 9 of 28 days, measured 6786bp,
    # shortfall 3114bp, uncapped 3114*300 capped at 20000.
    gua03 = _guarantee(_contract(report, "PPA-02"), "GUA-03")
    assert gua03["measured_days"] == 28
    assert gua03["partial_period"] is True
    assert gua03["measured_bp"] == 6786
    assert gua03["shortfall_bp"] == 3114
    assert gua03["credit_uncapped_cents"] == 3114 * 300
    assert gua03["credit_cents"] == 20_000
    assert gua03["credit_capped"] is True
    # OLD-02 ends Feb 15, so its slice of GUA-03 is Feb 1-15 with no
    # outage: measured 100%, no breach, different from PPA-02's slice.
    old_gua03 = _guarantee(_contract(report, "OLD-02"), "GUA-03")
    assert old_gua03["measured_days"] == 14
    assert old_gua03["measured_bp"] == 10_000
    assert old_gua03["breach"] is False
    assert _contract(report, "OLD-02")["overlap_days"] == 14
    assert _contract(report, "OLD-02")["compliant"] is True
    assert report["credit_exposure_cents"] == 95 * 200 + 20_000
    assert report["availability_breach_count"] == 2
    assert report["breaches"][0]["guarantee"] == "GUA-03"  # biggest credit first
    assert report["breaches"][0]["contracts"] == ["OLD-02", "PPA-02"]
    assert report["breaches"][1]["guarantee"] == "GUA-01"
    assert report["breaches"][1]["contracts"] == ["PPA-01", "SVC-01"]


def test_february_response_literals(shared: Shared) -> None:
    _status, report = shared.sla("2026-02-01", "2026-03-01")
    response = report["response"]
    # February complaints: CMP-01,02,03 (S1), CMP-05 rejected (S2),
    # CMP-06,10 (S3). CMP-10 ack due Mar 1 is pending at window end.
    assert response["complaints"] == 6
    assert response["rejected_complaints"] == 1
    assert response["open_complaints"] == 3
    assert response["ack_evaluated"] == 4
    assert response["ack_on_time"] == 2
    assert response["ack_breaches"] == 2
    assert response["ack_pending"] == 1
    assert response["ack_attainment_bp"] == 5000
    assert response["resolve_evaluated"] == 3
    assert response["resolve_on_time"] == 1
    assert response["resolve_breaches"] == 2
    assert response["resolve_pending"] == 2
    assert response["mean_days_to_ack"] == 2  # (1 + 4 + 2) / 3, half-up
    assert response["max_ack_days_late"] == 2
    assert response["max_resolve_days_late"] == 10  # CMP-06 due Feb 19, window ends Mar 1
    breaches = {
        (b["complaint"], b["type"]): b for b in report["breaches"] if b["type"] != "availability"
    }
    assert breaches[("CMP-02", "ack")]["days_late"] == 2
    assert breaches[("CMP-02", "ack")]["actual_on"] == "2026-02-06"
    assert breaches[("CMP-02", "ack")]["contracts"] == ["PPA-01", "SVC-01"]
    assert breaches[("CMP-02", "resolve")]["days_late"] == 4
    assert breaches[("CMP-03", "ack")]["actual_on"] is None
    assert breaches[("CMP-03", "ack")]["days_late"] == 2  # due Feb 27, window end Mar 1
    assert breaches[("CMP-06", "resolve")]["days_late"] == 10
    assert ("CMP-03", "resolve") not in breaches  # minor: due Mar 27, pending
    assert ("CMP-10", "ack") not in breaches  # due exactly at window end: pending
    assert ("CMP-05", "ack") not in breaches  # rejected excluded
    assert report["response_breach_count"] == 4
    assert report["breach_count"] == 6
    assert report["compliant"] is False


def test_january_settled_guarantee_reproduces_ld(shared: Shared) -> None:
    status, report = shared.sla("2026-01-01", "2026-02-01")
    assert status == 1  # CMP-09 resolve late and GUA-03 breach
    assert report["settled_guarantees"] == 1
    assert report["settled_ld_cents"] == 0
    gua02 = _guarantee(_contract(report, "PPA-01"), "GUA-02")
    # BAT-01 down 1 day: 1 - 250/(750*31) = 9892bp, above 9800.
    assert gua02["status"] == "settled"
    assert gua02["measured_bp"] == 9892
    assert gua02["shortfall_bp"] == 0
    assert gua02["credit_cents"] == gua02["settled_ld_cents"] == 0
    assert gua02["partial_period"] is False
    assert gua02["shared"] is False  # SVC-01 starts Feb 1, outside the period
    # SVC-01 has no January overlap, so it is not in scope at all.
    assert [c["contract"] for c in report["contracts"]] == [
        "PPA-01",
        "OLD-02",
        "PPA-02",
        "SVC-03",
    ]
    # CMP-04 (Jan 20) is shared by OLD-02 and PPA-02, on time both.
    ppa02 = _contract(report, "PPA-02")
    assert ppa02["response"]["complaints"] == 1
    assert ppa02["response"]["ack_on_time"] == 1
    assert ppa02["response"]["resolve_on_time"] == 1
    # But PPA-02 still breaches on GUA-03's January slice.
    assert ppa02["compliant"] is False
    gua03 = _guarantee(ppa02, "GUA-03")
    assert gua03["measured_days"] == 17  # Jan 15 - Feb 1
    assert gua03["measured_bp"] == 9412  # PV-02 down Jan 20-21: 16/17
    assert gua03["shortfall_bp"] == 488
    assert gua03["credit_cents"] == 20_000  # capped


def test_unmeasurable_site_is_flagged_not_breached(shared: Shared) -> None:
    status, report = shared.sla("2026-02-01", "2026-03-01", "SITE-03")
    assert status == 1  # CMP-06 resolve breach, not the guarantee
    assert report["availability_breach_count"] == 0
    assert report["unmeasurable_guarantees"] == 1
    gua04 = _guarantee(_contract(report, "SVC-03"), "GUA-04")
    assert gua04["capacity_missing"] is True
    assert gua04["measured_bp"] is None
    assert gua04["measured_percent"] == "n/a"
    assert gua04["shortfall_bp"] is None
    assert gua04["breach"] is False
    assert gua04["credit_cents"] == 0
    assert gua04["credit_uncapped_cents"] is None
    assert gua04["installed_rated_w"] == 0
    assert _contract(report, "SVC-03")["worst_shortfall_bp"] is None
    assert _contract(report, "SVC-03")["status"] == "suspended"
    assert report["sites"][0]["compliant"] is False


def test_compliant_windows_exit_zero(shared: Shared) -> None:
    # One February day at SITE-01: no outage yet, no complaints.
    status, report = shared.sla("2026-02-01", "2026-02-02", "SITE-01")
    assert status == 0
    assert report["compliant"] is True
    assert report["breach_count"] == 0
    assert report["breaches"] == []
    gua01 = _guarantee(_contract(report, "PPA-01"), "GUA-01")
    assert gua01["measured_bp"] == 10_000
    assert gua01["measured_days"] == 1
    assert gua01["partial_period"] is True
    # July: no in-scope contracts, draft/terminated counted excluded.
    status, report = shared.sla("2026-07-01", "2026-08-01")
    assert status == 0
    assert report["contracts_in_scope"] == 0
    assert report["contracts_excluded"] == {"draft": 1, "terminated": 1}
    assert report["contracts"] == []
    assert report["sites"] == []
    assert report["credit_exposure_cents"] == 0
    assert report["response"]["complaints"] == 0
    assert report["response"]["ack_attainment_bp"] is None
    # SITE-04 has a future contract only: empty but valid report.
    status, report = shared.sla("2026-02-01", "2026-03-01", "SITE-04")
    assert status == 0
    assert report["contracts_in_scope"] == 0
    assert report["contracts_excluded"] == {"draft": 0, "terminated": 0}
    # September brings FUT-04 into scope with no commitments at all.
    status, report = shared.sla("2026-09-01", "2026-10-01", "SITE-04")
    assert status == 0
    assert report["contracts_in_scope"] == 1
    fut = report["contracts"][0]
    assert fut["contract"] == "FUT-04"
    assert fut["guarantee_count"] == 0
    assert fut["worst_shortfall_bp"] is None
    assert fut["credit_share_of_annualised_bp"] == 0
    assert fut["compliant"] is True


def test_contract_credit_share_of_annualised_fee(shared: Shared) -> None:
    _status, report = shared.sla("2026-02-01", "2026-03-01")
    ppa01 = _contract(report, "PPA-01")
    assert ppa01["annualised_fixed_fee_cents"] == 100_000 * 12
    assert ppa01["credit_exposure_cents"] == 19_000
    assert ppa01["credit_share_of_annualised_bp"] == 158  # 19000/1200000
    svc01 = _contract(report, "SVC-01")
    assert svc01["annualised_fixed_fee_cents"] == 300_000 * 4
    assert svc01["credit_share_of_annualised_bp"] == 158
    svc03 = _contract(report, "SVC-03")
    assert svc03["annualised_fixed_fee_cents"] == 1_200_000
    assert svc03["credit_share_of_annualised_bp"] == 0


def test_march_partial_and_pending(shared: Shared) -> None:
    status, report = shared.sla("2026-03-01", "2026-04-01")
    assert status == 1
    # GUA-01 ended Mar 1: half-open, so March has no SITE-01 guarantee.
    assert _contract(report, "PPA-01")["guarantee_count"] == 0
    # CMP-07 acked in window on time; resolve Apr 5 is after the
    # window and due Apr 9, so pending rather than breached.
    ppa01 = _contract(report, "PPA-01")
    assert ppa01["response"]["complaints"] == 1
    assert ppa01["response"]["ack_on_time"] == 1
    assert ppa01["response"]["resolve_pending"] == 1
    assert ppa01["response"]["resolve_evaluated"] == 0
    assert ppa01["compliant"] is True
    # GUA-03 March slice: PV-02 down Mar 1-2 (OUT-06 tail) and
    # Mar 20-25 (OUT-10): 6 of 31 days.
    gua03 = _guarantee(_contract(report, "PPA-02"), "GUA-03")
    assert gua03["measured_days"] == 31
    assert gua03["unplanned_outage_seconds"] == 6 * 86_400
    assert gua03["measured_bp"] == 8065  # 25/31
    assert gua03["shortfall_bp"] == 1835
    # CMP-10 was received in February, so March does not recount it
    # even though its ack landed Mar 2.
    assert report["response"]["complaints"] == 1


def test_april_contract_end_clips_guarantee(shared: Shared) -> None:
    status, report = shared.sla("2026-04-01", "2026-05-01")
    assert status == 1
    ppa02 = _contract(report, "PPA-02")
    assert ppa02["overlap_to"] == "2026-04-15"
    assert ppa02["overlap_days"] == 14
    gua07 = _guarantee(ppa02, "GUA-07")
    assert gua07["measured_from"] == "2026-04-01"
    assert gua07["measured_to"] == "2026-04-15"
    assert gua07["measured_days"] == 14
    assert gua07["partial_period"] is True
    assert gua07["measured_bp"] == 9286  # PV-02 down Apr 10-11: 13/14
    assert gua07["guaranteed_bp"] == 9000
    assert gua07["breach"] is False
    # CMP-08 received Apr 12 (inside PPA-02), acked Apr 20 late,
    # resolve due Apr 19 with no resolution by May 1.
    assert ppa02["response"]["ack_breaches"] == 1
    assert ppa02["response"]["resolve_breaches"] == 1
    assert ppa02["compliant"] is False
    breaches = {(b["complaint"], b["type"]): b for b in report["breaches"]}
    assert breaches[("CMP-08", "ack")]["days_late"] == 6
    assert breaches[("CMP-08", "resolve")]["days_late"] == 12
    assert breaches[("CMP-08", "ack")]["contracts"] == ["PPA-02"]
    assert report["availability_breach_count"] == 0


def test_generated_may_june_scenarios(shared: Shared) -> None:
    assert len(GEN_COMPLAINTS) == 24
    assert len(GEN_OUTAGES) == 19
    for from_on, to_on in (("2026-05-01", "2026-06-01"), ("2026-06-01", "2026-07-01")):
        status, report = shared.sla(from_on, to_on)
        assert report == oracle(from_on, to_on)
        assert status == (0 if report["compliant"] else 1)
        assert report["response"]["complaints"] > 0
    # June: the open BAT-01 outage clips at the window end.
    _status, june = shared.sla("2026-06-01", "2026-07-01", "SITE-01")
    gua08 = _guarantee(_contract(june, "PPA-01"), "GUA-08")
    assert gua08["measured_days"] == 30
    assert gua08["unplanned_outage_seconds"] >= 10 * 86_400  # Jun 20 - Jul 1 open
    assert gua08["partial_period"] is True
    # May: SVC-01 ended May 1, so GUA-08 belongs to PPA-01 alone.
    _status, may = shared.sla("2026-05-01", "2026-06-01", "SITE-01")
    assert [c["contract"] for c in may["contracts"]] == ["PPA-01"]
    assert _guarantee(may["contracts"][0], "GUA-08")["shared"] is False


def test_site_rollups_deduplicate_shared_commitments(shared: Shared) -> None:
    _status, report = shared.sla("2026-01-01", "2026-07-01")
    assert report == oracle("2026-01-01", "2026-07-01")
    site01 = next(s for s in report["sites"] if s["site"] == "SITE-01")
    attributed = sum(
        c["credit_exposure_cents"] for c in report["contracts"] if c["site"] == "SITE-01"
    )
    # Shared guarantees make attributed contract credits exceed the
    # deduplicated site credit; the site figure is authoritative.
    assert attributed > site01["credit_exposure_cents"]
    assert (
        sum(s["credit_exposure_cents"] for s in report["sites"]) == report["credit_exposure_cents"]
    )
    assert sum(s["contracts"] for s in report["sites"]) == report["contracts_in_scope"]
    assert sum(s["guarantees"] for s in report["sites"]) == report["guarantees_evaluated"]
    assert (
        sum(s["response"]["complaints"] for s in report["sites"])
        == report["response"]["complaints"]
    )
    for site in report["sites"]:
        assert site["compliant"] == (
            site["breached_guarantees"] == 0 and site["response"]["response_breaches"] == 0
        )


def test_breach_ordering(shared: Shared) -> None:
    _status, report = shared.sla("2026-01-01", "2026-07-01")
    availability = [b for b in report["breaches"] if b["type"] == "availability"]
    response = [b for b in report["breaches"] if b["type"] != "availability"]
    assert report["breaches"] == availability + response
    credits = [b["credit_cents"] for b in availability]
    assert credits == sorted(credits, reverse=True)
    late = [b["days_late"] for b in response]
    assert late == sorted(late, reverse=True)
    assert report["breach_count"] == len(availability) + len(response)


def test_read_only_and_repeatable(shared: Shared) -> None:
    before = shared.must("audit", "--limit", "100000")["count"]
    first_status, first = shared.sla("2026-02-01", "2026-03-01")
    second_status, second = shared.sla("2026-02-01", "2026-03-01")
    assert first == second
    assert first_status == second_status == 1
    assert shared.must("audit", "--limit", "100000")["count"] == before


def test_text_rendering(shared: Shared) -> None:
    status, _payload, text = shared(
        "contract", "sla", "--from", "2026-02-01", "--to", "2026-03-01", as_json=False
    )
    assert status == 1
    assert "fleet SLA attainment 2026-02-01..2026-03-01" in text
    assert "5 contracts (4 breached)" in text
    assert "3 guarantees (2 breached, 1 unmeasurable)" in text
    assert "credit exposure 39000 cents" in text
    assert "ack 2/4" in text
    assert "resolve 1/3" in text
    assert "PPA-01" in text and "SVC-03" in text
    assert "availability breach GUA-03 at SITE-02 (CON-01)" in text
    assert "measured 6786 bp vs 9900 bp guaranteed" in text
    assert "shortfall 3114 bp, credit 20000 cents" in text
    assert "ack breach CMP-03 at SITE-01 (minor)" in text
    assert "actual none in window" in text
    assert "resolve breach CMP-06 at SITE-03 (major)" in text
    status, _payload, text = shared(
        "contract",
        "sla",
        "--from",
        "2026-02-01",
        "--to",
        "2026-02-02",
        "--site",
        "SITE-01",
        as_json=False,
    )
    assert status == 0
    assert "SITE-01 SLA attainment" in text
    assert "0 breaches" in text


def test_error_paths(shared: Shared) -> None:
    cases = [
        (("contract", "sla", "--from", "2026-03-01", "--to", "2026-03-01"), (2, "bad_period")),
        (("contract", "sla", "--from", "2026-03-02", "--to", "2026-03-01"), (2, "bad_period")),
        (("contract", "sla", "--from", "Feb", "--to", "2026-03-01"), (2, "bad_date")),
        (("contract", "sla", "--from", "2026-02-01", "--to", "2026-13-01"), (2, "bad_date")),
        (
            ("contract", "sla", "--from", "2026-02-01", "--to", "2026-03-01", "--site", "SITE-99"),
            (1, "site_not_found"),
        ),
        (
            ("contract", "sla", "--from", "2026-02-01", "--to", "2026-03-01", "--site", "bad site"),
            (2, "bad_code"),
        ),
    ]
    for argv, expected in cases:
        status, payload, _text = shared(*argv)
        assert (status, payload["error"]) == expected, argv  # type: ignore[index]
    with pytest.raises(SystemExit):
        shared("contract", "sla", "--from", "2026-02-01")
    with pytest.raises(SystemExit):
        shared("contract", "sla", "--to", "2026-03-01")
    with pytest.raises(SystemExit):
        shared("contract", "sla", "--from", "2026-02-01", "--to", "2026-03-01", "--bogus", "x")


def test_help_lists_sla_leaf(shared: Shared) -> None:
    with pytest.raises(SystemExit) as excinfo:
        shared("contract", "--help", as_json=False)
    assert excinfo.value.code == 0


def _seeded_contract(run: Runner, code: str = "PPA-01", status: str = "active") -> None:
    ok(
        run,
        f"contract add {code} --site SITE-01 --counterparty BuyerA --kind ppa"
        " --starts-on 2026-01-01 --ends-on 2026-07-01 --fixed-fee-usd 1000",
    )
    if status != "draft":
        ok(run, f"contract status {code} active")
    if status in ("suspended", "expired", "terminated"):
        ok(run, f"contract status {code} {status}")


def _seeded_guarantee(run: Runner, code: str = "GUA-01") -> None:
    ok(run, "contractor add CON-01 --name OmCo --kind om_provider")
    ok(
        run,
        f"guarantee add {code} --site SITE-01 --contractor CON-01"
        " --period-start 2026-02-01 --period-end 2026-02-11"
        " --guaranteed-percent 95 --ld-rate-usd-per-bp 2",
        actor="creator",
    )
    ok(run, f"guarantee activate {code}", actor="creator")


def _report(
    run: Runner, from_on: str = "2026-02-01", to_on: str = "2026-03-01"
) -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _text = run("contract", "sla", "--from", from_on, "--to", to_on)
    return status, payload["contract_sla"]  # type: ignore[index,return-value]


def test_empty_register_is_compliant(run: Runner) -> None:
    status, report = _report(run)
    assert status == 0
    assert report["compliant"] is True
    assert report["contracts_in_scope"] == 0
    assert report["guarantees_evaluated"] == 0
    assert report["response"]["ack_attainment_bp"] is None
    assert err_status(run, "contract sla --from 2026-02-01 --to 2026-03-01 --site SITE-01") == (
        1,
        "site_not_found",
    )


def test_draft_contract_excluded_until_activated(seeded: Runner) -> None:
    _seeded_contract(seeded, status="draft")
    _seeded_guarantee(seeded)
    ok(
        seeded,
        "outage add OUT-01 --asset PV-01 --starts-at 2026-02-02T00:00:00Z"
        " --ends-at 2026-02-03T00:00:00Z",
    )
    status, report = _report(seeded)
    assert status == 0  # draft never committed: nothing evaluated
    assert report["contracts_in_scope"] == 0
    assert report["contracts_excluded"] == {"draft": 1, "terminated": 0}
    assert report["guarantees_evaluated"] == 0
    ok(seeded, "contract status PPA-01 active")
    status, report = _report(seeded)
    assert status == 1
    assert report["contracts_in_scope"] == 1
    assert report["guarantees_evaluated"] == 1
    gua = report["contracts"][0]["guarantees"][0]
    # 10-day guarantee, PV-01 down 1 day: 1 - 500/(750*10) = 9333bp.
    assert gua["measured_bp"] == 9333
    assert gua["shortfall_bp"] == 167
    assert gua["credit_cents"] == 167 * 200
    assert report["credit_exposure_cents"] == 167 * 200


def test_outage_added_changes_measured_availability(seeded: Runner) -> None:
    _seeded_contract(seeded)
    _seeded_guarantee(seeded)
    status, report = _report(seeded)
    assert status == 0
    assert report["contracts"][0]["guarantees"][0]["measured_bp"] == 10_000
    # Planned outage alone never breaches.
    ok(
        seeded,
        "outage add OUT-P --asset PV-01 --starts-at 2026-02-02T00:00:00Z"
        " --ends-at 2026-02-04T00:00:00Z --planned",
    )
    status, report = _report(seeded)
    assert status == 0
    gua = report["contracts"][0]["guarantees"][0]
    assert gua["measured_bp"] == 10_000
    assert gua["planned_outage_seconds"] == 2 * 86_400
    # An overlapping unplanned pair unions instead of double-charging.
    ok(
        seeded,
        "outage add OUT-01 --asset PV-01 --starts-at 2026-02-02T00:00:00Z"
        " --ends-at 2026-02-03T00:00:00Z",
    )
    ok(
        seeded,
        "outage add OUT-02 --asset PV-01 --starts-at 2026-02-02T12:00:00Z"
        " --ends-at 2026-02-03T12:00:00Z",
    )
    status, report = _report(seeded)
    assert status == 1
    gua = report["contracts"][0]["guarantees"][0]
    assert gua["unplanned_outage_seconds"] == 36 * 3600
    assert gua["measured_bp"] == 9000  # 1 - 500*36/(750*240)
    assert gua["shortfall_bp"] == 500
    assert gua["credit_cents"] == 500 * 200


def test_settling_guarantee_keeps_attainment_and_ld(seeded: Runner) -> None:
    _seeded_contract(seeded)
    _seeded_guarantee(seeded)
    ok(
        seeded,
        "outage add OUT-01 --asset PV-01 --starts-at 2026-02-02T00:00:00Z"
        " --ends-at 2026-02-03T00:00:00Z",
    )
    status, before = _report(seeded, "2026-02-01", "2026-02-11")
    assert status == 1
    assert before["settled_guarantees"] == 0
    ok(seeded, "guarantee measure GUA-01 --as-of 2026-02-11", actor="measurer")
    ok(seeded, "guarantee settle GUA-01 --on 2026-02-12", actor="settler")
    status, after = _report(seeded, "2026-02-01", "2026-02-11")
    assert status == 1  # settled breach still breaches the window
    assert after["settled_guarantees"] == 1
    assert after["settled_ld_cents"] == 167 * 200
    gua = after["contracts"][0]["guarantees"][0]
    assert gua["status"] == "settled"
    assert gua["credit_cents"] == gua["settled_ld_cents"]
    assert gua["measured_bp"] == before["contracts"][0]["guarantees"][0]["measured_bp"]
    # A wider window dilutes the measured slice but the settled LD
    # on record stays what settlement priced.
    _status, wider = _report(seeded, "2026-02-01", "2026-03-01")
    assert wider["settled_ld_cents"] == 167 * 200
    assert wider["contracts"][0]["guarantees"][0]["measured_days"] == 10


def test_void_and_draft_guarantees_not_evaluated(seeded: Runner) -> None:
    _seeded_contract(seeded)
    _seeded_guarantee(seeded)
    ok(seeded, "guarantee void GUA-01", actor="creator")
    ok(
        seeded,
        "outage add OUT-01 --asset PV-01 --starts-at 2026-02-02T00:00:00Z"
        " --ends-at 2026-02-03T00:00:00Z",
    )
    status, report = _report(seeded)
    assert status == 0
    assert report["guarantees_evaluated"] == 0
    assert report["contracts"][0]["compliant"] is True


def _seeded_complaint(run: Runner) -> None:
    ok(run, "asset add T-01 --site SITE-01 --kind wind_turbine --name Turbine1 --rated-kw 3000")
    ok(
        run,
        "receptor add REC-01 --site SITE-01 --turbine T-01 --kind dwelling"
        " --name Cottage --distance-m 620 --bearing-deg 45.0",
    )
    ok(
        run,
        "complaint add CMP-01 --receptor REC-01 --received-on 2026-02-02"
        " --complainant Ann --channel email --category noise"
        " --severity critical --description Loud",
    )


def test_complaint_acknowledgement_moves_response(seeded: Runner) -> None:
    _seeded_contract(seeded)
    _seeded_complaint(seeded)
    status, report = _report(seeded)
    assert status == 1
    assert report["response"]["ack_breaches"] == 1
    assert report["response"]["resolve_breaches"] == 1
    # Acknowledging late inside the window keeps the breach but
    # records the actual date and exact days late.
    ok(seeded, "complaint status CMP-01 acknowledged --on 2026-02-06")
    status, report = _report(seeded)
    assert status == 1
    ack_breach = next(b for b in report["breaches"] if b["type"] == "ack")
    assert ack_breach["actual_on"] == "2026-02-06"
    assert ack_breach["days_late"] == 2
    assert report["response"]["mean_days_to_ack"] == 4
    # Resolving on time is no longer possible (due Feb 9); resolving
    # Feb 8 after investigating Feb 6 would have been on time, but
    # the recorded flow resolves Feb 15: 6 days late.
    ok(seeded, "complaint status CMP-01 investigating --on 2026-02-06", actor="env.lead")
    ok(seeded, "complaint status CMP-01 resolved --on 2026-02-15 --findings BarrierAgreed")
    status, report = _report(seeded)
    assert status == 1
    resolve_breach = next(b for b in report["breaches"] if b["type"] == "resolve")
    assert resolve_breach["days_late"] == 6
    assert report["response"]["open_complaints"] == 0
    assert report["response"]["mean_days_to_resolve"] == 13


def test_complaint_action_after_window_end_is_pending_or_breach(seeded: Runner) -> None:
    _seeded_contract(seeded)
    _seeded_complaint(seeded)
    ok(seeded, "complaint status CMP-01 acknowledged --on 2026-02-03")
    ok(seeded, "complaint status CMP-01 investigating --on 2026-02-03", actor="env.lead")
    ok(seeded, "complaint status CMP-01 resolved --on 2026-03-05 --findings BarrierAgreed")
    # February window: ack on time; resolve due Feb 9 with no
    # in-window resolution breaches even though it later resolved.
    status, report = _report(seeded)
    assert status == 1
    assert report["response"]["ack_on_time"] == 1
    assert report["response"]["resolve_breaches"] == 1
    resolve_breach = next(b for b in report["breaches"] if b["type"] == "resolve")
    assert resolve_breach["actual_on"] is None
    assert resolve_breach["days_late"] == 20  # Feb 9 to Mar 1 window end
    # A window ending before the resolve deadline sees it pending.
    status, report = _report(seeded, "2026-02-01", "2026-02-09")
    assert status == 0
    assert report["response"]["resolve_pending"] == 1
    assert report["response"]["resolve_evaluated"] == 0


def test_rejected_complaint_excluded_from_response(seeded: Runner) -> None:
    _seeded_contract(seeded)
    _seeded_complaint(seeded)
    ok(
        seeded,
        "complaint status CMP-01 rejected --on 2026-02-20 --findings NotOurTurbine",
        actor="env.lead",
    )
    status, report = _report(seeded)
    assert status == 0
    assert report["response"]["complaints"] == 1
    assert report["response"]["rejected_complaints"] == 1
    assert report["response"]["ack_evaluated"] == 0
    assert report["response"]["ack_pending"] == 0
    assert report["contracts"][0]["compliant"] is True


def test_terminated_contract_excluded(seeded: Runner) -> None:
    _seeded_contract(seeded, status="terminated")
    _seeded_guarantee(seeded)
    ok(
        seeded,
        "outage add OUT-01 --asset PV-01 --starts-at 2026-02-02T00:00:00Z"
        " --ends-at 2026-02-03T00:00:00Z",
    )
    status, report = _report(seeded)
    assert status == 0
    assert report["contracts_excluded"] == {"draft": 0, "terminated": 1}
    assert report["guarantees_evaluated"] == 0


@pytest.mark.parametrize("day", range(1, 29))
def test_oracle_daily_february_windows(shared: Shared, day: int) -> None:
    from_on = f"2026-02-{day:02d}"
    to_on = "2026-03-01" if day == 28 else f"2026-02-{day + 1:02d}"
    status, report = shared.sla(from_on, to_on)
    assert report == oracle(from_on, to_on)
    assert status == (0 if report["compliant"] else 1)


@pytest.mark.parametrize("end_day", range(2, 29, 3))
def test_oracle_cumulative_february_windows(shared: Shared, end_day: int) -> None:
    to_on = f"2026-02-{end_day:02d}"
    status, report = shared.sla("2026-02-01", to_on)
    assert report == oracle("2026-02-01", to_on)
    assert status == (0 if report["compliant"] else 1)


def test_guarantee_exactly_at_threshold_is_met(seeded: Runner) -> None:
    _seeded_contract(seeded)
    ok(seeded, "contractor add CON-01 --name OmCo --kind om_provider")
    ok(
        seeded,
        "guarantee add GUA-01 --site SITE-01 --contractor CON-01"
        " --period-start 2026-02-01 --period-end 2026-02-11"
        " --guaranteed-percent 93.33 --ld-rate-usd-per-bp 2",
        actor="creator",
    )
    ok(seeded, "guarantee activate GUA-01", actor="creator")
    ok(
        seeded,
        "outage add OUT-01 --asset PV-01 --starts-at 2026-02-02T00:00:00Z"
        " --ends-at 2026-02-03T00:00:00Z",
    )
    status, report = _report(seeded, "2026-02-01", "2026-02-11")
    assert status == 0
    gua = report["contracts"][0]["guarantees"][0]
    assert gua["measured_bp"] == gua["guaranteed_bp"] == 9333
    assert gua["shortfall_bp"] == 0
    assert gua["breach"] is False
    assert gua["credit_cents"] == 0


def test_zero_rate_breach_prices_at_zero_but_still_breaches(seeded: Runner) -> None:
    _seeded_contract(seeded)
    ok(seeded, "contractor add CON-01 --name OmCo --kind om_provider")
    ok(
        seeded,
        "guarantee add GUA-01 --site SITE-01 --contractor CON-01"
        " --period-start 2026-02-01 --period-end 2026-02-11"
        " --guaranteed-percent 100 --ld-rate-usd-per-bp 0",
        actor="creator",
    )
    ok(seeded, "guarantee activate GUA-01", actor="creator")
    ok(
        seeded,
        "outage add OUT-01 --asset BAT-01 --starts-at 2026-02-02T00:00:00Z"
        " --ends-at 2026-02-02T01:00:00Z",
    )
    status, report = _report(seeded, "2026-02-01", "2026-02-11")
    assert status == 1
    gua = report["contracts"][0]["guarantees"][0]
    assert gua["measured_bp"] == 9986  # one BAT-01 hour in ten days
    assert gua["shortfall_bp"] == 14
    assert gua["credit_cents"] == 0
    assert report["credit_exposure_cents"] == 0
    assert report["breaches"][0]["credit_cents"] == 0


def test_cap_exactly_at_uncapped_credit(seeded: Runner) -> None:
    _seeded_contract(seeded)
    ok(seeded, "contractor add CON-01 --name OmCo --kind om_provider")
    ok(
        seeded,
        "guarantee add GUA-01 --site SITE-01 --contractor CON-01"
        " --period-start 2026-02-01 --period-end 2026-02-11"
        " --guaranteed-percent 95 --ld-rate-usd-per-bp 2 --ld-cap-usd 334",
        actor="creator",
    )
    ok(seeded, "guarantee activate GUA-01", actor="creator")
    ok(
        seeded,
        "outage add OUT-01 --asset PV-01 --starts-at 2026-02-02T00:00:00Z"
        " --ends-at 2026-02-03T00:00:00Z",
    )
    _status, report = _report(seeded, "2026-02-01", "2026-02-11")
    gua = report["contracts"][0]["guarantees"][0]
    assert gua["credit_uncapped_cents"] == 167 * 200
    assert gua["credit_cents"] == 33_400
    assert gua["credit_capped"] is False  # cap binds only when it cuts


def test_complaint_due_date_equality_is_on_time(seeded: Runner) -> None:
    _seeded_contract(seeded)
    _seeded_complaint(seeded)
    ok(seeded, "complaint status CMP-01 acknowledged --on 2026-02-04")  # ack due date
    ok(seeded, "complaint status CMP-01 investigating --on 2026-02-04", actor="env.lead")
    ok(seeded, "complaint status CMP-01 resolved --on 2026-02-09 --findings BarrierAgreed")
    status, report = _report(seeded)
    assert status == 0
    assert report["response"]["ack_on_time"] == 1
    assert report["response"]["resolve_on_time"] == 1
    assert report["response"]["ack_attainment_bp"] == 10_000
    assert report["response"]["mean_days_to_ack"] == 2
    assert report["response"]["mean_days_to_resolve"] == 7


def test_window_boundaries_half_open(seeded: Runner) -> None:
    _seeded_contract(seeded)
    _seeded_complaint(seeded)  # received 2026-02-02
    # Received on --to: outside the half-open window.
    status, report = _report(seeded, "2026-01-01", "2026-02-02")
    assert status == 0
    assert report["response"]["complaints"] == 0
    # Received on --from: inside.
    status, report = _report(seeded, "2026-02-02", "2026-03-01")
    assert status == 1
    assert report["response"]["complaints"] == 1
    # Contract ending exactly at --from does not overlap.
    status, report = _report(seeded, "2026-07-01", "2026-08-01")
    assert status == 0
    assert report["contracts_in_scope"] == 0
    # Contract starting exactly at --to does not overlap.
    status, report = _report(seeded, "2025-12-01", "2026-01-01")
    assert status == 0
    assert report["contracts_in_scope"] == 0
    # One day of overlap at the contract start counts.
    status, report = _report(seeded, "2025-12-31", "2026-01-02")
    assert report["contracts_in_scope"] == 1
    assert report["contracts"][0]["overlap_days"] == 1
    assert report["contracts"][0]["overlap_from"] == "2026-01-01"


def test_suspended_and_expired_contracts_in_scope(seeded: Runner) -> None:
    _seeded_contract(seeded, status="suspended")
    _seeded_guarantee(seeded)
    ok(
        seeded,
        "outage add OUT-01 --asset PV-01 --starts-at 2026-02-02T00:00:00Z"
        " --ends-at 2026-02-03T00:00:00Z",
    )
    status, report = _report(seeded)
    assert status == 1
    assert report["contracts"][0]["status"] == "suspended"
    assert report["guarantees_evaluated"] == 1


def test_second_contract_shares_and_deduplicates(seeded: Runner) -> None:
    _seeded_contract(seeded)
    ok(
        seeded,
        "contract add SVC-01 --site SITE-01 --counterparty OmCo --kind service"
        " --starts-on 2026-02-06 --ends-on 2026-07-01 --fixed-fee-usd 3000",
    )
    ok(seeded, "contract status SVC-01 active")
    _seeded_guarantee(seeded)
    ok(
        seeded,
        "outage add OUT-01 --asset PV-01 --starts-at 2026-02-02T00:00:00Z"
        " --ends-at 2026-02-03T00:00:00Z",
    )
    status, report = _report(seeded, "2026-02-01", "2026-02-11")
    assert status == 1
    assert report["shared_guarantees"] == 1
    assert report["guarantees_evaluated"] == 1
    ppa, svc = report["contracts"]
    assert ppa["contract"] == "PPA-01" and svc["contract"] == "SVC-01"
    # PPA-01 slice is the full guarantee; SVC-01 starts Feb 6, after
    # the outage, so its slice measures 100% and does not breach.
    assert ppa["guarantees"][0]["measured_bp"] == 9333
    assert ppa["compliant"] is False
    assert svc["guarantees"][0]["measured_days"] == 5
    assert svc["guarantees"][0]["measured_bp"] == 10_000
    assert svc["guarantees"][0]["shared"] is True
    assert svc["compliant"] is True
    # Deduplicated union is the full period: one breach, priced once.
    assert report["availability_breach_count"] == 1
    assert report["credit_exposure_cents"] == 167 * 200
    assert report["breaches"][0]["contracts"] == ["PPA-01", "SVC-01"]
    assert report["sites"][0]["credit_exposure_cents"] == 167 * 200
    assert report["sites"][0]["breached_contracts"] == 1
