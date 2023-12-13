"""Topology reports: site tree with rated rollups, paths, orphans.

The active links of one site form a forest that may share a child
between parents of different kinds, so rollups count each descendant
once per subtree (a set, not a path sum) and a shared child appears
under each of its parents in the rendered tree. Depth is the longest
root-to-asset chain. An orphan is an operating asset with no active
link in either direction: installed and running, but wired into
nothing the topology knows about. Planned or decommissioned assets
standing alone are not orphans; they are not expected to be wired yet
or any more.
"""

from __future__ import annotations

from solvara import entity
from solvara.assets import get_asset_row
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store

# Primary-parent preference when an asset has several parents: the
# electrical feed wins over an auxiliary attachment for path display.
_KIND_PRIORITY = {"string_of": 0, "inverter_of": 1, "combiner_of": 2, "transformer_of": 3}
_AUX_PRIORITY = 4


class _Graph:
    """Active-link adjacency for one site, loaded once per report."""

    def __init__(self, store: Store, site_id: int) -> None:
        self.assets: dict[int, Row] = {
            int(row["id"]): row
            for row in store.fetch_all(
                "SELECT * FROM assets WHERE site_id = ? ORDER BY code", (site_id,)
            )
        }
        self.children: dict[int, list[tuple[int, str, str]]] = {}
        self.parents: dict[int, list[tuple[int, str, str]]] = {}
        self.link_count = 0
        for link in store.fetch_all(
            "SELECT asset_links.* FROM asset_links"
            " JOIN assets ON assets.id = asset_links.parent_asset_id"
            " WHERE assets.site_id = ? AND asset_links.status = 'active'"
            " ORDER BY asset_links.code",
            (site_id,),
        ):
            parent_id = int(link["parent_asset_id"])
            child_id = int(link["child_asset_id"])
            self.children.setdefault(parent_id, []).append(
                (child_id, str(link["kind"]), str(link["code"]))
            )
            self.parents.setdefault(child_id, []).append(
                (parent_id, str(link["kind"]), str(link["code"]))
            )
            self.link_count += 1

    def is_orphan(self, asset_id: int) -> bool:
        asset = self.assets[asset_id]
        return (
            asset["status"] == "operating"
            and asset_id not in self.parents
            and asset_id not in self.children
        )

    def subtree_ids(self, root_id: int) -> set[int]:
        seen: set[int] = set()
        frontier = [root_id]
        while frontier:
            current = frontier.pop()
            if current in seen:
                continue
            seen.add(current)
            frontier.extend(child for child, _, _ in self.children.get(current, ()))
        return seen

    def depth_of(self, asset_id: int, memo: dict[int, int]) -> int:
        """Longest chain from a root down to this asset (root = 0)."""
        if asset_id not in memo:
            parents = self.parents.get(asset_id, ())
            memo[asset_id] = (
                0 if not parents else 1 + max(self.depth_of(p, memo) for p, _, _ in parents)
            )
        return memo[asset_id]

    def node(
        self, asset_id: int, depth: int, via_kind: str | None, via_link: str | None
    ) -> Payload:
        asset = self.assets[asset_id]
        members = self.subtree_ids(asset_id)
        return {
            "asset": asset["code"],
            "kind": asset["kind"],
            "status": asset["status"],
            "rated_w": int(asset["rated_power_w"]),
            "depth": depth,
            "via_kind": via_kind,
            "via_link": via_link,
            "orphan": self.is_orphan(asset_id),
            "subtree_assets": len(members),
            "subtree_rated_w": sum(int(self.assets[m]["rated_power_w"]) for m in members),
            "subtree_operating_w": sum(
                int(self.assets[m]["rated_power_w"])
                for m in members
                if self.assets[m]["status"] == "operating"
            ),
            "children": [
                self.node(child, depth + 1, kind, code)
                for child, kind, code in sorted(
                    self.children.get(asset_id, ()),
                    key=lambda entry: str(self.assets[entry[0]]["code"]),
                )
            ],
        }


def asset_subtree(store: Store, *, asset_code: str) -> Payload:
    """Subtree size and rated rollup under one asset, itself included."""
    asset = get_asset_row(store, asset_code)
    graph = _Graph(store, int(asset["site_id"]))
    members = graph.subtree_ids(int(asset["id"]))
    return {
        "asset": asset["code"],
        "subtree_assets": len(members),
        "subtree_rated_w": sum(int(graph.assets[m]["rated_power_w"]) for m in members),
        "children_count": len(graph.children.get(int(asset["id"]), ())),
        "parents_count": len(graph.parents.get(int(asset["id"]), ())),
    }


def site_tree(store: Store, *, site_code: str) -> Payload:
    site = get_site_row(store, site_code)
    graph = _Graph(store, int(site["id"]))
    roots = [asset_id for asset_id in graph.assets if asset_id not in graph.parents]
    memo: dict[int, int] = {}
    orphans = [graph.assets[a]["code"] for a in graph.assets if graph.is_orphan(a)]
    return {
        "site": site["code"],
        "asset_count": len(graph.assets),
        "link_count": graph.link_count,
        "root_count": len(roots),
        "max_depth": max((graph.depth_of(a, memo) for a in graph.assets), default=0),
        "total_rated_w": sum(int(a["rated_power_w"]) for a in graph.assets.values()),
        "operating_rated_w": sum(
            int(a["rated_power_w"]) for a in graph.assets.values() if a["status"] == "operating"
        ),
        "orphan_count": len(orphans),
        "orphans": sorted(orphans),
        "roots": [
            graph.node(root, 0, None, None)
            for root in sorted(roots, key=lambda a: str(graph.assets[a]["code"]))
        ],
    }


def site_orphans(store: Store, *, site_code: str | None = None) -> Payload:
    """Orphan operating assets at one site, or fleet-wide when omitted."""
    if site_code is not None:
        sites = [get_site_row(store, site_code)]
    else:
        sites = store.fetch_all("SELECT * FROM sites ORDER BY code")
    rows: list[Payload] = []
    for site in sites:
        graph = _Graph(store, int(site["id"]))
        rows.extend(
            {
                "asset": graph.assets[a]["code"],
                "kind": graph.assets[a]["kind"],
                "status": graph.assets[a]["status"],
                "rated_w": int(graph.assets[a]["rated_power_w"]),
                "site": site["code"],
            }
            for a in sorted(graph.assets, key=lambda i: str(graph.assets[i]["code"]))
            if graph.is_orphan(a)
        )
    return {
        "site": site_code,
        "sites_checked": len(sites),
        "orphans": rows,
        "orphan_count": len(rows),
        "orphan_rated_w": entity.total_of(rows, "rated_w"),
    }


def asset_path(store: Store, *, asset_code: str) -> Payload:
    """Path from one asset up to its root via primary parents."""
    asset = get_asset_row(store, asset_code)
    graph = _Graph(store, int(asset["site_id"]))
    chain: list[Payload] = []
    current = int(asset["id"])
    while True:
        row = graph.assets[current]
        parents = graph.parents.get(current, ())
        primary = (
            min(
                parents,
                key=lambda entry: (
                    _KIND_PRIORITY.get(entry[1], _AUX_PRIORITY),
                    str(graph.assets[entry[0]]["code"]),
                ),
            )
            if parents
            else None
        )
        chain.append(
            {
                "asset": row["code"],
                "kind": row["kind"],
                "status": row["status"],
                "rated_w": int(row["rated_power_w"]),
                "via_kind": primary[1] if primary else None,
                "via_link": primary[2] if primary else None,
            }
        )
        if primary is None:
            break
        current = primary[0]
    memo: dict[int, int] = {}
    return {
        "asset": asset["code"],
        "site": asset["site_code"],
        "root": chain[-1]["asset"],
        "is_root": len(chain) == 1,
        "orphan": graph.is_orphan(int(asset["id"])),
        "depth": graph.depth_of(int(asset["id"]), memo),
        "path_length": len(chain),
        "path": chain,
        "parents": [
            {
                "parent": graph.assets[parent_id]["code"],
                "kind": kind,
                "link": code,
            }
            for parent_id, kind, code in sorted(
                graph.parents.get(int(asset["id"]), ()), key=lambda entry: entry[2]
            )
        ],
        "children_count": len(graph.children.get(int(asset["id"]), ())),
    }
