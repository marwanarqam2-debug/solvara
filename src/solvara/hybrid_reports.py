"""Hybrid plant reporting: co-location position and curtailment.

Reports derive from the same presenters ``show`` uses. The plant
report exits 1 when an active plant has no verified combined
forecast yet, when verified clipping passes a fifth of generated
energy (the shared connection is then stranding real output, not
just shaving peaks), or when curtailment instructions sit
unverified. The curtailment report totals the allocation split
between solar and wind and exits 1 on unverified instructions.
"""

from __future__ import annotations

from solvara import hybrid, hybrid_curtail
from solvara.entity_decisions import count_flag, count_where, total_of
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today
from solvara.units import ratio_bp

CLIPPING_CONCERN_BP = 2000


def plant_report(store: Store, *, as_of: str | None = None) -> Payload:
    rows: list[Payload] = []
    for plant in hybrid.list_plants(store):
        clipping_bp = plant["clipping_bp"]
        silent = plant["status"] == "active" and int(plant["verified_forecasts"]) == 0
        clipping = clipping_bp is not None and int(clipping_bp) > CLIPPING_CONCERN_BP
        unverified = int(plant["open_curtailments"]) > 0
        rows.append(
            {
                "plant": plant["code"],
                "site": plant["site"],
                "status": plant["status"],
                "allocation_method": plant["allocation_method"],
                "nameplate_w": plant["nameplate_w"],
                "interconnection_limit_w": plant["interconnection_limit_w"],
                "oversize_bp": plant["oversize_bp"],
                "solar_share_bp": plant["solar_share_bp"],
                "verified_forecasts": plant["verified_forecasts"],
                "open_curtailments": plant["open_curtailments"],
                "verified_exported_wh": plant["verified_exported_wh"],
                "verified_clipped_wh": plant["verified_clipped_wh"],
                "clipping_bp": clipping_bp,
                "silent": silent,
                "clipping_concern": clipping,
                "unverified_curtailment": unverified,
            }
        )
    generated = sum(
        int(row["verified_exported_wh"]) + int(row["verified_clipped_wh"]) for row in rows
    )
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "plant_count": len(rows),
        "active_count": count_where(rows, "status", "active"),
        "nameplate_w": total_of(rows, "nameplate_w"),
        "interconnection_limit_w": total_of(rows, "interconnection_limit_w"),
        "oversize_bp": ratio_bp(
            total_of(rows, "nameplate_w"), total_of(rows, "interconnection_limit_w")
        ),
        "verified_exported_wh": total_of(rows, "verified_exported_wh"),
        "verified_clipped_wh": total_of(rows, "verified_clipped_wh"),
        "clipping_bp": ratio_bp(total_of(rows, "verified_clipped_wh"), generated),
        "silent_count": count_flag(rows, "silent"),
        "clipping_concern_count": count_flag(rows, "clipping_concern"),
        "open_curtailment_count": total_of(rows, "open_curtailments"),
        "has_plant_concern": any(
            bool(row["silent"] or row["clipping_concern"] or row["unverified_curtailment"])
            for row in rows
        ),
        "plants": rows,
    }


def curtailment_report(
    store: Store, *, plant_code: str | None = None, as_of: str | None = None
) -> Payload:
    if plant_code is not None:
        hybrid.plant_row(store, plant_code)
    rows: list[Payload] = []
    for event in hybrid_curtail.list_curtailments(store, plant_code=plant_code):
        if event["status"] == "void":
            continue
        rows.append(
            {
                "curtailment": event["code"],
                "plant": event["plant"],
                "reason": event["reason"],
                "allocation_method": event["allocation_method"],
                "status": event["status"],
                "duration_minutes": event["duration_minutes"],
                "available_wh": event["available_wh"],
                "allowed_wh": event["allowed_wh"],
                "curtailed_wh": event["curtailed_wh"],
                "solar_curtailed_wh": event["solar_curtailed_wh"],
                "wind_curtailed_wh": event["wind_curtailed_wh"],
                "curtailment_bp": event["curtailment_bp"],
                "unverified": event["status"] == "recorded",
            }
        )
    available = total_of(rows, "available_wh")
    curtailed = total_of(rows, "curtailed_wh")
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "curtailment_count": len(rows),
        "verified_count": count_where(rows, "status", "verified"),
        "unverified_count": count_flag(rows, "unverified"),
        "available_wh": available,
        "allowed_wh": total_of(rows, "allowed_wh"),
        "curtailed_wh": curtailed,
        "solar_curtailed_wh": total_of(rows, "solar_curtailed_wh"),
        "wind_curtailed_wh": total_of(rows, "wind_curtailed_wh"),
        "curtailment_bp": ratio_bp(curtailed, available),
        "solar_curtailed_share_bp": ratio_bp(total_of(rows, "solar_curtailed_wh"), curtailed),
        "has_curtailment_concern": count_flag(rows, "unverified") > 0,
        "curtailments": rows,
    }
