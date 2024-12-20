"""Payload builders for the revenue quality report."""

from __future__ import annotations

from collections import Counter

from solvara import settlements
from solvara.render import Payload
from solvara.store import Row
from solvara.units import (
    format_bp,
    format_cents,
    format_kwh,
    format_milliunits,
    half_up_div,
    ratio_bp,
)

COUNT_FIELDS = (
    "line_count",
    "energy_wh",
    "amount_cents",
    "mismatched_line_count",
    "mismatched_delta_cents",
    "negative_price_line_count",
    "negative_price_energy_wh",
    "negative_price_amount_cents",
    "zero_price_line_count",
    "zero_price_energy_wh",
    "zero_price_amount_cents",
    "negative_amount_line_count",
    "zero_energy_line_count",
    "negative_energy_line_count",
)
Bench = tuple[int, int, int, list[str]]
Members = tuple[set[str], set[str], set[str]]


def price_fields(amount: int, energy: int) -> tuple[int | None, str | None]:
    """Realised micro-cents/kWh and cents/kWh text; None sans energy."""
    if energy <= 0:
        return None, None
    micro = half_up_div(amount * 1_000_000_000, energy)
    return micro, format_milliunits(half_up_div(amount * 1_000_000, energy))


def total(entries: list[Payload], field: str) -> int:
    return sum(int(e[field]) for e in entries)


def kind_entry(
    key: tuple[str, str],
    counts: Counter[str],
    members: Members,
    bench: Bench,
    window_seconds: int,
    min_capture_bp: int,
) -> Payload:
    energy, amount = counts["energy_wh"], counts["amount_cents"]
    realised_micro, realised_text = price_fields(amount, energy)
    weighted, covered, overlap = bench[:3]
    benchmark = half_up_div(weighted, covered) if covered else None
    capture = None
    if energy > 0 and weighted > 0:
        capture = half_up_div(amount * 10**13 * covered, energy * weighted)
    expected = half_up_div(counts["expected_numerator"], 10**9)
    below = capture is not None and capture < min_capture_bp
    flag_rules = (
        (below, "below_min_capture"),
        (counts["negative_price_line_count"] > 0, "negative_price_exposure"),
        (counts["zero_price_energy_wh"] > 0, "zero_price_energy"),
        (counts["mismatched_line_count"] > 0, "line_amount_mismatch"),
        (benchmark is None, "no_benchmark"),
        (benchmark == 0, "zero_benchmark"),
        (overlap > 0, "benchmark_overlap"),
        (covered + overlap < window_seconds, "benchmark_gap"),
        (energy <= 0, "no_energy"),
    )
    entry: Payload = {"site": key[0], "kind": key[1]}
    entry.update({f: counts[f] for f in COUNT_FIELDS})
    entry.update(settlement_count=len(members[0]), settlements=sorted(members[0]))
    entry.update(partial_settlement_count=len(members[1]), tariffs=sorted(members[2]))
    entry.update(energy_kwh=format_kwh(energy), amount_usd=format_cents(amount))
    entry.update(realised_micro_cents_per_kwh=realised_micro)
    entry.update(realised_cents_per_kwh=realised_text)
    applied = half_up_div(counts["expected_numerator"], energy) if energy > 0 else None
    entry.update(applied_tariff_micro_cents_per_kwh=applied, expected_cents=expected)
    entry.update(rounding_delta_cents=amount - expected)
    entry.update(applied_capture_bp=ratio_bp(amount, expected) if expected > 0 else None)
    entry.update(benchmark_micro_cents_per_kwh=benchmark)
    bench_text = None
    if benchmark is not None:
        bench_text = format_milliunits(half_up_div(benchmark, 1000))
    entry.update(benchmark_cents_per_kwh=bench_text, benchmark_covered_seconds=covered)
    entry.update(benchmark_overlap_seconds=overlap)
    entry.update(benchmark_uncovered_seconds=window_seconds - covered - overlap)
    entry.update(benchmark_coverage_bp=ratio_bp(covered, window_seconds))
    entry.update(capture_bp=capture, capture_percent=format_bp(capture))
    entry.update(below_min_capture=below)
    for prefix in ("negative_price", "zero_price"):
        share = ratio_bp(counts[f"{prefix}_energy_wh"], energy) if energy > 0 else None
        entry.update({f"{prefix}_energy_bp": share})
    entry.update(flags=[name for hit, name in flag_rules if hit])
    return entry


def site_entries(
    by_site_kind: list[Payload],
    site_rows: list[Row],
    seen: dict[str, Row],
    included: set[str],
) -> list[Payload]:
    """Per-site rollup; sites with no included settlement still appear."""
    by_site: list[Payload] = []
    for site_row in site_rows:
        site = str(site_row["code"])
        entries = [e for e in by_site_kind if e["site"] == site]
        own = {c for c in included if str(seen[c]["site_code"]) == site}
        per_kind = {
            name: [e for e in entries if e["kind"] == name] for name in settlements.TARIFF_KINDS
        }
        net = total(per_kind["export"], "amount_cents")
        net -= total(per_kind["import"], "amount_cents")
        captures = [int(e["capture_bp"]) for e in entries if e["capture_bp"] is not None]
        entry: Payload = {"site": site, "site_status": site_row["status"]}
        entry.update(settlement_count=len(own))
        entry.update(partial_settlement_count=sum(1 for c in own if seen[c]["partial"]))
        entry.update(export_wh=total(per_kind["export"], "energy_wh"))
        entry.update(import_wh=total(per_kind["import"], "energy_wh"))
        entry.update(export_cents=total(per_kind["export"], "amount_cents"))
        entry.update(import_cents=total(per_kind["import"], "amount_cents"))
        entry.update(net_cents=net, net_usd=format_cents(net))
        entry.update(gross_cents=int(entry["export_cents"]) + int(entry["import_cents"]))
        entry.update(worst_capture_bp=min(captures) if captures else None)
        entry.update(
            below_min_capture_kinds=[str(e["kind"]) for e in entries if e["below_min_capture"]]
        )
        entry.update(negative_price_energy_wh=total(entries, "negative_price_energy_wh"))
        entry.update(negative_price_amount_cents=total(entries, "negative_price_amount_cents"))
        entry.update(zero_price_energy_wh=total(entries, "zero_price_energy_wh"))
        by_site.append(entry)
    return by_site


def rollup_payload(
    by_site_kind: list[Payload],
    site_rows: list[Row],
    seen: dict[str, Row],
    included: set[str],
    include_draft: bool,
    below_count: int,
    negative_count: int,
) -> Payload:
    """Fleet rollup over the included settlements and site/kind rows."""
    excluded_draft = [r for r in seen.values() if r["status"] == "draft" and not include_draft]
    kind_rollups: dict[str, Payload] = {}
    for name in settlements.TARIFF_KINDS:
        entries = [e for e in by_site_kind if e["kind"] == name]
        energy, amount = total(entries, "energy_wh"), total(entries, "amount_cents")
        micro, text = price_fields(amount, energy)
        roll: Payload = {"energy_wh": energy, "amount_cents": amount}
        roll.update(realised_micro_cents_per_kwh=micro, realised_cents_per_kwh=text)
        kind_rollups[name] = roll
    worst = min(
        (e for e in by_site_kind if e["capture_bp"] is not None),
        key=lambda e: (int(e["capture_bp"]), str(e["site"]), str(e["kind"])),
        default=None,
    )
    with_settlements = sorted({str(seen[c]["site_code"]) for c in included})
    rollup: Payload = {"site_count": len(site_rows)}
    rollup.update(sites_with_settlements=with_settlements)
    rollup.update(
        sites_without_settlements=sorted(
            str(r["code"]) for r in site_rows if str(r["code"]) not in with_settlements
        )
    )
    rollup.update(settlement_count=len(included))
    rollup.update(finalized_count=sum(1 for c in included if seen[c]["status"] == "finalized"))
    rollup.update(draft_included_count=sum(1 for c in included if seen[c]["status"] == "draft"))
    rollup.update(excluded_draft_count=len(excluded_draft))
    rollup.update(excluded_draft_net_cents=sum(int(r["net_cents"]) for r in excluded_draft))
    rollup.update(excluded_void_count=sum(1 for r in seen.values() if r["status"] == "void"))
    rollup.update(partial_settlement_count=sum(1 for c in included if seen[c]["partial"]))
    rollup.update(line_count=total(by_site_kind, "line_count"))
    rollup.update(export=kind_rollups["export"])
    rollup["import"] = kind_rollups["import"]
    net = int(kind_rollups["export"]["amount_cents"]) - int(kind_rollups["import"]["amount_cents"])
    rollup.update(net_cents=net, below_min_capture_count=below_count)
    worst_payload = None
    if worst is not None:
        worst_payload = {"site": worst["site"], "kind": worst["kind"]}
        worst_payload.update(capture_bp=worst["capture_bp"])
    rollup.update(worst_capture=worst_payload, negative_price_line_count=negative_count)
    rollup.update(negative_price_energy_wh=total(by_site_kind, "negative_price_energy_wh"))
    rollup.update(negative_price_amount_cents=total(by_site_kind, "negative_price_amount_cents"))
    rollup.update(zero_price_energy_wh=total(by_site_kind, "zero_price_energy_wh"))
    rollup.update(mismatched_line_count=total(by_site_kind, "mismatched_line_count"))
    rollup.update(mismatched_delta_cents=total(by_site_kind, "mismatched_delta_cents"))
    return rollup
