"""Panel-soiling per-station trend, overdue and recovery rows.

The narrower reports answer narrower questions: ``loss-report``
aggregates verified loss in a window and ``cleaning-due`` flags the
latest loss against its trigger as of a day. The rows built here
join the two registers over time per station: how the
paired-reference ratio has moved since the last applicable
cleaning, whether cleaning is overdue (and since when), and what
yield the measurements say a cleaning in the window recovered,
beside the campaign's own claimed recovered energy. The report
assembly and rollups live in ``panel_soiling_rollup``.

Honest proxies, stated in the payload ``basis``: the ratio is
soiled yield over clean-reference yield from verified paired
measurements -- performance relative to a clean reference, not the
irradiance-normalised site performance ratio (that needs meter and
weather data; see ``performance``). Measured recovered yield
applies the pre/post ratio gain to the post-cleaning clean yield,
so it is reference-scale watt-hours, not array-scale energy, and
is never added to the campaign claim. A campaign applies to a
station when it is at the station's site, is not linked to a
different station, and does not name a different array than the
station watches; a measurement on the cleaning day itself is
excluded from trend, exceedance and recovery points because the
register does not record whether it was taken before or after the
clean. Only verified measurements count.
"""

from __future__ import annotations

from solvara import entity, soiling
from solvara.render import Payload
from solvara.store import Row
from solvara.timeutil import parse_day
from solvara.units import format_kwh, half_up_div

BASIS = (
    "verified paired-reference soiled/clean yield ratio; not "
    "irradiance-normalised site performance ratio; measured "
    "recovered yield is reference-scale, campaign recovered "
    "energy is the campaign claim"
)


def applies(campaign: Row, station: Row) -> bool:
    if campaign["station_id"] is not None and int(campaign["station_id"]) != int(station["id"]):
        return False
    campaign_asset = campaign["asset_id"]
    station_asset = station["asset_id"]
    return not (
        campaign_asset is not None
        and station_asset is not None
        and int(campaign_asset) != int(station_asset)
    )


def point(row: Row) -> Payload:
    clean = int(row["clean_yield_wh"])
    soiled = int(row["soiled_yield_wh"])
    return {
        "measurement": row["code"],
        "recorded_on": row["recorded_on"],
        "clean_yield_wh": clean,
        "soiled_yield_wh": soiled,
        "lost_yield_wh": clean - soiled,
        "ratio_bp": soiling.soiling_ratio_bp(clean, soiled),
        "loss_bp": soiling.loss_bp(clean, soiled),
        "dust_density_milli_g_m2": int(row["dust_density_milli_g_m2"]),
        "rainfall_milli_mm": int(row["rainfall_milli_mm"]),
    }


def trend(points: list[Payload]) -> Payload:
    first = points[0] if points else None
    latest = points[-1] if points else None
    change = (
        int(latest["loss_bp"]) - int(first["loss_bp"])
        if first is not None and latest is not None and len(points) > 1
        else None
    )
    span = (
        (parse_day(str(latest["recorded_on"])) - parse_day(str(first["recorded_on"]))).days
        if first is not None and latest is not None
        else None
    )
    if change is None:
        direction = "insufficient_data"
    elif change > 0:
        direction = "worsening"
    elif change < 0:
        direction = "improving"
    else:
        direction = "flat"
    return {
        "trend_measurements": len(points),
        "trend_first_on": first["recorded_on"] if first else None,
        "trend_first_loss_bp": first["loss_bp"] if first else None,
        "trend_first_ratio_bp": first["ratio_bp"] if first else None,
        "trend_latest_on": latest["recorded_on"] if latest else None,
        "trend_latest_loss_bp": latest["loss_bp"] if latest else None,
        "trend_latest_ratio_bp": latest["ratio_bp"] if latest else None,
        "trend_loss_change_bp": change,
        "trend_ratio_change_bp": -change if change is not None else None,
        "trend_span_days": span,
        "trend_loss_rate_milli_bp_per_day": (
            half_up_div(change * 1000, span) if change is not None and span else None
        ),
        "trend_direction": direction,
        "trend_rainfall_milli_mm": entity.total_of(points, "rainfall_milli_mm"),
        "trend_max_dust_milli_g_m2": max(
            (int(p["dust_density_milli_g_m2"]) for p in points), default=None
        ),
    }


def recovery(points: list[Payload], campaigns: list[Row], start: str, trigger: int) -> Payload:
    in_window = [c for c in campaigns if str(c["completed_on"]) >= start]
    campaign = in_window[-1] if in_window else None
    empty: Payload = {
        "recovery_status": "no_cleaning_in_window",
        "recovery_campaign": None,
        "recovery_completed_on": None,
        "recovery_pre_measurement": None,
        "recovery_pre_on": None,
        "recovery_pre_loss_bp": None,
        "recovery_pre_ratio_bp": None,
        "recovery_post_measurement": None,
        "recovery_post_on": None,
        "recovery_post_loss_bp": None,
        "recovery_post_ratio_bp": None,
        "recovered_ratio_bp": None,
        "measured_recovered_yield_wh": None,
        "measured_recovered_yield_kwh": None,
        "campaign_recovered_energy_wh": None,
        "campaign_recovered_energy_kwh": None,
        "recovery_below_trigger": None,
        "recovery_gap_days": None,
    }
    if campaign is None:
        return empty
    done = str(campaign["completed_on"])
    pre = [p for p in points if str(p["recorded_on"]) < done]
    post = [p for p in points if str(p["recorded_on"]) > done]
    before = pre[-1] if pre else None
    after = post[0] if post else None
    claimed = int(campaign["recovered_energy_wh"])
    empty.update(
        {
            "recovery_status": (
                "measured"
                if before is not None and after is not None
                else "no_pre_measurement"
                if before is None
                else "no_post_measurement"
            ),
            "recovery_campaign": campaign["code"],
            "recovery_completed_on": done,
            "campaign_recovered_energy_wh": claimed,
            "campaign_recovered_energy_kwh": format_kwh(claimed),
        }
    )
    if before is not None:
        empty.update(
            {
                "recovery_pre_measurement": before["measurement"],
                "recovery_pre_on": before["recorded_on"],
                "recovery_pre_loss_bp": before["loss_bp"],
                "recovery_pre_ratio_bp": before["ratio_bp"],
            }
        )
    if after is not None:
        empty.update(
            {
                "recovery_post_measurement": after["measurement"],
                "recovery_post_on": after["recorded_on"],
                "recovery_post_loss_bp": after["loss_bp"],
                "recovery_post_ratio_bp": after["ratio_bp"],
                "recovery_below_trigger": int(after["loss_bp"]) < trigger,
            }
        )
    if before is not None and after is not None:
        gained = int(after["ratio_bp"]) - int(before["ratio_bp"])
        measured = half_up_div(int(after["clean_yield_wh"]) * gained, 10_000)
        empty.update(
            {
                "recovered_ratio_bp": gained,
                "measured_recovered_yield_wh": measured,
                "measured_recovered_yield_kwh": format_kwh(measured),
                "recovery_gap_days": (
                    parse_day(str(after["recorded_on"])) - parse_day(str(before["recorded_on"]))
                ).days,
            }
        )
    return empty
