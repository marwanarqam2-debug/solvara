"""Site and fleet rollups for the inverter efficiency report.

Site entries add the generation/export view: export-meter
energy over inverter AC output is export capture, not
efficiency, since self-consumption, battery charging and any
non-inverter generation move it and none of those flows is
separable here. Clean efficiency aggregates judged inverters
only, so a partial inverter cannot dilute or inflate the
headline; metered totals over every included inverter sit
beside it. The verdict ranks judged inverters by exact
efficiency fraction and names breaches, insufficient and
clipping-suspect inverters.
"""

from __future__ import annotations

from fractions import Fraction

from solvara.inverter_efficiency import covers
from solvara.render import Payload
from solvara.store import Row
from solvara.units import format_kw, format_kwh, mean_int, median_int, ratio_bp


def site_entry(
    site: Row,
    entries: list[Payload],
    export_own: list[Payload],
    import_own: list[Payload],
    export_meters: list[str],
    unlinked: list[str],
    from_stamp: str,
    to_stamp: str,
) -> Payload:
    judged = [e for e in entries if e["judged"]]
    dc_wh = sum(int(e["dc_input_wh"]) for e in entries)
    ac_wh = sum(int(e["ac_output_wh"]) for e in entries)
    clean_dc = sum(int(e["dc_input_wh"]) for e in judged)
    clean_ac = sum(int(e["ac_output_wh"]) for e in judged)
    export_wh = sum(int(i["energy_wh"]) for i in export_own)
    import_wh = sum(int(i["energy_wh"]) for i in import_own)
    export_reasons: list[str] = []
    if not export_meters:
        export_reasons.append("no_export_meter")
    elif not export_own:
        export_reasons.append("no_export_intervals")
    if any(i["partial"] for i in export_own):
        export_reasons.append("estimated_or_reset_interval")
    if any(str(i["starts_at"]) < from_stamp for i in export_own):
        export_reasons.append("spanning_interval")
    per_meter: dict[str, list[Payload]] = {}
    for item in export_own:
        per_meter.setdefault(str(item["meter"]), []).append(item)
    if export_meters and any(
        not covers(per_meter.get(code, []), [(from_stamp, to_stamp)]) for code in export_meters
    ):
        export_reasons.append("coverage_gap")
    flags = []
    if export_wh > ac_wh and ac_wh > 0:
        flags.append("export_above_ac_output")
    if any(e["breach"] for e in entries):
        flags.append("below_threshold")
    if any(e["partial"] for e in entries):
        flags.append("partial_inverters_present")
    if unlinked:
        flags.append("unlinked_solar_arrays")
    return {
        "site": site["code"],
        "inverters": len(entries),
        "judged_inverters": len(judged),
        "partial_inverters": sum(1 for e in entries if e["partial"]),
        "breaching_inverters": sum(1 for e in entries if e["breach"]),
        "rated_power_w": sum(int(e["rated_power_w"]) for e in entries),
        "rated_kw": format_kw(sum(int(e["rated_power_w"]) for e in entries)),
        "input_rated_power_w": sum(int(e["input_rated_power_w"]) for e in entries),
        "dc_input_wh": dc_wh,
        "dc_input_kwh": format_kwh(dc_wh),
        "ac_output_wh": ac_wh,
        "ac_output_kwh": format_kwh(ac_wh),
        "losses_wh": dc_wh - ac_wh,
        "efficiency_bp": ratio_bp(ac_wh, dc_wh),
        "clean_dc_input_wh": clean_dc,
        "clean_ac_output_wh": clean_ac,
        "clean_efficiency_bp": ratio_bp(clean_ac, clean_dc),
        "export_wh": export_wh,
        "export_kwh": format_kwh(export_wh),
        "import_wh": import_wh,
        "import_kwh": format_kwh(import_wh),
        "export_meters": export_meters,
        "export_capture_bp": ratio_bp(export_wh, ac_wh),
        "export_minus_ac_wh": export_wh - ac_wh,
        "export_partial": bool(export_reasons),
        "export_partial_reasons": sorted(set(export_reasons)),
        "dc_above_ac_capacity_wh": sum(int(e["dc_above_ac_capacity_wh"]) for e in entries),
        "at_rating_windows": sum(int(e["at_rating_windows"]) for e in entries),
        "at_rating_seconds": sum(int(e["at_rating_seconds"]) for e in entries),
        "clipping_suspect_inverters": sum(1 for e in entries if e["clipping_suspect"]),
        "unlinked_solar_arrays": unlinked,
        "flags": sorted(flags),
    }


def verdict(
    entries: list[Payload], site_entries: list[Payload], worst: int, excluded_count: int
) -> Payload:
    """Fleet rollup, worst/breach/insufficient/clipping lists."""
    judged = [e for e in entries if e["judged"]]
    ranked = sorted(
        judged,
        key=lambda e: (
            Fraction(int(e["ac_output_wh"]), int(e["dc_input_wh"])),
            -int(e["losses_wh"]),
            str(e["inverter"]),
        ),
    )
    breaches = [e for e in ranked if e["breach"]]
    clean_dc = sum(int(e["dc_input_wh"]) for e in judged)
    clean_ac = sum(int(e["ac_output_wh"]) for e in judged)
    dc_wh = sum(int(e["dc_input_wh"]) for e in entries)
    ac_wh = sum(int(e["ac_output_wh"]) for e in entries)
    export_wh = sum(int(s["export_wh"]) for s in site_entries)
    efficiencies = [int(e["efficiency_bp"]) for e in judged]
    rollup = {
        "sites": len(site_entries),
        "inverters": len(entries),
        "judged_inverters": len(judged),
        "partial_inverters": sum(1 for e in entries if e["partial"]),
        "breaching_inverters": len(breaches),
        "excluded_inverters": excluded_count,
        "rated_power_w": sum(int(e["rated_power_w"]) for e in entries),
        "dc_input_wh": dc_wh,
        "ac_output_wh": ac_wh,
        "losses_wh": dc_wh - ac_wh,
        "efficiency_bp": ratio_bp(ac_wh, dc_wh),
        "clean_dc_input_wh": clean_dc,
        "clean_ac_output_wh": clean_ac,
        "clean_efficiency_bp": ratio_bp(clean_ac, clean_dc),
        "mean_judged_efficiency_bp": mean_int(efficiencies),
        "median_judged_efficiency_bp": median_int(efficiencies),
        "worst_inverter": ranked[0]["inverter"] if ranked else None,
        "worst_efficiency_bp": ranked[0]["efficiency_bp"] if ranked else None,
        "export_wh": export_wh,
        "import_wh": sum(int(s["import_wh"]) for s in site_entries),
        "export_capture_bp": ratio_bp(export_wh, ac_wh),
        "dc_above_ac_capacity_wh": sum(int(e["dc_above_ac_capacity_wh"]) for e in entries),
        "at_rating_windows": sum(int(e["at_rating_windows"]) for e in entries),
        "at_rating_seconds": sum(int(e["at_rating_seconds"]) for e in entries),
        "clipping_suspect_inverters": sum(1 for e in entries if e["clipping_suspect"]),
        "above_100_inverters": sum(1 for e in entries if "efficiency_above_100" in e["flags"]),
    }
    return {
        "rollup": rollup,
        "worst": [
            {
                "rank": rank,
                **{
                    key: entry[key]
                    for key in [
                        "inverter",
                        "site",
                        "status",
                        "rated_kw",
                        "dc_input_wh",
                        "ac_output_wh",
                        "losses_wh",
                        "efficiency_bp",
                        "breach",
                        "dc_ac_ratio_bp",
                        "dc_above_ac_capacity_wh",
                        "at_rating_windows",
                    ]
                },
            }
            for rank, entry in enumerate(ranked[:worst], start=1)
        ],
        "breaches": [
            {
                "inverter": e["inverter"],
                "site": e["site"],
                "efficiency_bp": e["efficiency_bp"],
                "dc_input_wh": e["dc_input_wh"],
                "ac_output_wh": e["ac_output_wh"],
                "losses_wh": e["losses_wh"],
            }
            for e in breaches
        ],
        "insufficient": [
            {
                "inverter": e["inverter"],
                "site": e["site"],
                "partial_reasons": e["partial_reasons"],
                "efficiency_bp": e["efficiency_bp"],
                "flags": e["flags"],
            }
            for e in entries
            if not e["judged"]
        ],
        "clipping": [
            {
                "inverter": e["inverter"],
                "site": e["site"],
                "at_rating_windows": e["at_rating_windows"],
                "at_rating_seconds": e["at_rating_seconds"],
                "dc_above_ac_capacity_wh": e["dc_above_ac_capacity_wh"],
                "peak_loading_bp": e["peak_loading_bp"],
            }
            for e in sorted(
                (e for e in entries if e["clipping_suspect"]),
                key=lambda e: (-int(e["dc_above_ac_capacity_wh"]), str(e["inverter"])),
            )
        ],
        "compliant": not breaches,
        "attention_required": bool(breaches),
    }
