"""Second-life reporting: intake, production and commercial.

Each report derives from the same presenters ``show`` uses, so a
report row and a shown entity can never disagree, and carries the
negative flag the CLI exits 1 on: ungraded or reject packs and open
critical incidents at intake, batches below target or lines with
open work in production, and expired-but-live cover, open claims
or open critical incidents commercially.
"""

from __future__ import annotations

from solvara import entity, sites
from solvara import secondlife_commercial as commercial
from solvara import secondlife_ops as ops
from solvara import secondlife_packs as packs
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today


def intake_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    rows: list[Payload] = [
        {
            "pack": p["code"],
            "site": p["site"],
            "chemistry": p["chemistry"],
            "status": p["status"],
            "grade": p["grade"],
            "soh_bp": p["soh_bp"],
            "usable_module_count": p["usable_module_count"],
            "usable_capacity_wh": p["usable_wh"],
            "open_incident_count": p["open_incident_count"],
        }
        for p in packs.list_packs(store, site_code=site_code)
    ]
    incidents = commercial.list_incidents(store)
    critical = sum(1 for i in incidents if i["severity"] == "critical" and i["status"] != "closed")
    concern = critical > 0 or any(
        r["status"] in ("received", "quarantine", "testing") for r in rows
    )
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "pack_count": len(rows),
        "graded_count": entity.count_where(rows, "status", "graded"),
        "rejected_count": entity.count_where(rows, "status", "rejected"),
        "usable_capacity_wh": entity.total_of(rows, "usable_capacity_wh"),
        "open_critical_incidents": critical,
        "has_intake_concern": concern,
        "packs": rows,
    }


def production_report(store: Store, *, as_of: str | None = None) -> Payload:
    lines: list[Payload] = [
        {
            "line": line["code"],
            "site": line["site"],
            "process": line["process"],
            "status": line["status"],
            "open_batch_count": line["open_batch_count"],
            "certified_batch_count": line["certified_batch_count"],
            "allocated_module_count": line["allocated_module_count"],
        }
        for line in ops.list_lines(store)
    ]
    batches: list[Payload] = [
        {
            "batch": b["code"],
            "line": b["line"],
            "application": b["application"],
            "status": b["status"],
            "module_count": b["module_count"],
            "usable_capacity_wh": b["usable_capacity_wh"],
            "target_capacity_wh": b["target_capacity_wh"],
            "target_met": b["target_met"],
        }
        for b in ops.list_batches(store)
    ]
    concern = any(b["status"] == "in_progress" and not b["target_met"] for b in batches) or any(
        line["status"] == "maintenance" and int(line["open_batch_count"]) > 0 for line in lines
    )
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "line_count": len(lines),
        "batch_count": len(batches),
        "certified_count": entity.count_where(batches, "status", "certified"),
        "usable_capacity_wh": entity.total_of(batches, "usable_capacity_wh"),
        "has_production_concern": concern,
        "lines": lines,
        "batches": batches,
    }


def commercial_report(store: Store, *, as_of: str | None = None) -> Payload:
    day = day_or_today(as_of, "as_of")
    deployments: list[Payload] = [
        {
            "deployment": d["code"],
            "batch": d["batch"],
            "customer": d["customer"],
            "status": d["status"],
            "contracted_capacity_wh": d["contracted_capacity_wh"],
            "active_contract_count": d["active_contract_count"],
            "active_warranty_count": d["active_warranty_count"],
            "open_incident_count": d["open_incident_count"],
        }
        for d in commercial.list_deployments(store)
    ]
    contracts: list[Payload] = [
        {
            "contract": c["code"],
            "deployment": c["deployment"],
            "kind": c["kind"],
            "status": c["status"],
            "ends_on": c["ends_on"],
            "total_value_cents": c["total_value_cents"],
            "expired_live": c["status"] in ("active", "suspended") and str(c["ends_on"]) <= day,
        }
        for c in commercial.list_contracts(store)
    ]
    warranties: list[Payload] = [
        {
            "warranty": w["code"],
            "deployment": w["deployment"],
            "status": w["status"],
            "ends_on": w["ends_on"],
            "remaining_claim_cents": w["remaining_claim_cents"],
            "open_claim_count": w["open_claim_count"],
            "expired_live": w["status"] in ("active", "suspended") and str(w["ends_on"]) <= day,
        }
        for w in commercial.list_warranties(store)
    ]
    incidents = commercial.list_incidents(store)
    critical = sum(
        1
        for i in incidents
        if i["severity"] == "critical" and i["status"] != "closed" and i["deployment"] is not None
    )
    concern = (
        critical > 0
        or any(bool(r["expired_live"]) for r in contracts + warranties)
        or any(int(w["open_claim_count"]) > 0 for w in warranties)
    )
    return {
        "as_of": day,
        "deployment_count": len(deployments),
        "active_deployment_count": entity.count_where(deployments, "status", "active"),
        "contract_value_cents": entity.total_of(
            [c for c in contracts if c["status"] == "active"], "total_value_cents"
        ),
        "open_claim_count": entity.total_of(warranties, "open_claim_count"),
        "open_critical_incidents": critical,
        "has_commercial_concern": concern,
        "deployments": deployments,
        "contracts": contracts,
        "warranties": warranties,
    }
