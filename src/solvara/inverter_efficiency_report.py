"""Inverter efficiency report assembly: batched queries, entries.

Five batched queries (sites, assets, topology links, meters,
readings) feed the report; per-inverter arithmetic lives in
``inverter_efficiency``, site/fleet rollups in
``inverter_efficiency_rollups``.
"""

from __future__ import annotations

from solvara import sites, validate
from solvara.errors import ValidationError
from solvara.inverter_efficiency import (
    DEFAULT_CLIP_THRESHOLD_BP,
    DEFAULT_MIN_EFFICIENCY_BP,
    DEFAULT_WORST,
    INPUT_LINK_KINDS,
    INSTALLED_STATUSES,
    intervals,
    inverter_entry,
    validate_options,
)
from solvara.inverter_efficiency_rollups import site_entry, verdict
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day


def efficiency_report(
    store: Store,
    *,
    from_on: str,
    to_on: str,
    site_code: str | None = None,
    min_efficiency_bp: int = DEFAULT_MIN_EFFICIENCY_BP,
    clip_threshold_bp: int = DEFAULT_CLIP_THRESHOLD_BP,
    worst: int = DEFAULT_WORST,
) -> Payload:
    """Per-inverter/site efficiency, clipping exposure, breach exit."""
    start, end = parse_day(from_on, "from"), parse_day(to_on, "to")
    if end <= start:
        raise ValidationError("to must be after from", code="bad_period")
    validate_options(min_efficiency_bp, clip_threshold_bp, worst)
    site_code = validate.optional_code(site_code, "site")
    sites.require_site_filter(store, site_code)
    scope = (site_code, site_code)
    site_rows = store.fetch_all(
        "SELECT * FROM sites WHERE (? IS NULL OR code = ?) ORDER BY code", scope
    )
    asset_rows = store.fetch_all(
        "SELECT assets.*, sites.code AS site_code FROM assets JOIN sites"
        " ON sites.id = assets.site_id WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY sites.code, assets.code",
        scope,
    )
    link_rows = store.fetch_all(
        "SELECT asset_links.*, parent.code AS parent_code, child.code AS child_code"
        " FROM asset_links JOIN assets parent ON parent.id = asset_links.parent_asset_id"
        " JOIN assets child ON child.id = asset_links.child_asset_id"
        " JOIN sites ON sites.id = parent.site_id"
        " WHERE (? IS NULL OR sites.code = ?) ORDER BY asset_links.code",
        scope,
    )
    meter_rows = store.fetch_all(
        "SELECT meters.* FROM meters JOIN sites ON sites.id = meters.site_id"
        " WHERE meters.kind IN ('generation', 'export', 'import')"
        " AND (? IS NULL OR sites.code = ?) ORDER BY meters.code",
        scope,
    )
    from_stamp, to_stamp = f"{start.isoformat()}T00:00:00Z", f"{end.isoformat()}T00:00:00Z"
    reading_rows = store.fetch_all(
        "SELECT readings.meter_id, readings.at, readings.cumulative_wh,"
        " readings.quality, readings.is_reset, meters.code AS meter_code,"
        " meters.kind AS meter_kind, meters.asset_id, meters.site_id,"
        " meters.multiplier FROM readings"
        " JOIN meters ON meters.id = readings.meter_id"
        " JOIN sites ON sites.id = meters.site_id"
        " WHERE meters.kind IN ('generation', 'export', 'import')"
        " AND (? IS NULL OR sites.code = ?)"
        " AND readings.at <= ? AND (readings.at > ? OR readings.at ="
        " (SELECT MAX(prior.at) FROM readings AS prior"
        " WHERE prior.meter_id = readings.meter_id AND prior.at <= ?))"
        " ORDER BY meters.id, readings.at",
        (site_code, site_code, to_stamp, from_stamp, from_stamp),
    )
    own = [
        item for item in intervals(reading_rows) if from_stamp < str(item["ends_at"]) <= to_stamp
    ]
    by_asset: dict[int, list[Payload]] = {}
    by_site_kind: dict[tuple[int, str], list[Payload]] = {}
    for item in own:
        if item["asset_id"] is not None:
            by_asset.setdefault(int(item["asset_id"]), []).append(item)
        by_site_kind.setdefault((int(item["site_id"]), str(item["meter_kind"])), []).append(item)
    meters_by_asset: dict[int, list[Row]] = {}
    export_meters_by_site: dict[int, list[str]] = {}
    for meter in meter_rows:
        if meter["kind"] == "generation" and meter["asset_id"] is not None:
            meters_by_asset.setdefault(int(meter["asset_id"]), []).append(meter)
        if meter["kind"] == "export":
            export_meters_by_site.setdefault(int(meter["site_id"]), []).append(str(meter["code"]))
    assets_by_id = {int(row["id"]): row for row in asset_rows}
    children_of: dict[int, dict[int, Payload]] = {}
    excluded_of: dict[int, list[Payload]] = {}
    parents_of_child: dict[int, set[int]] = {}
    linked_children: set[int] = set()
    for link in link_rows:
        parent = assets_by_id.get(int(link["parent_asset_id"]))
        child = assets_by_id.get(int(link["child_asset_id"]))
        if parent is None or child is None or parent["kind"] != "inverter":
            continue
        if link["kind"] in INPUT_LINK_KINDS and child["kind"] == "solar_array":
            linked_children.add(int(child["id"]))
            parents_of_child.setdefault(int(child["id"]), set()).add(int(parent["id"]))
            entry = children_of.setdefault(int(parent["id"]), {}).setdefault(
                int(child["id"]),
                {
                    "asset_id": int(child["id"]),
                    "asset": child["code"],
                    "status": child["status"],
                    "rated_power_w": int(child["rated_power_w"]),
                    "links": [],
                    "link_kinds": [],
                    "meters": [str(m["code"]) for m in meters_by_asset.get(int(child["id"]), [])],
                    "retired_meter": any(
                        m["status"] == "retired" for m in meters_by_asset.get(int(child["id"]), [])
                    ),
                    "intervals": by_asset.get(int(child["id"]), []),
                },
            )
            entry["links"].append((str(link["valid_from"]), link["valid_to"]))
            entry["link_kinds"].append(str(link["kind"]))
        else:
            excluded_of.setdefault(int(parent["id"]), []).append(
                {
                    "asset": child["code"],
                    "kind": child["kind"],
                    "link_kind": link["kind"],
                    "reason": "not_solar_dc_input",
                }
            )
    shared = {child for child, parents in parents_of_child.items() if len(parents) > 1}
    window_seconds = (end - start).days * 86_400
    entries: list[Payload] = []
    excluded_inverters: list[Payload] = []
    for row in asset_rows:
        if row["kind"] != "inverter":
            continue
        if row["status"] not in INSTALLED_STATUSES:
            excluded_inverters.append(
                {"inverter": row["code"], "site": row["site_code"], "status": row["status"]}
            )
            continue
        children = sorted(
            children_of.get(int(row["id"]), {}).values(), key=lambda c: str(c["asset"])
        )
        entries.append(
            inverter_entry(
                row,
                children=children,
                output_own=by_asset.get(int(row["id"]), []),
                output_meters=[str(m["code"]) for m in meters_by_asset.get(int(row["id"]), [])],
                output_retired_meter=any(
                    m["status"] == "retired" for m in meters_by_asset.get(int(row["id"]), [])
                ),
                excluded_inputs=sorted(
                    excluded_of.get(int(row["id"]), []), key=lambda x: str(x["asset"])
                ),
                shared_children=shared,
                from_stamp=from_stamp,
                to_stamp=to_stamp,
                window_seconds=window_seconds,
                min_efficiency_bp=min_efficiency_bp,
                clip_threshold_bp=clip_threshold_bp,
            )
        )
    site_entries = []
    for site in site_rows:
        site_id = int(site["id"])
        unlinked = [
            str(row["code"])
            for row in asset_rows
            if int(row["site_id"]) == site_id
            and row["kind"] == "solar_array"
            and row["status"] in INSTALLED_STATUSES
            and int(row["id"]) not in linked_children
        ]
        site_entries.append(
            site_entry(
                site,
                [e for e in entries if e["site"] == site["code"]],
                by_site_kind.get((site_id, "export"), []),
                by_site_kind.get((site_id, "import"), []),
                export_meters_by_site.get(site_id, []),
                unlinked,
                from_stamp,
                to_stamp,
            )
        )
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "site": site_code,
        "min_efficiency_bp": min_efficiency_bp,
        "clip_threshold_bp": clip_threshold_bp,
        "worst_limit": worst,
        "window_days": (end - start).days,
        "rules": {
            "window": "(from, to] by interval end reading; dates are UTC days",
            "dc_input": "generation meters on solar arrays wired directly"
            " under the inverter (string_of/combiner_of), link-valid only",
            "ac_output": "generation meters on the inverter asset itself",
            "efficiency": "ac_output_wh*10000/dc_input_wh bp half-up, unclamped",
            "judged": "both sides metered, dc>0, no partial reason;"
            " breach compares the exact fraction, threshold passes",
            "export_capture": "export_wh/ac_output_wh bp; self-consumption"
            " and non-inverter generation move it, not pure efficiency",
            "clipping": "suspect windows at/above clip threshold of rated;"
            " dc above AC capacity is an upper bound, loss not observable",
            "snapshot": "current rated power/status; link validity is dated",
            "fails_on": "judged inverter efficiency below min_efficiency_bp",
        },
        "sites": site_entries,
        "inverters": entries,
        "excluded_inverters": excluded_inverters,
        **verdict(entries, site_entries, worst, len(excluded_inverters)),
    }
