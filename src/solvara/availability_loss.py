"""Overlap-safe availability loss attribution: the sweep core.

The outage Pareto sums records as recorded, reliability judges
unplanned availability, and ``curtailment_loss`` prices curtailment
alone. This core answers "how much energy was lost, to what, counting
each watt-second once?" by sweeping every site's timeline once and
attributing each segment to exactly one cause;
``availability_loss_records`` loads records and
``availability_loss_report`` presents the result.

Method, half-open ``[from, to)``, current installed-base snapshot
(assets neither ``planned`` nor ``decommissioned``; outages on other
assets are excluded and counted). Potential is installed rated watts
over the window; lost energy is the labelled ``estimate`` upper bound
(rated power times duration) in exact watt-seconds, rounded half-up
to Wh once at presentation. An outage record maps to one category:
``maintenance``/``curtailment`` causes keep their name whatever the
planned flag, a planned record of any other cause is
``planned_outage``, an unplanned ``fault`` is ``fault``, remaining
unplanned causes are ``unplanned_outage``. Active site curtailments
join ``curtailment``; cancelled ones are only counted. Per asset and
segment, overlapping outages attribute rated watts to the
highest-precedence category present (fault > unplanned_outage >
maintenance > curtailment > planned_outage; ties earliest clipped
start, then code). A binding curtailment (lowest active limit, then
earliest, then code) is charged only capacity outages have not
already taken, ``max(0, available_w - limit_w)``. ``gross`` is what a
category would claim alone, so gross minus attributed prices the
double-count removed. Curtailment kind allocation is pro-rata to
each kind's available rated watts per segment, in exact fractions.
Faults and maintenance work orders are context counts only: the
outage record is the charging source. Five batched queries.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from fractions import Fraction
from itertools import pairwise
from typing import Any

from solvara.timeutil import parse_instant

CATEGORIES = ("fault", "unplanned_outage", "maintenance", "curtailment", "planned_outage")
KINDS = ("solar_array", "wind_turbine", "battery", "inverter")
RANK = {name: rank for rank, name in enumerate(CATEGORIES)}
CONTEXT_KEYS = (
    "faults_overlapping",
    "critical_faults_overlapping",
    "faults_unresolved_at_end",
    "maintenance_work_orders",
    "preventive_work_orders",
    "corrective_work_orders",
    "scheduled_maintenance_seconds",
)

Bucket = dict[str, int]
Event = dict[str, Any]


def category(cause: str, planned: bool) -> str:
    if cause in ("maintenance", "curtailment"):
        return cause
    if planned:
        return "planned_outage"
    return "fault" if cause == "fault" else "unplanned_outage"


def clip(
    starts: str, ends: str | None, start: datetime, end: datetime
) -> tuple[datetime, datetime]:
    raw_end = parse_instant(ends) if ends else end
    return max(parse_instant(starts), start), min(raw_end, end)


def seconds(span: tuple[datetime, datetime]) -> int:
    return int((span[1] - span[0]).total_seconds())


class Sweep:
    """Loaded records plus every bucket the presentation layer reads."""

    def __init__(self, start: datetime, end: datetime) -> None:
        self.start, self.end = start, end
        self.window_seconds = int((end - start).total_seconds())
        self.sites: dict[str, dict[str, Any]] = {}
        self.by_cause: dict[str, Bucket] = {n: defaultdict(int) for n in CATEGORIES}
        self.by_site: dict[str, Bucket] = {}
        self.by_site_cause: dict[tuple[str, str], Bucket] = defaultdict(lambda: defaultdict(int))
        self.kind_ws: dict[tuple[str, str], Fraction] = defaultdict(Fraction)
        self.kind_planned: dict[str, Fraction] = defaultdict(Fraction)
        self.site_kind_ws: dict[tuple[str, str, str], Fraction] = defaultdict(Fraction)
        self.site_kind_planned: dict[tuple[str, str], Fraction] = defaultdict(Fraction)
        self.context: dict[str, Bucket] = {}
        self.events: list[Event] = []
        self.excluded_outages = 0
        self.cancelled_curtailments = 0

    def charge(self, event: Event, ws: int, seconds: int) -> None:
        cause, site = event["cause"], event["site"]
        for bucket in (
            self.by_cause[cause],
            self.by_site[site],
            self.by_site_cause[(site, cause)],
            event["bucket"],
        ):
            bucket["ws"] += ws
            bucket["seconds"] += seconds
            if event["planned"]:
                bucket["planned_ws"] += ws
        if event["kind"] is not None:
            self.kind_ws[(event["kind"], cause)] += ws
            self.site_kind_ws[(site, event["kind"], cause)] += ws
            if event["planned"]:
                self.kind_planned[event["kind"]] += ws
                self.site_kind_planned[(site, event["kind"])] += ws


def sweep_site(sweep: Sweep, code: str, outages: list[Event], curtails: list[Event]) -> None:
    site = sweep.sites[code]
    points = {sweep.start, sweep.end}
    for event in (*outages, *curtails):
        points.update(event["clipped"])
    by_asset: dict[str, list[Event]] = defaultdict(list)
    for event in outages:
        by_asset[event["asset"]].append(event)
    kind_rated = {
        kind: sum(a["rated_w"] for a in site["assets"].values() if a["kind"] == kind)
        for kind in KINDS
    }
    for seg_start, seg_end in pairwise(sorted(points)):
        seconds = int((seg_end - seg_start).total_seconds())
        down_w = 0
        down_by_kind: dict[str, int] = defaultdict(int)
        for asset, asset_events in by_asset.items():
            covering = [e for e in asset_events if e["clipped"][0] <= seg_start < e["clipped"][1]]
            if not covering:
                continue
            winner = min(covering, key=lambda e: (RANK[e["cause"]], e["clipped"][0], e["code"]))
            rated_w = site["assets"][asset]["rated_w"]
            down_w += rated_w
            down_by_kind[winner["kind"]] += rated_w
            sweep.charge(winner, rated_w * seconds, seconds)
        covering_c = [e for e in curtails if e["clipped"][0] <= seg_start < e["clipped"][1]]
        if not covering_c:
            continue
        binding = min(covering_c, key=lambda e: (e["limit_w"], e["clipped"][0], e["code"]))
        gross_ws = max(0, site["rated_w"] - binding["limit_w"]) * seconds
        sweep.by_cause["curtailment"]["gross_ws"] += gross_ws
        sweep.by_site_cause[(code, "curtailment")]["gross_ws"] += gross_ws
        available_w = site["rated_w"] - down_w
        excess_w = max(0, available_w - binding["limit_w"])
        if not excess_w:
            continue
        sweep.charge(binding, excess_w * seconds, seconds)
        for kind in KINDS:
            kind_available = kind_rated[kind] - down_by_kind[kind]
            if kind_available > 0:
                share = Fraction(excess_w * kind_available * seconds, available_w)
                sweep.kind_ws[(kind, "curtailment")] += share
                sweep.site_kind_ws[(code, kind, "curtailment")] += share
