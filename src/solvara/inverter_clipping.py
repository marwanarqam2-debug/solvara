"""Clipping exposure for the inverter efficiency report.

Clipping loss itself is not observable: no DC potential or
irradiance series is stored, and clipped energy is by
construction never delivered to the input meter. What is
reported instead is exposure, labelled as such: clean output
windows whose average power reaches the clip threshold of
rated AC power (clipping-suspect), and clean DC input energy
above the AC nameplate capacity of its window, an upper bound
on what could have been clipped, never a claimed loss.
``clipping_loss_wh`` stays ``None`` with its basis stated.
Only clean intervals fully inside the window count: an
estimated, reset or spanning interval cannot honestly place
average power against the rating. Windows aggregate by exact
start/end; unaligned child or meter schedules therefore
understate exposure, which the caller flags rather than
interpolating across schedules.
"""

from __future__ import annotations

from datetime import datetime
from fractions import Fraction

from solvara.render import Payload
from solvara.units import format_kwh, half_up_div, ratio_bp


def _seconds(starts_at: str, ends_at: str) -> int:
    start = datetime.fromisoformat(starts_at.replace("Z", "+00:00"))
    end = datetime.fromisoformat(ends_at.replace("Z", "+00:00"))
    return int((end - start).total_seconds())


def _windows(own: list[Payload]) -> dict[tuple[str, str], int]:
    """Clean interval energy aggregated by exact meter window."""
    grouped: dict[tuple[str, str], int] = {}
    for item in own:
        key = (str(item["starts_at"]), str(item["ends_at"]))
        grouped[key] = grouped.get(key, 0) + int(item["energy_wh"])
    return grouped


def clipping(
    input_own: list[Payload],
    output_own: list[Payload],
    *,
    rated_w: int,
    from_stamp: str,
    clip_threshold_bp: int,
) -> Payload:
    """Suspect windows and DC-above-AC-capacity exposure."""
    clean_in = [i for i in input_own if not i["partial"] and str(i["starts_at"]) >= from_stamp]
    clean_out = [i for i in output_own if not i["partial"] and str(i["starts_at"]) >= from_stamp]
    excess = Fraction(0)
    for (starts, ends), energy in _windows(clean_in).items():
        over = Fraction(energy * 3600 - rated_w * _seconds(starts, ends), 3600)
        excess += max(over, Fraction(0))
    excess_wh = half_up_div(excess.numerator, excess.denominator)
    at_rating = []
    peak_bp: int | None = None
    peak_w: int | None = None
    for (starts, ends), energy in sorted(_windows(clean_out).items()):
        seconds = _seconds(starts, ends)
        loading = ratio_bp(energy * 3600, rated_w * seconds)
        peak_bp = loading if peak_bp is None else max(peak_bp, loading or 0)
        avg_w = half_up_div(energy * 3600, seconds)
        peak_w = avg_w if peak_w is None else max(peak_w, avg_w)
        if energy * 3600 * 10_000 >= clip_threshold_bp * rated_w * seconds:
            at_rating.append((starts, ends, energy, seconds))
    clean_dc = sum(int(i["energy_wh"]) for i in clean_in)
    clean_ac = sum(int(i["energy_wh"]) for i in clean_out)
    return {
        "clean_dc_input_wh": clean_dc,
        "clean_ac_output_wh": clean_ac,
        "input_windows": len(_windows(clean_in)),
        "output_windows": len(_windows(clean_out)),
        "at_rating_windows": len(at_rating),
        "at_rating_seconds": sum(item[3] for item in at_rating),
        "at_rating_energy_wh": sum(item[2] for item in at_rating),
        "at_rating_share_bp": ratio_bp(sum(item[2] for item in at_rating), clean_ac),
        "peak_loading_bp": peak_bp,
        "peak_avg_power_w": peak_w,
        "dc_above_ac_capacity_wh": excess_wh,
        "dc_above_ac_capacity_kwh": format_kwh(excess_wh),
        "dc_above_ac_capacity_share_bp": ratio_bp(excess_wh, clean_dc),
        "clipping_suspect": bool(at_rating),
        "clipping_loss_wh": None,
        "clipping_loss_basis": "not_observable_without_dc_potential",
    }
