"""Asset hierarchy: string/inverter topology links between assets.

A link states that one asset feeds or hangs off another at the same
site: solar strings under an inverter, a sub-inverter under a central
inverter or battery system, combiner inputs, transformer feeds, and
auxiliary attachments. The kind matrix below is the whole electrical
vocabulary the four asset kinds support; anything outside it is
refused rather than recorded as plausible-looking nonsense.

Hierarchy rules, all checked inside the write transaction:

- no self-links, and no cycles (the parent's ancestor chain, over
  active links of every kind, must not contain the child);
- a child has at most one active parent per link kind, so a string
  feeds exactly one inverter at a time, while still allowing one
  parent of each other kind (an aux feed beside its string link);
- parent and child sit at the same site, and neither is
  decommissioned;
- validity is a half-open date window: a new link for a child and
  kind must not overlap the window of an ended link of that kind,
  so the recorded history of who fed whom never double-books a day.
  Ending a link stamps its ``valid_to`` and frees the child to be
  re-linked from that day onward.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.assets import get_asset_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day

LINK_KINDS = ("string_of", "inverter_of", "combiner_of", "transformer_of", "aux_of")
LINK_STATUSES = ("active", "ended")

# kind -> (child asset kinds, parent asset kinds). ``aux_of`` is the
# deliberate escape hatch for auxiliary loads and supplies, which may
# attach any asset to any host; the electrical kinds stay strict.
LINK_MATRIX: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "string_of": (("solar_array",), ("inverter", "solar_array")),
    "inverter_of": (("inverter",), ("inverter", "battery")),
    "combiner_of": (("solar_array", "inverter"), ("inverter",)),
    "transformer_of": (("inverter", "wind_turbine"), ("inverter",)),
    "aux_of": (
        ("solar_array", "wind_turbine", "battery", "inverter"),
        ("solar_array", "wind_turbine", "battery", "inverter"),
    ),
}

_SELECT = (
    "SELECT asset_links.*, parent.code AS parent_code,"
    " parent.kind AS parent_kind, parent.status AS parent_status,"
    " child.code AS child_code, child.kind AS child_kind,"
    " child.status AS child_status, sites.code AS site_code"
    " FROM asset_links"
    " JOIN assets parent ON parent.id = asset_links.parent_asset_id"
    " JOIN assets child ON child.id = asset_links.child_asset_id"
    " JOIN sites ON sites.id = parent.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("parent", "parent_code"),
    ("parent_kind", "parent_kind"),
    ("child", "child_code"),
    ("child_kind", "child_kind"),
    "kind",
    "valid_from",
    "valid_to",
    "status",
    "created_by",
    "note",
)
link_row = entity.row_lookup(_SELECT, "asset_links", "asset link")


def _check_compatible(kind: str, parent: Row, child: Row) -> None:
    child_kinds, parent_kinds = LINK_MATRIX[kind]
    if child["kind"] not in child_kinds or parent["kind"] not in parent_kinds:
        raise ConflictError(
            f"a {child['kind']} cannot be {kind} a {parent['kind']};"
            f" {kind} links {'/'.join(child_kinds)} under {'/'.join(parent_kinds)}",
            code="incompatible_link",
        )


def _check_live(asset: Row, role: str) -> None:
    if asset["status"] == "decommissioned":
        raise ConflictError(
            f"{role} asset {asset['code']} is decommissioned and cannot be linked",
            code="asset_decommissioned",
        )


def ancestor_ids(store: Store, asset_id: int) -> set[int]:
    """Every asset reachable by walking active child->parent links up."""
    seen: set[int] = set()
    frontier = [asset_id]
    while frontier:
        current = frontier.pop()
        rows = store.fetch_all(
            "SELECT parent_asset_id FROM asset_links"
            " WHERE child_asset_id = ? AND status = 'active'",
            (current,),
        )
        for row in rows:
            parent_id = int(row["parent_asset_id"])
            if parent_id not in seen:
                seen.add(parent_id)
                frontier.append(parent_id)
    return seen


def _check_child_free(store: Store, child: Row, kind: str, valid_from: str) -> None:
    """One active parent per kind, and no overlap with ended windows."""
    active = store.fetch_one(
        "SELECT code, parent_asset_id FROM asset_links"
        " WHERE child_asset_id = ? AND kind = ? AND status = 'active'",
        (child["id"], kind),
    )
    if active is not None:
        raise ConflictError(
            f"asset {child['code']} already has an active {kind} parent"
            f" via link {active['code']}; end it before re-linking",
            code="link_exists",
        )
    # The new window is [valid_from, infinity): it overlaps an ended
    # window exactly when it starts before that window ends.
    overlapped = store.fetch_one(
        "SELECT code FROM asset_links WHERE child_asset_id = ? AND kind = ?"
        " AND status = 'ended' AND ? < valid_to LIMIT 1",
        (child["id"], kind, valid_from),
    )
    if overlapped is not None:
        raise ConflictError(
            f"link from {valid_from} overlaps ended {kind} link"
            f" {overlapped['code']} for asset {child['code']}",
            code="link_overlap",
        )


def add_link(
    store: Store,
    actor: str,
    *,
    code: str,
    parent_code: str,
    child_code: str,
    kind: str,
    valid_from: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, LINK_KINDS, "kind")
    starts = parse_day(valid_from, "valid_from")
    note = validate.optional_text(note, "note")
    if parent_code.strip() == child_code.strip():
        raise ValidationError(f"asset {parent_code} cannot be its own parent", code="self_link")
    with store.transaction():
        parent = get_asset_row(store, parent_code)
        child = get_asset_row(store, child_code)
        if int(parent["site_id"]) != int(child["site_id"]):
            raise ValidationError(
                f"parent {parent_code} and child {child_code} are at"
                " different sites; topology links stay within one site",
                code="asset_site_mismatch",
            )
        _check_compatible(kind, parent, child)
        _check_live(parent, "parent")
        _check_live(child, "child")
        entity.require_unique_code(store, "asset_links", code, "asset link")
        _check_child_free(store, child, kind, starts.isoformat())
        if int(child["id"]) in ancestor_ids(store, int(parent["id"])):
            raise ConflictError(
                f"linking {child_code} under {parent_code} would close"
                " a cycle in the asset hierarchy",
                code="link_cycle",
            )
        entity.insert_coded_row(
            store,
            actor,
            table="asset_links",
            values={
                "code": code,
                "parent_asset_id": parent["id"],
                "child_asset_id": child["id"],
                "kind": kind,
                "valid_from": starts.isoformat(),
                "valid_to": None,
                "status": "active",
                "created_by": actor,
                "note": note,
            },
            audit_action="topology.link",
            entity="asset_link",
            detail=f"{child_code} {kind} {parent_code} from {starts}",
        )
        return entity.present(link_row(store, code), _SPEC)


def end_link(store: Store, actor: str, code: str, *, valid_to: str) -> Payload:
    """End an active link; the child is free to re-link afterwards."""
    ends = parse_day(valid_to, "valid_to")
    with store.transaction():
        row = link_row(store, code)
        entity.require_status_change("asset link", code, str(row["status"]), "ended")
        if row["status"] != "active":
            raise ConflictError(
                f"asset link {code} cannot move from {row['status']} to ended",
                code="bad_transition",
            )
        if ends <= parse_day(str(row["valid_from"])):
            raise ValidationError(
                f"valid_to {ends} must be after valid_from {row['valid_from']}",
                code="bad_period",
            )
        store.execute(
            "UPDATE asset_links SET status = 'ended', valid_to = ?," " updated_at = ? WHERE id = ?",
            (ends.isoformat(), format_instant(now_utc()), row["id"]),
        )
        store.audit(
            actor,
            "topology.unlink",
            "asset_link",
            code,
            f"{row['child_code']} {row['kind']} {row['parent_code']} until {ends}",
        )
        return entity.present(link_row(store, code), _SPEC)


def get_link(store: Store, code: str) -> Payload:
    """One link with the child's subtree rollup and parent fan-out."""
    from solvara import topology_reports

    row = link_row(store, code)
    result = entity.present(row, _SPEC)
    child = topology_reports.asset_subtree(store, asset_code=str(row["child_code"]))
    parent = topology_reports.asset_subtree(store, asset_code=str(row["parent_code"]))
    result["child_subtree_assets"] = child["subtree_assets"]
    result["child_subtree_rated_w"] = child["subtree_rated_w"]
    result["parent_children_count"] = parent["children_count"]
    result["child_parents_count"] = child["parents_count"]
    return result


_list_links = entity.lister(
    "list_links",
    _SELECT,
    _SPEC,
    "asset_links.valid_from, asset_links.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("parent_code", "parent.code", validate.optional_code),
        ("child_code", "child.code", validate.optional_code),
        ("kind", "asset_links.kind", validate.choice_filter(LINK_KINDS, "kind")),
        ("status", "asset_links.status", validate.choice_filter(LINK_STATUSES, "status")),
    ),
)


def list_links(
    store: Store,
    *,
    site_code: str | None = None,
    parent_code: str | None = None,
    child_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[Payload]:
    """List links, optionally only those in force on a date.

    A link is in force on ``as_of`` when its half-open validity
    window covers the date, whether it is still active or has since
    ended: the historical wiring on that day, exactly as recorded.
    """
    rows = _list_links(
        store,
        site_code=site_code,
        parent_code=parent_code,
        child_code=child_code,
        kind=kind,
        status=status,
    )
    if as_of is None:
        return rows
    day = parse_day(as_of, "as_of").isoformat()
    return [
        row
        for row in rows
        if str(row["valid_from"]) <= day and (row["valid_to"] is None or day < str(row["valid_to"]))
    ]
