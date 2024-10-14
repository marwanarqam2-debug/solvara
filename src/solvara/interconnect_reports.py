"""Interconnection queue reporting.

One batched pass: queued requests in cluster order with their
derived positions and export ahead, plus grouped counts of overdue
deposits, overdue milestones and stale studies joined in SQL — no
per-request follow-up queries. The report is a negative answer
(exit 1) when anything is overdue or stale, or a withdrawn request
still holds paid deposits.
"""

from __future__ import annotations

from solvara import sites, validate
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today


def queue_report(
    store: Store,
    *,
    site_code: str | None = None,
    cluster: str | None = None,
    as_of: str | None = None,
) -> Payload:
    day = day_or_today(as_of, "as_of")
    sites.require_site_filter(store, site_code)
    cluster = validate.name_filter("cluster")(cluster)
    rows: list[Payload] = []
    position_by_cluster: dict[str, int] = {}
    ahead_by_cluster: dict[str, int] = {}
    for row in store.fetch_all(
        "SELECT r.code, r.cluster, r.applicant, r.technology, r.status,"
        " r.export_w, r.submitted_on, r.target_cod_on, s.code AS site_code,"
        " (SELECT COUNT(*) FROM ix_deposits d WHERE d.request_id = r.id"
        "   AND d.status = 'due' AND d.due_on < ?) AS overdue_deposits,"
        " (SELECT COUNT(*) FROM ix_milestones m WHERE m.request_id = r.id"
        "   AND m.status = 'pending' AND m.due_on < ?) AS overdue_milestones,"
        " (SELECT COUNT(*) FROM ix_studies st WHERE st.request_id = r.id"
        "   AND st.status = 'in_progress' AND st.due_on < ?) AS stale_studies,"
        " (SELECT COALESCE(SUM(amount_cents), 0) FROM ix_deposits d"
        "   WHERE d.request_id = r.id AND d.status = 'paid') AS deposits_paid"
        " FROM ix_requests r JOIN sites s ON s.id = r.site_id"
        " WHERE r.status IN ('submitted','in_study','agreement')"
        " AND (? IS NULL OR s.code = ?) AND (? IS NULL OR r.cluster = ?)"
        " ORDER BY r.cluster, r.submitted_on, r.code",
        (day, day, day, site_code, site_code, cluster, cluster),
    ):
        name = str(row["cluster"])
        position_by_cluster[name] = position_by_cluster.get(name, 0) + 1
        ahead = ahead_by_cluster.get(name, 0)
        rows.append(
            {
                "request": row["code"],
                "site": row["site_code"],
                "cluster": name,
                "queue_position": position_by_cluster[name],
                "applicant": row["applicant"],
                "technology": row["technology"],
                "status": row["status"],
                "export_w": int(row["export_w"]),
                "export_ahead_w": ahead,
                "submitted_on": row["submitted_on"],
                "target_cod_on": row["target_cod_on"],
                "overdue_deposits": int(row["overdue_deposits"]),
                "overdue_milestones": int(row["overdue_milestones"]),
                "stale_studies": int(row["stale_studies"]),
                "deposits_paid_cents": int(row["deposits_paid"]),
            }
        )
        ahead_by_cluster[name] = ahead + int(row["export_w"])
    held = store.fetch_one(
        "SELECT COUNT(DISTINCT r.id) AS n,"
        " COALESCE(SUM(d.amount_cents), 0) AS cents"
        " FROM ix_requests r JOIN ix_deposits d ON d.request_id = r.id"
        " JOIN sites s ON s.id = r.site_id"
        " WHERE r.status = 'withdrawn' AND d.status = 'paid'"
        " AND (? IS NULL OR s.code = ?) AND (? IS NULL OR r.cluster = ?)",
        (site_code, site_code, cluster, cluster),
    )
    withdrawn_holding = int(held["n"]) if held else 0
    concern = (
        any(
            int(r["overdue_deposits"]) or int(r["overdue_milestones"]) or int(r["stale_studies"])
            for r in rows
        )
        or withdrawn_holding > 0
    )
    return {
        "as_of": day,
        "request_count": len(rows),
        "cluster_count": len(position_by_cluster),
        "queued_export_w": sum(int(r["export_w"]) for r in rows),
        "overdue_deposit_count": sum(int(r["overdue_deposits"]) for r in rows),
        "overdue_milestone_count": sum(int(r["overdue_milestones"]) for r in rows),
        "stale_study_count": sum(int(r["stale_studies"]) for r in rows),
        "withdrawn_holding_deposits": withdrawn_holding,
        "withdrawn_held_cents": int(held["cents"]) if held else 0,
        "has_queue_concern": concern,
        "requests": rows,
    }
