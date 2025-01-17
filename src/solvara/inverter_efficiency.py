"""Read-only inverter efficiency: DC in, AC out, clipping exposure.

No DC/AC meter kind is stored. The honest computable shape is:
generation meters on solar arrays wired directly under an inverter
(``string_of`` / ``combiner_of`` links) are its DC input, and
generation meters on the inverter itself are its AC output.
Efficiency is AC over DC in basis points, unclamped; above 100%
is flagged, never trimmed. Intervals attribute by end reading,
``(from, to]``. Judged only when both sides are metered, DC is
positive and neither side is partial (estimated/reset/spanning
interval, coverage gap, shared input array, link not covering
the window). Partial inverters warn; only a judged efficiency
exactly below ``--min-efficiency-bp`` exits 1. Clipping exposure
lives in ``inverter_clipping``.
"""

from __future__ import annotations

from solvara.errors import ValidationError
from solvara.inverter_clipping import clipping
from solvara.render import Payload
from solvara.store import Row
from solvara.units import format_kw, format_kwh, ratio_bp, require_threshold_bp

INSTALLED_STATUSES = ("installed", "operating", "maintenance", "faulted", "curtailed")
INPUT_LINK_KINDS = ("string_of", "combiner_of")
DEFAULT_MIN_EFFICIENCY_BP = 9500
DEFAULT_CLIP_THRESHOLD_BP = 9900
DEFAULT_WORST = 10


def validate_options(min_efficiency_bp: int, clip_threshold_bp: int, worst: int) -> None:
    require_threshold_bp(min_efficiency_bp, "min_efficiency_bp")
    require_threshold_bp(clip_threshold_bp, "clip_threshold_bp")
    if not 1 <= worst <= 100:
        raise ValidationError("worst must be 1..100", code="bad_worst_limit")


def intervals(rows: list[Row]) -> list[Payload]:
    """Meter intervals from batched reading rows, metering deltas.

    The first fetched row per meter is the window predecessor (or
    the meter's first reading); it closes no interval. A reset
    interval's energy is the new counter value, partial, exactly
    as ``metering`` defines it.
    """
    found: list[Payload] = []
    previous: dict[int, Row] = {}
    for row in rows:
        meter_id = int(row["meter_id"])
        prior = previous.get(meter_id)
        previous[meter_id] = row
        if prior is None:
            continue
        multiplier = int(row["multiplier"])
        if row["is_reset"]:
            energy, partial = int(row["cumulative_wh"]) * multiplier, True
        else:
            energy = (int(row["cumulative_wh"]) - int(prior["cumulative_wh"])) * multiplier
            partial = row["quality"] == "estimated" or prior["quality"] == "estimated"
        found.append(
            {
                "meter": row["meter_code"],
                "meter_id": meter_id,
                "meter_kind": row["meter_kind"],
                "asset_id": row["asset_id"],
                "site_id": int(row["site_id"]),
                "starts_at": str(prior["at"]),
                "ends_at": str(row["at"]),
                "energy_wh": energy,
                "partial": partial,
            }
        )
    return found


def covers(own: list[Payload], segments: list[tuple[str, str]]) -> bool:
    """True when the interval union covers every expected segment."""
    spans = sorted((str(i["starts_at"]), str(i["ends_at"])) for i in own)
    for seg_start, seg_end in segments:
        cursor = seg_start
        for span_start, span_end in spans:
            if span_start > cursor:
                break
            cursor = max(cursor, span_end)
        if cursor < seg_end:
            return False
    return True


def _link_segments(
    links: list[tuple[str, str | None]], from_stamp: str, to_stamp: str
) -> list[tuple[str, str]]:
    segments = []
    for valid_from, valid_to in links:
        start = max(f"{valid_from}T00:00:00Z", from_stamp)
        end = min(f"{valid_to}T00:00:00Z" if valid_to else to_stamp, to_stamp)
        if start < end:
            segments.append((start, end))
    return segments


def inverter_entry(
    row: Row,
    *,
    children: list[Payload],
    output_own: list[Payload],
    output_meters: list[str],
    output_retired_meter: bool = False,
    excluded_inputs: list[Payload],
    shared_children: set[int],
    from_stamp: str,
    to_stamp: str,
    window_seconds: int,
    min_efficiency_bp: int,
    clip_threshold_bp: int,
) -> Payload:
    """One inverter: DC input, AC output, efficiency, clipping."""
    rated_w = int(row["rated_power_w"])
    input_own: list[Payload] = []
    reasons: list[str] = []
    flags: list[str] = []
    incomplete: list[str] = []
    outside_link = 0
    child_rows: list[Payload] = []
    for child in children:
        links = child["links"]
        segments = _link_segments(links, from_stamp, to_stamp)
        own = [
            item
            for item in child["intervals"]
            if any(
                f"{valid_from}T00:00:00Z" < str(item["ends_at"])
                and (valid_to is None or str(item["ends_at"]) <= f"{valid_to}T00:00:00Z")
                for valid_from, valid_to in links
            )
        ]
        outside_link += len(child["intervals"]) - len(own)
        input_own.extend(own)
        spans = [{"starts_at": s, "ends_at": e} for s, e in segments]
        if not covers(spans, [(from_stamp, to_stamp)]):
            reasons.append("link_partial_window")
        if child["meters"] and not covers(own, segments or [(from_stamp, to_stamp)]):
            incomplete.append(str(child["asset"]))
        if int(child["asset_id"]) in shared_children:
            reasons.append("shared_input_asset")
        if len(links) > 1:
            flags.append("duplicate_link_kinds")
        if child["status"] not in INSTALLED_STATUSES:
            flags.append("input_asset_not_installed")
        if child["retired_meter"]:
            flags.append("retired_meter_present")
        child_rows.append(
            {
                "asset": child["asset"],
                "status": child["status"],
                "rated_power_w": child["rated_power_w"],
                "rated_kw": format_kw(int(child["rated_power_w"])),
                "link_kinds": child["link_kinds"],
                "meters": child["meters"],
                "dc_input_wh": sum(int(i["energy_wh"]) for i in own),
                "intervals": len(own),
            }
        )
    dc_wh = sum(int(i["energy_wh"]) for i in input_own)
    ac_wh = sum(int(i["energy_wh"]) for i in output_own)
    input_meters = sorted({str(m) for child in children for m in child["meters"]})
    if not children:
        reasons.append("no_input_children")
    elif not input_meters:
        reasons.append("no_input_meter")
    flags += ["retired_meter_present"] if output_retired_meter else []
    if not output_meters:
        reasons.append("no_output_meter")
    if children and input_meters and not input_own:
        reasons.append("no_input_intervals")
    if output_meters and not output_own:
        reasons.append("no_output_intervals")
    both = input_own + output_own
    if any(i["partial"] for i in both):
        reasons.append("estimated_or_reset_interval")
    if any(str(i["starts_at"]) < from_stamp for i in both):
        reasons.append("spanning_interval")
    if output_meters and not covers(output_own, [(from_stamp, to_stamp)]):
        incomplete.append(str(row["code"]))
    if incomplete:
        reasons.append("coverage_gap")
    reasons, flags = sorted(set(reasons)), sorted(set(flags))
    child_rated_w = sum(int(c["rated_power_w"]) for c in children)
    judged = not reasons and dc_wh > 0
    breach = bool(judged and ac_wh * 10_000 < min_efficiency_bp * dc_wh)
    if dc_wh == 0 and input_own:
        flags.append("zero_dc_input")
    if dc_wh > 0 and ac_wh > dc_wh:
        flags.append("efficiency_above_100")
    if breach:
        flags.append("below_threshold")
    clip = clipping(
        input_own,
        output_own,
        rated_w=rated_w,
        from_stamp=from_stamp,
        clip_threshold_bp=clip_threshold_bp,
    )
    child_windows = [
        {(str(i["starts_at"]), str(i["ends_at"])) for i in child["intervals"] if not i["partial"]}
        for child in children
    ]
    if len(child_windows) > 1 and any(w != child_windows[0] for w in child_windows[1:]):
        flags.append("unaligned_input_windows")
    meter_windows: dict[str, set[tuple[str, str]]] = {}
    for item in output_own:
        if not item["partial"]:
            meter_windows.setdefault(str(item["meter"]), set()).add(
                (str(item["starts_at"]), str(item["ends_at"]))
            )
    window_sets = list(meter_windows.values())
    if len(window_sets) > 1 and any(w != window_sets[0] for w in window_sets[1:]):
        flags.append("unaligned_output_windows")
    if clip["clipping_suspect"]:
        flags.append("clipping_suspect")
    return {
        "inverter": row["code"],
        "site": row["site_code"],
        "status": row["status"],
        "rated_power_w": rated_w,
        "rated_kw": format_kw(rated_w),
        "input_assets": child_rows,
        "input_rated_power_w": child_rated_w,
        "dc_ac_ratio_bp": ratio_bp(child_rated_w, rated_w),
        "input_meters": input_meters,
        "output_meters": output_meters,
        "excluded_inputs": excluded_inputs,
        "dc_input_wh": dc_wh,
        "dc_input_kwh": format_kwh(dc_wh),
        "ac_output_wh": ac_wh,
        "ac_output_kwh": format_kwh(ac_wh),
        "losses_wh": dc_wh - ac_wh,
        "losses_kwh": format_kwh(dc_wh - ac_wh),
        "efficiency_bp": ratio_bp(ac_wh, dc_wh),
        "loss_bp": ratio_bp(dc_wh - ac_wh, dc_wh),
        "ac_capacity_factor_bp": (
            ratio_bp(ac_wh * 3600, rated_w * window_seconds) if output_own else None
        ),
        "input_intervals": len(input_own),
        "output_intervals": len(output_own),
        "input_intervals_outside_link_window": outside_link,
        "incomplete_assets": sorted(set(incomplete)),
        "partial": bool(reasons),
        "partial_reasons": reasons,
        "judged": judged,
        "breach": breach,
        "flags": sorted(set(flags)),
        **clip,
    }
