"""CLI for asset topology links and hierarchy reports."""

from __future__ import annotations

import argparse
from typing import cast

from solvara import cli_common as cc
from solvara import topology, topology_reports
from solvara.render import Payload, table
from solvara.store import Store

_LINK: cc.Columns = [
    "code",
    "site",
    "parent",
    "parent_kind",
    "child",
    "child_kind",
    "kind",
    "valid_from",
    "valid_to",
    "status",
    "child_subtree_assets",
    "child_subtree_rated_w",
    "parent_children_count",
]
_E, _L, _A, _C = cc.entity_handler, cc.list_handler, cc.arg, cc.CODE_ARG


def _tree_lines(report: Payload) -> list[str]:
    lines = [
        f"site {report['site']}: {report['asset_count']} assets,"
        f" {report['link_count']} active links, {report['root_count']} roots,"
        f" max depth {report['max_depth']},"
        f" {report['total_rated_w']} W total rated,"
        f" {report['orphan_count']} orphan operating assets"
    ]

    def walk(node: Payload, indent: str) -> None:
        via = f" via {node['via_kind']} ({node['via_link']})" if node["via_kind"] else ""
        flag = " ORPHAN" if node["orphan"] else ""
        lines.append(
            f"{indent}{node['asset']} [{node['kind']}/{node['status']}]"
            f" {node['rated_w']} W, subtree {node['subtree_rated_w']} W"
            f" over {node['subtree_assets']} assets{via}{flag}"
        )
        for child in cast("list[Payload]", node["children"]):
            walk(child, indent + "  ")

    for root in cast("list[Payload]", report["roots"]):
        walk(root, "")
    return lines


def _tree(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = topology_reports.site_tree(store, site_code=args.site)
    return {"tree": report}, _tree_lines(report), 1 if report["orphan_count"] else 0


def _orphans(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = topology_reports.site_orphans(store, site_code=args.site)
    rows = cast("list[Payload]", report["orphans"])
    scope = f"site {report['site']}" if report["site"] else "fleet"
    lines = [
        f"{scope}: {report['orphan_count']} orphan operating assets"
        f" ({report['orphan_rated_w']} W) across {report['sites_checked']} sites"
    ]
    lines += table(rows, ["asset", "kind", "status", "rated_w", "site"])
    return {"report": report}, lines, 1 if report["orphan_count"] else 0


def _path(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = topology_reports.asset_path(store, asset_code=args.asset)
    steps = cast("list[Payload]", report["path"])
    rendered = " -> ".join(
        f"{step['asset']} ({step['via_kind']})" if step["via_kind"] else str(step["asset"])
        for step in steps
    )
    lines = [
        f"asset {report['asset']} at {report['site']}: depth {report['depth']},"
        f" root {report['root']}, {report['children_count']} children"
        + (" ORPHAN" if report["orphan"] else ""),
        rendered,
    ]
    return {"path": report}, lines, 1 if report["orphan"] else 0


def register(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "topology",
        "asset hierarchy links and reports",
        (
            (
                "link",
                "link a child asset under a parent asset",
                _E(
                    "link",
                    _LINK,
                    lambda a, s, u: topology.add_link(
                        s,
                        u,
                        code=a.code,
                        parent_code=a.parent,
                        child_code=a.child,
                        kind=a.kind,
                        valid_from=a.valid_from,
                        note=a.note or "",
                    ),
                ),
                (
                    _C,
                    _A("--parent", required=True),
                    _A("--child", required=True),
                    _A("--kind", choices=topology.LINK_KINDS, required=True),
                    _A("--valid-from", required=True),
                    cc.NOTE_ARG,
                ),
            ),
            (
                "unlink",
                "end an active link, freeing the child",
                _E(
                    "link",
                    _LINK,
                    lambda a, s, u: topology.end_link(s, u, a.code, valid_to=a.valid_to),
                ),
                (_C, _A("--valid-to", required=True)),
            ),
            (
                "list",
                "list topology links",
                _L(
                    "links",
                    _LINK,
                    lambda a, s: topology.list_links(
                        s,
                        site_code=a.site,
                        parent_code=a.parent,
                        child_code=a.child,
                        kind=a.kind,
                        status=a.status,
                        as_of=a.as_of,
                    ),
                ),
                (
                    _A("--site"),
                    _A("--parent"),
                    _A("--child"),
                    _A("--kind", choices=topology.LINK_KINDS),
                    _A("--status", choices=topology.LINK_STATUSES),
                    _A("--as-of"),
                ),
            ),
            (
                "show",
                "show one topology link",
                cc.read_handler("link", _LINK, lambda a, s: topology.get_link(s, a.code)),
                (_C,),
            ),
            ("tree", "site hierarchy with subtree rated rollups", _tree, (cc.SITE_ARG,)),
            (
                "path",
                "path from an asset to its root",
                _path,
                (_A("asset"),),
            ),
            (
                "orphans",
                "operating assets wired into nothing (one site or fleet)",
                _orphans,
                (_A("--site"),),
            ),
        ),
    )
