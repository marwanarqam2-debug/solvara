"""Grid interconnection requests and their queue positions.

A request is one applicant's claim on a point of interconnection in
one study cluster: nameplate capacity, the export it asks the grid
to accept (never above nameplate, refused rather than clamped),
voltage, submission date and target commercial-operation date.
Queue position is derived, never stored: live requests in a cluster
order by submission date then code, so a withdrawal or rejection
re-numbers the queue behind it with no counter to drift. Entering
the queue needs a paid application deposit; entering study needs a
feasibility study on file; the agreement and connected states are
reached only through an executed agreement and finished milestones,
and withdrawal only through an approved withdrawal record.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import require_positive

TECHNOLOGIES = ("solar", "wind", "storage", "hybrid", "hydro", "geothermal", "other")
REQUEST_STATUSES = (
    "draft",
    "submitted",
    "in_study",
    "agreement",
    "connected",
    "withdrawn",
    "rejected",
)
REQUEST_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("submitted", "rejected"),
    "submitted": ("in_study", "rejected"),
    "in_study": ("agreement", "rejected"),
    "agreement": ("connected",),
    "connected": (),
    "withdrawn": (),
    "rejected": (),
}
# Statuses that hold a queue position in their cluster.
QUEUED_STATUSES = ("submitted", "in_study", "agreement")
LIVE_STATUSES = ("draft", *QUEUED_STATUSES)

_SELECT = (
    "SELECT ix_requests.*, sites.code AS site_code,"
    " sites.status AS site_status FROM ix_requests"
    " JOIN sites ON sites.id = ix_requests.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "applicant",
    "technology",
    "capacity_w",
    entity.kw_field("capacity_kw", "capacity_w"),
    "export_w",
    entity.kw_field("export_kw", "export_w"),
    "voltage_tenths_kv",
    entity.tenths_field("voltage_kv", "voltage_tenths_kv"),
    "poi_name",
    "cluster",
    "submitted_on",
    "target_cod_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
request_row = entity.row_lookup(
    _SELECT, "ix_requests", "interconnection request", "ix_request_not_found"
)
require_live_request = entity.status_guard(
    request_row,
    "interconnection request",
    forbidden={
        "withdrawn": ("ix_request_withdrawn", "is withdrawn"),
        "rejected": ("ix_request_rejected", "is rejected"),
        "connected": ("ix_request_connected", "is already connected"),
    },
)


def queue_position(store: Store, row: Row) -> tuple[int | None, int]:
    """(1-based position in cluster, export watts queued ahead)."""
    if row["status"] not in QUEUED_STATUSES:
        return None, 0
    ahead = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS n, COALESCE(SUM(export_w), 0) AS watts"
            " FROM ix_requests WHERE cluster = ?"
            " AND status IN ('submitted','in_study','agreement')"
            " AND (submitted_on < ? OR (submitted_on = ? AND code < ?))",
            (row["cluster"], row["submitted_on"], row["submitted_on"], row["code"]),
        )
    )
    return int(ahead["n"]) + 1, int(ahead["watts"])


def present_request(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    position, ahead_w = queue_position(store, row)
    presented["queue_position"] = position
    presented["export_ahead_w"] = ahead_w
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ix_studies WHERE request_id = ?"
            "   AND status IN ('planned','in_progress')) AS open_studies,"
            " (SELECT COUNT(*) FROM ix_studies WHERE request_id = ?"
            "   AND status = 'completed') AS completed_studies,"
            " (SELECT COALESCE(SUM(amount_cents), 0) FROM ix_deposits"
            "   WHERE request_id = ? AND status = 'due') AS deposits_due,"
            " (SELECT COALESCE(SUM(amount_cents), 0) FROM ix_deposits"
            "   WHERE request_id = ? AND status = 'paid') AS deposits_paid,"
            " (SELECT COALESCE(SUM(estimated_cents), 0) FROM ix_upgrades"
            "   WHERE request_id = ? AND status != 'cancelled')"
            "   AS upgrades_estimated,"
            " (SELECT COUNT(*) FROM ix_milestones WHERE request_id = ?"
            "   AND status = 'pending' AND due_on < ?) AS overdue_milestones,"
            " (SELECT COUNT(*) FROM ix_agreements WHERE request_id = ?"
            "   AND status = 'executed') AS executed_agreements",
            (row["id"],) * 5 + (row["id"], now_utc().date().isoformat(), row["id"]),
        )
    )
    presented.update(
        entity.int_totals(
            totals,
            "open_studies",
            "completed_studies",
            "overdue_milestones",
            "executed_agreements",
        )
    )
    presented["deposits_due_cents"] = int(totals["deposits_due"])
    presented["deposits_paid_cents"] = int(totals["deposits_paid"])
    presented["upgrades_estimated_cents"] = int(totals["upgrades_estimated"])
    return presented


get_request = entity.derived_presenter(request_row, present_request)
list_requests = entity.presenting_lister(
    "list_requests",
    _SELECT,
    _SPEC,
    "ix_requests.cluster, ix_requests.submitted_on, ix_requests.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("cluster", "ix_requests.cluster", validate.name_filter("cluster")),
        ("status", "ix_requests.status", validate.choice_filter(REQUEST_STATUSES, "status")),
        (
            "technology",
            "ix_requests.technology",
            validate.choice_filter(TECHNOLOGIES, "technology"),
        ),
    ),
    get_request,
)


def add_request(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    applicant: str,
    technology: str,
    capacity_w: int,
    export_w: int,
    voltage_tenths_kv: int,
    poi_name: str,
    cluster: str,
    submitted_on: str,
    target_cod_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    applicant = validate.require_name(applicant, "applicant")
    technology = validate.require_choice(technology, TECHNOLOGIES, "technology")
    require_positive(capacity_w, "capacity")
    require_positive(export_w, "export")
    if export_w > capacity_w:
        raise errors.ValidationError(
            "export may not exceed nameplate capacity; refused, not clamped",
            code="export_above_capacity",
        )
    require_positive(voltage_tenths_kv, "voltage")
    poi_name = validate.require_name(poi_name, "poi_name")
    cluster = validate.require_name(cluster, "cluster")
    submitted = parse_day(submitted_on, "submitted_on").isoformat()
    target = parse_day(target_cod_on, "target_cod_on").isoformat()
    if target <= submitted:
        raise errors.ValidationError(
            "target_cod_on must fall after submitted_on", code="target_cod_not_after"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM ix_requests WHERE site_id = ? AND cluster = ?"
            " AND poi_name = ? AND status IN ('draft','submitted','in_study','agreement')",
            (site["id"], cluster, poi_name),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already queues {clash['code']} at {poi_name}"
                f" in cluster {cluster}",
                code="ix_request_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="ix_requests",
            label="interconnection request",
            values={
                "code": code,
                "site_id": site["id"],
                "applicant": applicant,
                "technology": technology,
                "capacity_w": capacity_w,
                "export_w": export_w,
                "voltage_tenths_kv": voltage_tenths_kv,
                "poi_name": poi_name,
                "cluster": cluster,
                "submitted_on": submitted,
                "target_cod_on": target,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="ixrequest.add",
            entity="ix_request",
            detail=f"{technology} {export_w}W at {poi_name} cluster {cluster}",
            present_row=lambda s, c: get_request(s, c),
        )


def _status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "submitted":
            paid = store.fetch_one(
                "SELECT code FROM ix_deposits WHERE request_id = ?"
                " AND kind = 'application' AND status = 'paid' LIMIT 1",
                (row["id"],),
            )
            if paid is None:
                raise errors.ConflictError(
                    f"request {code} has no paid application deposit;"
                    " it cannot take a queue position",
                    code="ix_deposit_unpaid",
                )
        if target == "in_study":
            study = store.fetch_one(
                "SELECT code FROM ix_studies WHERE request_id = ?"
                " AND kind = 'feasibility'"
                " AND status IN ('planned','in_progress','completed') LIMIT 1",
                (row["id"],),
            )
            if study is None:
                raise errors.ConflictError(
                    f"request {code} has no feasibility study on file",
                    code="ix_study_missing",
                )
        if target == "agreement":
            agreement = store.fetch_one(
                "SELECT code FROM ix_agreements WHERE request_id = ?"
                " AND status = 'executed' LIMIT 1",
                (row["id"],),
            )
            if agreement is None:
                raise errors.ConflictError(
                    f"request {code} reaches agreement only through an" " executed agreement",
                    code="ix_agreement_missing",
                )
        if target == "connected":
            open_milestone = store.fetch_one(
                "SELECT code FROM ix_milestones WHERE request_id = ?"
                " AND status IN ('pending','missed') ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if open_milestone is not None:
                raise errors.ConflictError(
                    f"request {code} still has open milestone {open_milestone['code']}",
                    code="ix_milestones_open",
                )
            open_upgrade = store.fetch_one(
                "SELECT code FROM ix_upgrades WHERE request_id = ?"
                " AND status IN ('planned','in_progress') ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if open_upgrade is not None:
                raise errors.ConflictError(
                    f"request {code} still has open upgrade {open_upgrade['code']}",
                    code="ix_upgrades_open",
                )

    return guard


def set_request_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, REQUEST_STATUSES, "status")
    if target == "withdrawn":
        raise errors.ConflictError(
            f"request {code} withdraws only through an approved withdrawal record",
            code="ix_use_withdrawal",
        )
    return entity.lifecycle_status(
        store,
        actor,
        table="ix_requests",
        label="interconnection request",
        lookup=request_row,
        code=code,
        target=target,
        transitions=REQUEST_TRANSITIONS,
        audit_action="ixrequest.status",
        entity="ix_request",
        present_row=lambda s, c, _row: get_request(s, c),
        guard=_status_guard(store, code, target),
    )
