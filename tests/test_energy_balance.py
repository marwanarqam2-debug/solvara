"""Site energy balance closure report (``site balance``).

Everything goes through the CLI entry point. The one exception is a
negative (rollback) interval, which ``reading add`` refuses, so that
row is inserted directly -- the restore/direct-edit route the report
must flag rather than net into the closure.

Hand dataset, February 2026 window ``(2026-02-01, 2026-03-01]``:

- SITE-01 (hybrid, 750 kW operating): generated 1000 kWh, exported
  900, imported 50, charge 100, discharge 80. Sources 1130 kWh,
  sinks 1000, residual 130 kWh = 1150 bp of sources (over the 500 bp
  default). A 250 kW curtailment ceiling for two hours spills an
  estimated 1000 kWh memo; potential is 2000 kWh.
- SITE-02 (solar): generated 500 (estimated closing reading),
  exported 495, imported 10; residual 15 kWh = 294 bp, partial.
- SITE-03 (wind): generated 200, imported 5, no export meter, so no
  honest residual (incomplete).
- SITE-04 (storage, planned): no meters at all (incomplete).

Auxiliary consumption and losses are not separately metered anywhere
in the schema, so the residual is their sum and both fields stay
``None`` in every payload asserted below. An oracle recomputes the
whole payload from the seed tables, so window/site/threshold/top
sweeps and generated registers assert full-payload equality, while
focused tests pin literal values, exit codes, error codes and text.
"""

from __future__ import annotations

import contextlib
import io
import json
import random
import sqlite3
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from itertools import pairwise
from pathlib import Path

import pytest

from solvara.cli import main
from solvara.cli_mutating import MUTATING

UTC = timezone.utc
FROM, TO = "2026-02-01", "2026-03-01"
KINDS = ("generation", "export", "import", "charge", "discharge")
FLOW = {
    "generation": "generated_wh",
    "export": "exported_wh",
    "import": "imported_wh",
    "charge": "battery_charge_wh",
    "discharge": "battery_discharge_wh",
}

# (code, kind, status, operating rated W)
Site = tuple[str, str, str, int]
# (code, site, kind, asset or None, multiplier)
Meter = tuple[str, str, str, str | None, int]
# (meter, at, cumulative Wh, quality, is_reset)
Reading = tuple[str, str, int, str, bool]
# (code, site, starts_at, ends_at, limit W, status)
Curtailment = tuple[str, str, str, str, int, str]

SITES: list[Site] = [
    ("SITE-01", "hybrid", "operating", 750_000),
    ("SITE-02", "solar", "operating", 400_000),
    ("SITE-03", "wind", "operating", 300_000),
    ("SITE-04", "storage", "planned", 0),
]
ASSETS = [
    ("PV-01", "SITE-01", "solar_array", "500"),
    ("BAT-01", "SITE-01", "battery", "250"),
    ("PV-02", "SITE-02", "solar_array", "400"),
    ("WTG-01", "SITE-03", "wind_turbine", "300"),
]
METERS: list[Meter] = [
    ("GEN-01", "SITE-01", "generation", "PV-01", 1),
    ("EXP-01", "SITE-01", "export", None, 1),
    ("IMP-01", "SITE-01", "import", None, 1),
    ("CHG-01", "SITE-01", "charge", "BAT-01", 1),
    ("DIS-01", "SITE-01", "discharge", "BAT-01", 1),
    ("GEN-02", "SITE-02", "generation", "PV-02", 1),
    ("EXP-02", "SITE-02", "export", None, 1),
    ("IMP-02", "SITE-02", "import", None, 1),
    ("GEN-03", "SITE-03", "generation", "WTG-01", 1),
    ("IMP-03", "SITE-03", "import", None, 1),
]


def _r(meter: str, at: str, kwh: int, quality: str = "actual") -> Reading:
    return (meter, at, kwh * 1000, quality, False)


READINGS: list[Reading] = [
    _r("GEN-01", "2026-01-15T00:00:00Z", 50),
    _r("GEN-01", "2026-02-01T00:00:00Z", 100),
    _r("GEN-01", "2026-02-15T00:00:00Z", 700),
    _r("GEN-01", "2026-03-01T00:00:00Z", 1100),
    _r("GEN-01", "2026-03-15T00:00:00Z", 1300),
    _r("EXP-01", "2026-02-01T00:00:00Z", 0),
    _r("EXP-01", "2026-02-15T00:00:00Z", 540),
    _r("EXP-01", "2026-03-01T00:00:00Z", 900),
    _r("IMP-01", "2026-02-01T00:00:00Z", 0),
    _r("IMP-01", "2026-03-01T00:00:00Z", 50),
    _r("CHG-01", "2026-02-01T00:00:00Z", 0),
    _r("CHG-01", "2026-03-01T00:00:00Z", 100),
    _r("DIS-01", "2026-02-01T00:00:00Z", 0),
    _r("DIS-01", "2026-03-01T00:00:00Z", 80),
    _r("GEN-02", "2026-02-01T00:00:00Z", 0),
    _r("GEN-02", "2026-03-01T00:00:00Z", 500, "estimated"),
    _r("EXP-02", "2026-02-01T00:00:00Z", 0),
    _r("EXP-02", "2026-03-01T00:00:00Z", 495),
    _r("IMP-02", "2026-02-01T00:00:00Z", 0),
    _r("IMP-02", "2026-03-01T00:00:00Z", 10),
    _r("GEN-03", "2026-02-01T00:00:00Z", 0),
    _r("GEN-03", "2026-03-01T00:00:00Z", 200),
    _r("IMP-03", "2026-02-01T00:00:00Z", 0),
    _r("IMP-03", "2026-03-01T00:00:00Z", 5),
]
CURTAILMENTS: list[Curtailment] = [
    ("CUR-01", "SITE-01", "2026-02-10T10:00:00Z", "2026-02-10T12:00:00Z", 250_000, "active"),
    ("CUR-02", "SITE-02", "2026-02-12T10:00:00Z", "2026-02-12T12:00:00Z", 0, "cancelled"),
    ("CUR-03", "SITE-01", "2026-03-10T10:00:00Z", "2026-03-10T12:00:00Z", 0, "active"),
]


def _stamp(text: str) -> str:
    """A bound as the report renders it: date = midnight UTC stamp."""
    if len(text) == 10:
        return f"{text}T00:00:00Z"
    moment = datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _kwh(wh: int) -> str:
    sign = "-" if wh < 0 else ""
    return f"{sign}{abs(wh) // 1000}.{abs(wh) % 1000:03d}"


def _bp(numerator: int, denominator: int) -> int | None:
    if denominator == 0:
        return None
    scaled = abs(numerator) * 10_000
    quotient, remainder = divmod(scaled, denominator)
    if remainder * 2 >= denominator:
        quotient += 1
    return quotient if numerator >= 0 else -quotient


def _percent(bp: int | None) -> str:
    if bp is None:
        return "n/a"
    sign = "-" if bp < 0 else ""
    return f"{sign}{abs(bp) // 100}.{abs(bp) % 100:02d}%"


def _residual_bp(residual: int | None, sources: int) -> int | None:
    if residual is None or (sources == 0 and residual != 0):
        return None
    return 0 if sources == 0 else _bp(residual, sources)


def _curtailed(
    site: Site, curtailments: list[Curtailment], start: str, end: str
) -> tuple[int, int]:
    """Memo estimate for non-overlapping events (all oracle datasets).

    Overlapping ceilings are pinned by a focused literal test instead,
    since the sweep that avoids double-counting is ``curtailment
    loss`` behaviour this report only consumes.
    """
    watt_seconds = 0
    events = 0
    for _code, owner, starts, ends, limit_w, status in curtailments:
        if owner != site[0] or status != "active":
            continue
        clipped = (max(starts, start), min(ends, end))
        if clipped[0] >= clipped[1]:
            continue
        events += 1
        seconds = int(
            (
                datetime.fromisoformat(clipped[1].replace("Z", "+00:00"))
                - datetime.fromisoformat(clipped[0].replace("Z", "+00:00"))
            ).total_seconds()
        )
        watt_seconds += max(0, site[3] - limit_w) * seconds
    quotient, remainder = divmod(watt_seconds, 3600)
    return quotient + (1 if remainder * 2 >= 3600 else 0), events


def oracle(
    sites: list[Site],
    meters: list[Meter],
    readings: list[Reading],
    curtailments: list[Curtailment],
    *,
    start_text: str = FROM,
    end_text: str = TO,
    site_code: str | None = None,
    max_bp: int = 500,
    top: int = 5,
) -> dict:  # type: ignore[type-arg]
    start, end = _stamp(start_text), _stamp(end_text)
    chosen = [s for s in sites if site_code is None or s[0] == site_code]
    meter_by_code = {m[0]: m for m in meters}
    buckets: dict[str, dict] = {}  # type: ignore[type-arg]
    for site in chosen:
        buckets[site[0]] = dict(
            flows=dict.fromkeys(KINDS, 0),
            intervals=dict.fromkeys(KINDS, 0),
            meters={kind: set() for kind in KINDS},
            estimated=0,
            resets=0,
            spanning=0,
            negative=0,
            negative_meters=set(),
        )
    by_meter: dict[str, list[Reading]] = {}
    for reading in readings:
        by_meter.setdefault(reading[0], []).append(reading)
    for code, rows in by_meter.items():
        meter = meter_by_code[code]
        if meter[1] not in buckets:
            continue
        bucket = buckets[meter[1]]
        ordered = sorted(rows, key=lambda r: r[1])
        for previous, current in pairwise(ordered):
            if not start < current[1] <= end:
                continue
            energy = (current[2] if current[4] else current[2] - previous[2]) * meter[4]
            if energy < 0:
                bucket["negative"] += 1
                bucket["negative_meters"].add(code)
                continue
            if current[4]:
                bucket["resets"] += 1
            bucket["flows"][meter[2]] += energy
            bucket["intervals"][meter[2]] += 1
            bucket["meters"][meter[2]].add(code)
            if current[3] == "estimated" or previous[3] == "estimated":
                bucket["estimated"] += 1
            if previous[1] < start:
                bucket["spanning"] += 1
    entries: list[dict] = []  # type: ignore[type-arg]
    for site in chosen:
        bucket = buckets[site[0]]
        flows, intervals = bucket["flows"], bucket["intervals"]
        sources = flows["generation"] + flows["import"] + flows["discharge"]
        sinks = flows["export"] + flows["charge"]
        complete = intervals["generation"] > 0 and intervals["export"] > 0
        complete = complete and not bucket["negative"]
        residual = sources - sinks if complete else None
        residual_bp = _residual_bp(residual, sources)
        curtailed_wh, events = _curtailed(site, curtailments, start, end)
        potential = flows["generation"] + curtailed_wh
        entry: dict = {"site": site[0], "kind": site[1], "status": site[2]}  # type: ignore[type-arg]
        for kind in KINDS:
            entry[FLOW[kind]] = flows[kind]
            entry[FLOW[kind].replace("_wh", "_kwh")] = _kwh(flows[kind])
        entry.update(
            curtailed_wh=curtailed_wh,
            curtailed_kwh=_kwh(curtailed_wh),
            curtailment_events=events,
            potential_wh=potential,
            curtailment_bp=_bp(curtailed_wh, potential),
            sources_wh=sources,
            sinks_wh=sinks,
            residual_wh=residual,
            residual_kwh=_kwh(residual) if residual is not None else None,
            residual_bp=residual_bp,
            residual_percent=_percent(residual_bp),
            auxiliary_wh=None,
            auxiliary_metered=False,
            losses_wh=None,
            unaccounted_wh=residual,
            export_share_bp=_bp(flows["export"], flows["generation"]),
            complete=complete,
            partial=any(bucket[k] for k in ("estimated", "resets", "spanning", "negative")),
            over_threshold=residual is not None
            and (residual_bp is None or abs(residual_bp) > max_bp),
            meter_count=sum(1 for m in meters if m[1] == site[0]),
            interval_count=sum(intervals.values()),
            intervals_by_kind=dict(intervals),
            meters_by_kind={kind: len(bucket["meters"][kind]) for kind in KINDS},
            estimated_intervals=bucket["estimated"],
            reset_intervals=bucket["resets"],
            spanning_intervals=bucket["spanning"],
            negative_intervals=bucket["negative"],
            negative_meters=sorted(bucket["negative_meters"]),
            missing_kinds=[k for k in ("generation", "export") if not intervals[k]],
        )
        entries.append(entry)

    def rank(entry: dict) -> tuple[int, int, str]:  # type: ignore[type-arg]
        if not entry["complete"]:
            return (2, 0, entry["site"])
        if entry["residual_bp"] is None:
            return (0, 0, entry["site"])
        return (1, -abs(entry["residual_bp"]), entry["site"])

    entries.sort(key=rank)
    complete_entries = [e for e in entries if e["complete"]]
    residual_total = sum(e["residual_wh"] for e in complete_entries)
    complete_sources = sum(e["sources_wh"] for e in complete_entries)
    rollup_bp = _residual_bp(residual_total if complete_entries else None, complete_sources)
    rollup: dict = {  # type: ignore[type-arg]
        "site_count": len(entries),
        "complete_sites": len(complete_entries),
        "incomplete_sites": len(entries) - len(complete_entries),
        "partial_sites": sum(1 for e in entries if e["partial"]),
        "over_threshold_sites": sum(1 for e in entries if e["over_threshold"]),
        "interval_count": sum(e["interval_count"] for e in entries),
        "residual_wh": residual_total if complete_entries else None,
        "residual_kwh": _kwh(residual_total) if complete_entries else None,
        "residual_bp": rollup_bp,
        "residual_percent": _percent(rollup_bp),
        "complete_sources_wh": complete_sources,
        "auxiliary_wh": None,
        "losses_wh": None,
    }
    for key in (*FLOW.values(), "curtailed_wh", "potential_wh", "sources_wh", "sinks_wh"):
        rollup[key] = sum(e[key] for e in entries)
    rollup["curtailment_bp"] = _bp(rollup["curtailed_wh"], rollup["potential_wh"])
    rollup["export_share_bp"] = _bp(rollup["exported_wh"], rollup["generated_wh"])
    by_kind = [
        dict(
            kind=kind,
            energy_wh=sum(e[FLOW[kind]] for e in entries),
            energy_kwh=_kwh(sum(e[FLOW[kind]] for e in entries)),
            intervals=sum(e["intervals_by_kind"][kind] for e in entries),
            meters=sum(e["meters_by_kind"][kind] for e in entries),
            sites=sum(1 for e in entries if e["intervals_by_kind"][kind]),
        )
        for kind in KINDS
    ]
    return dict(
        **{"from": start, "to": end},
        site=site_code,
        max_residual_bp=max_bp,
        curtailed_estimate=True,
        attention_required=any(e["over_threshold"] for e in entries),
        sites_over_threshold=[e["site"] for e in entries if e["over_threshold"]],
        incomplete_sites=[e["site"] for e in entries if not e["complete"]],
        partial_sites=[e["site"] for e in entries if e["partial"]],
        rollup=rollup,
        by_site=entries,
        by_kind=by_kind,
        worst_sites=[
            dict(
                site=e["site"],
                residual_wh=e["residual_wh"],
                residual_bp=e["residual_bp"],
                over_threshold=e["over_threshold"],
                partial=e["partial"],
            )
            for e in complete_entries[:top]
        ],
    )


class Shared:
    """One CLI-built register; balance calls against it are reads."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def __call__(
        self, *argv: str, actor: str = "ops.lead", as_json: bool = True
    ) -> tuple[int, object, str]:
        args = ["--db", str(self.db_path), "--actor", actor]
        if as_json:
            args.append("--json")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = main([*args, *argv])
        text = out.getvalue() if status == 0 or out.getvalue() else err.getvalue()
        payload: object = json.loads(text) if as_json and text.strip() else None
        return status, payload, out.getvalue() + err.getvalue()

    def must(self, *argv: str, actor: str = "ops.lead") -> dict:  # type: ignore[type-arg]
        status, payload, text = self(*argv, actor=actor)
        assert status == 0, (argv, text)
        return payload  # type: ignore[return-value]


def _kwh_arg(wh: int) -> str:
    return f"{wh // 1000}.{wh % 1000:03d}"


def _build(
    register: Shared,
    sites: list[Site],
    assets: list[tuple[str, str, str, str]],
    meters: list[Meter],
    readings: list[Reading],
    curtailments: list[Curtailment],
) -> None:
    for code, kind, _status, _rated in sites:
        register.must(
            "site", "add", code, "--name", code, "--kind", kind, "--grid-limit-kw", "1000"
        )
    for code, site, kind, rated_kw in assets:
        argv = [
            "asset",
            "add",
            code,
            "--site",
            site,
            "--kind",
            kind,
            "--name",
            code,
            "--rated-kw",
            rated_kw,
        ]
        if kind == "battery":
            argv += ["--capacity-kwh", "1000"]
        register.must(*argv)
        register.must("asset", "status", code, "installed")
        register.must("asset", "status", code, "operating")
    for code, _kind, status, _rated in sites:
        if status == "operating":
            register.must("site", "status", code, "commissioning")
            register.must("site", "status", code, "operating")
    for code, site, kind, asset, multiplier in meters:
        argv = ["meter", "add", code, "--site", site, "--kind", kind]
        if asset:
            argv += ["--asset", asset]
        if multiplier != 1:
            argv += ["--multiplier", str(multiplier)]
        register.must(*argv)
    for meter, at, cumulative, quality, reset in readings:
        argv = [
            "reading",
            "add",
            meter,
            "--at",
            at,
            "--cumulative-kwh",
            _kwh_arg(cumulative),
            "--quality",
            quality,
        ]
        if reset:
            argv += ["--reset", "--note", "meter replaced"]
        register.must(*argv)
    for code, site, starts, ends, limit_w, status in curtailments:
        register.must(
            "curtailment",
            "add",
            code,
            "--site",
            site,
            "--starts-at",
            starts,
            "--ends-at",
            ends,
            "--limit-kw",
            _kwh_arg(limit_w),
        )
        if status == "cancelled":
            register.must("curtailment", "cancel", code)


@pytest.fixture(scope="module")
def shared(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Shared]:
    register = Shared(tmp_path_factory.mktemp("energy-balance") / "fleet.db")
    _build(register, SITES, ASSETS, METERS, READINGS, CURTAILMENTS)
    yield register


def balance(
    register: Shared,
    start: str = FROM,
    end: str = TO,
    *,
    site: str | None = None,
    max_bp: int | None = None,
    top: int | None = None,
    actor: str = "ops.lead",
    as_json: bool = True,
) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    argv = ["site", "balance", "--from", start, "--to", end]
    if site:
        argv += ["--site", site]
    if max_bp is not None:
        argv += ["--max-residual-bp", str(max_bp)]
    if top is not None:
        argv += ["--top", str(top)]
    status, payload, text = register(*argv, actor=actor, as_json=as_json)
    report = payload["energy_balance"] if isinstance(payload, dict) else {}
    return status, report if isinstance(report, dict) else {}, text


def entry(report: dict, site: str) -> dict:  # type: ignore[type-arg]
    return next(e for e in report["by_site"] if e["site"] == site)


# ---------------------------------------------------------------------------
# Hand dataset: literal pins
# ---------------------------------------------------------------------------


def test_february_full_payload_matches_oracle(shared: Shared) -> None:
    status, report, _ = balance(shared)
    assert status == 1  # SITE-01 residual 1150 bp over the 500 bp default
    assert report == oracle(SITES, METERS, READINGS, CURTAILMENTS)


def test_site01_closure_literals(shared: Shared) -> None:
    _, report, _ = balance(shared)
    site = entry(report, "SITE-01")
    assert site["generated_wh"] == 1_000_000
    assert site["generated_kwh"] == "1000.000"
    assert site["exported_wh"] == 900_000
    assert site["imported_wh"] == 50_000
    assert site["battery_charge_wh"] == 100_000
    assert site["battery_discharge_wh"] == 80_000
    assert site["sources_wh"] == 1_130_000
    assert site["sinks_wh"] == 1_000_000
    assert site["residual_wh"] == 130_000
    assert site["residual_kwh"] == "130.000"
    assert site["residual_bp"] == 1150
    assert site["residual_percent"] == "11.50%"
    assert site["unaccounted_wh"] == 130_000
    # Auxiliary consumption and losses are never split or invented.
    assert site["auxiliary_wh"] is None
    assert site["auxiliary_metered"] is False
    assert site["losses_wh"] is None
    assert site["complete"] is True
    assert site["partial"] is False
    assert site["over_threshold"] is True
    assert site["export_share_bp"] == 9000
    assert site["interval_count"] == 7
    assert site["meter_count"] == 5
    assert site["missing_kinds"] == []


def test_curtailed_is_memo_not_closure(shared: Shared) -> None:
    _, report, _ = balance(shared)
    site = entry(report, "SITE-01")
    # 750 kW operating under a 250 kW ceiling for 2 h: ~1000 kWh spilled.
    assert site["curtailed_wh"] == 1_000_000
    assert site["curtailment_events"] == 1
    assert site["potential_wh"] == 2_000_000
    assert site["curtailment_bp"] == 5000
    assert report["curtailed_estimate"] is True
    # The memo never enters sources/sinks/residual.
    assert site["sources_wh"] == 1_130_000
    assert site["residual_wh"] == 130_000
    # Cancelled CUR-02 spills nothing; March CUR-03 is outside February.
    assert entry(report, "SITE-02")["curtailed_wh"] == 0
    assert entry(report, "SITE-02")["curtailment_events"] == 0


def test_site02_partial_estimated_but_under_threshold(shared: Shared) -> None:
    status, report, _ = balance(shared, site="SITE-02")
    assert status == 0
    site = entry(report, "SITE-02")
    assert site["generated_wh"] == 500_000
    assert site["residual_wh"] == 15_000
    assert site["residual_bp"] == 294
    assert site["residual_percent"] == "2.94%"
    assert site["partial"] is True
    assert site["estimated_intervals"] == 1
    assert site["over_threshold"] is False
    assert report["partial_sites"] == ["SITE-02"]
    assert report["attention_required"] is False


def test_incomplete_sites_have_no_residual(shared: Shared) -> None:
    _, report, _ = balance(shared)
    site03 = entry(report, "SITE-03")
    assert site03["generated_wh"] == 200_000
    assert site03["imported_wh"] == 5_000
    assert site03["complete"] is False
    assert site03["missing_kinds"] == ["export"]
    assert site03["residual_wh"] is None
    assert site03["residual_kwh"] is None
    assert site03["residual_bp"] is None
    assert site03["residual_percent"] == "n/a"
    assert site03["unaccounted_wh"] is None
    assert site03["over_threshold"] is False
    site04 = entry(report, "SITE-04")
    assert site04["missing_kinds"] == ["generation", "export"]
    assert site04["meter_count"] == 0
    assert site04["interval_count"] == 0
    assert site04["curtailment_bp"] is None
    assert site04["export_share_bp"] is None
    assert report["incomplete_sites"] == ["SITE-03", "SITE-04"]


def test_rollup_literals(shared: Shared) -> None:
    _, report, _ = balance(shared)
    rollup = report["rollup"]
    assert rollup["site_count"] == 4
    assert rollup["complete_sites"] == 2
    assert rollup["incomplete_sites"] == 2
    assert rollup["partial_sites"] == 1
    assert rollup["over_threshold_sites"] == 1
    assert rollup["generated_wh"] == 1_700_000
    assert rollup["exported_wh"] == 1_395_000
    assert rollup["imported_wh"] == 65_000
    assert rollup["battery_charge_wh"] == 100_000
    assert rollup["battery_discharge_wh"] == 80_000
    assert rollup["curtailed_wh"] == 1_000_000
    assert rollup["potential_wh"] == 2_700_000
    assert rollup["curtailment_bp"] == 3704
    assert rollup["sources_wh"] == 1_845_000
    assert rollup["sinks_wh"] == 1_495_000
    # Residual nets complete sites only: 130 + 15 kWh over their sources.
    assert rollup["residual_wh"] == 145_000
    assert rollup["complete_sources_wh"] == 1_640_000
    assert rollup["residual_bp"] == 884
    assert rollup["residual_percent"] == "8.84%"
    assert rollup["auxiliary_wh"] is None
    assert rollup["losses_wh"] is None
    assert rollup["interval_count"] == 12
    assert rollup["export_share_bp"] == 8206


def test_by_kind_literals(shared: Shared) -> None:
    _, report, _ = balance(shared)
    by_kind = {row["kind"]: row for row in report["by_kind"]}
    assert [row["kind"] for row in report["by_kind"]] == list(KINDS)
    assert by_kind["generation"]["energy_wh"] == 1_700_000
    assert by_kind["generation"]["intervals"] == 4
    assert by_kind["generation"]["meters"] == 3
    assert by_kind["generation"]["sites"] == 3
    assert by_kind["export"]["energy_kwh"] == "1395.000"
    assert by_kind["export"]["intervals"] == 3
    assert by_kind["import"]["energy_wh"] == 65_000
    assert by_kind["charge"]["energy_wh"] == 100_000
    assert by_kind["discharge"]["energy_wh"] == 80_000
    assert by_kind["discharge"]["sites"] == 1


def test_ordering_worst_first_then_incomplete(shared: Shared) -> None:
    _, report, _ = balance(shared)
    assert [e["site"] for e in report["by_site"]] == [
        "SITE-01",
        "SITE-02",
        "SITE-03",
        "SITE-04",
    ]
    assert report["worst_sites"] == [
        {
            "site": "SITE-01",
            "residual_wh": 130_000,
            "residual_bp": 1150,
            "over_threshold": True,
            "partial": False,
        },
        {
            "site": "SITE-02",
            "residual_wh": 15_000,
            "residual_bp": 294,
            "over_threshold": False,
            "partial": True,
        },
    ]
    assert report["sites_over_threshold"] == ["SITE-01"]
    assert report["attention_required"] is True
    assert report["max_residual_bp"] == 500
    assert report["site"] is None
    assert report["from"] == "2026-02-01T00:00:00Z"
    assert report["to"] == "2026-03-01T00:00:00Z"


def test_threshold_boundary_exactly_at_passes(shared: Shared) -> None:
    status, report, _ = balance(shared, max_bp=1150)
    assert status == 0
    assert report["attention_required"] is False
    assert entry(report, "SITE-01")["over_threshold"] is False
    status, report, _ = balance(shared, max_bp=1149)
    assert status == 1
    assert report["sites_over_threshold"] == ["SITE-01"]
    # At 293 bp SITE-02 (294 bp) breaches too, ranked after SITE-01.
    status, report, _ = balance(shared, max_bp=293)
    assert status == 1
    assert report["sites_over_threshold"] == ["SITE-01", "SITE-02"]
    status, _, _ = balance(shared, max_bp=294, site="SITE-02")
    assert status == 0
    status, _, _ = balance(shared, max_bp=10_000)
    assert status == 0
    status, _, _ = balance(shared, max_bp=1)
    assert status == 1


def test_top_limits_worst_sites(shared: Shared) -> None:
    _, report, _ = balance(shared, top=1)
    assert [w["site"] for w in report["worst_sites"]] == ["SITE-01"]
    _, report, _ = balance(shared, top=100)
    assert len(report["worst_sites"]) == 2  # complete sites only
    assert report == oracle(SITES, METERS, READINGS, CURTAILMENTS, top=100)


def test_site_filter_scopes_everything(shared: Shared) -> None:
    status, report, _ = balance(shared, site="SITE-01")
    assert status == 1
    assert report == oracle(SITES, METERS, READINGS, CURTAILMENTS, site_code="SITE-01")
    assert report["rollup"]["site_count"] == 1
    assert report["rollup"]["residual_wh"] == 130_000
    status, report, _ = balance(shared, site="SITE-04")
    assert status == 0
    assert report["rollup"]["residual_wh"] is None
    assert report["rollup"]["residual_bp"] is None
    assert report["worst_sites"] == []


def test_january_window_all_incomplete(shared: Shared) -> None:
    # Intervals ending in (Jan 1, Feb 1]: only GEN-01 has a predecessor.
    status, report, _ = balance(shared, "2026-01-01", "2026-02-01")
    assert status == 0
    assert report == oracle(
        SITES,
        METERS,
        READINGS,
        CURTAILMENTS,
        start_text="2026-01-01",
        end_text="2026-02-01",
    )
    assert entry(report, "SITE-01")["generated_wh"] == 50_000
    assert entry(report, "SITE-01")["missing_kinds"] == ["export"]
    assert report["rollup"]["residual_wh"] is None
    assert len(report["incomplete_sites"]) == 4


def test_march_window_and_curtailment(shared: Shared) -> None:
    status, report, _ = balance(shared, "2026-03-01", "2026-04-01")
    assert status == 0
    assert report == oracle(
        SITES,
        METERS,
        READINGS,
        CURTAILMENTS,
        start_text="2026-03-01",
        end_text="2026-04-01",
    )
    site = entry(report, "SITE-01")
    assert site["generated_wh"] == 200_000
    # CUR-03: 750 kW operating under a 0 kW ceiling for 2 h.
    assert site["curtailed_wh"] == 1_500_000
    assert site["complete"] is False


def test_spanning_intervals_flagged_partial(shared: Shared) -> None:
    # From Feb 10: intervals that started Feb 1 span the window start
    # and count whole, flagged -- never prorated or dropped.
    status, report, _ = balance(shared, "2026-02-10", TO)
    assert report == oracle(SITES, METERS, READINGS, CURTAILMENTS, start_text="2026-02-10")
    site = entry(report, "SITE-01")
    assert site["generated_wh"] == 1_000_000
    assert site["spanning_intervals"] == 5
    assert site["partial"] is True
    assert entry(report, "SITE-02")["spanning_intervals"] == 3
    assert status == 1


def test_instant_bounds_and_offsets(shared: Shared) -> None:
    # Full instants, including a +02:00 spelling of the same bound.
    status, report, _ = balance(shared, "2026-02-01T02:00:00+02:00", "2026-03-01T00:00:00Z")
    assert status == 1
    assert report == oracle(SITES, METERS, READINGS, CURTAILMENTS)
    # A mid-window instant bound excludes intervals ending before it.
    _, report, _ = balance(shared, "2026-02-15T00:00:00Z", TO)
    assert report == oracle(
        SITES, METERS, READINGS, CURTAILMENTS, start_text="2026-02-15T00:00:00Z"
    )
    assert entry(report, "SITE-01")["generated_wh"] == 400_000


def test_text_rendering(shared: Shared) -> None:
    status, _, text = balance(shared, as_json=False)
    assert status == 1
    assert "fleet energy balance 2026-02-01T00:00:00Z..2026-03-01T00:00:00Z" in text
    assert "4 sites (2 complete, 1 partial)" in text
    assert "generated 1700000 Wh" in text
    assert "curtailed ~1000000 Wh (estimate, memo)" in text
    assert "residual 145.000 kWh (884 bp of sources)" in text
    assert "1 over 500 bp" in text
    assert "SITE-01" in text and "130000" in text and "1150" in text
    assert (
        "over threshold SITE-01: residual 130000 Wh (1150 bp) exceeds 500 bp;"
        " auxiliary consumption and losses are not separately metered" in text
    )
    assert "incomplete SITE-03: no honest residual (missing export" in text
    assert "incomplete SITE-04: no honest residual (missing generation, export" in text
    assert "partial SITE-02: 1 estimated, 0 reset, 0 spanning intervals" in text


def test_text_rendering_scoped_and_clean(shared: Shared) -> None:
    status, _, text = balance(shared, site="SITE-02", as_json=False)
    assert status == 0
    assert text.startswith("SITE-02 energy balance")
    assert "over threshold" not in text
    assert "incomplete" not in text
    status, _, text = balance(shared, "2026-01-01", "2026-02-01", as_json=False)
    assert status == 0
    assert "residual n/a (no complete site)" in text


# ---------------------------------------------------------------------------
# Errors and validation
# ---------------------------------------------------------------------------


def test_unknown_site_is_error_not_empty(shared: Shared) -> None:
    status, payload, text = shared(
        "site", "balance", "--from", FROM, "--to", TO, "--site", "NOPE-01"
    )
    assert status == 1
    assert isinstance(payload, dict)
    assert payload["error"] == "site_not_found"
    assert "NOPE-01" in text


@pytest.mark.parametrize(
    ("start", "end", "code"),
    [
        ("2026-03-01", "2026-03-01", "bad_period"),
        ("2026-03-02", "2026-03-01", "bad_period"),
        ("2026-02-01T00:00:00Z", "2026-02-01T00:00:00Z", "bad_period"),
        ("not-a-date", TO, "bad_timestamp"),
        (FROM, "2026-13-01", "bad_date"),
        ("2026-02-01T00:00:00", TO, "naive_timestamp"),
        ("", TO, "bad_timestamp"),
    ],
)
def test_bad_windows(shared: Shared, start: str, end: str, code: str) -> None:
    status, payload, _ = shared("site", "balance", "--from", start, "--to", end)
    assert status == 2, (start, end, payload)
    assert isinstance(payload, dict)
    assert payload["error"] == code


@pytest.mark.parametrize("max_bp", ["0", "-1", "10001", "999999"])
def test_bad_threshold(shared: Shared, max_bp: str) -> None:
    status, payload, _ = shared(
        "site", "balance", "--from", FROM, "--to", TO, "--max-residual-bp", max_bp
    )
    assert status == 2
    assert isinstance(payload, dict)
    assert payload["error"] == "bad_threshold"


@pytest.mark.parametrize("top", ["0", "-1", "101"])
def test_bad_top(shared: Shared, top: str) -> None:
    status, payload, _ = shared("site", "balance", "--from", FROM, "--to", TO, "--top", top)
    assert status == 2
    assert isinstance(payload, dict)
    assert payload["error"] == "energy_balance_top_out_of_range"


def test_missing_bounds_are_argparse_errors(shared: Shared) -> None:
    with pytest.raises(SystemExit) as excinfo:
        shared("site", "balance", "--to", TO)
    assert excinfo.value.code == 2
    with pytest.raises(SystemExit) as excinfo:
        shared("site", "balance", "--from", FROM)
    assert excinfo.value.code == 2


def test_non_integer_flags_are_argparse_errors(shared: Shared) -> None:
    with pytest.raises(SystemExit) as excinfo:
        shared("site", "balance", "--from", FROM, "--to", TO, "--max-residual-bp", "5.5")
    assert excinfo.value.code == 2
    with pytest.raises(SystemExit) as excinfo:
        shared("site", "balance", "--from", FROM, "--to", TO, "--top", "many")
    assert excinfo.value.code == 2


# ---------------------------------------------------------------------------
# Fresh-register scenarios
# ---------------------------------------------------------------------------


def _fresh(
    tmp_path: Path,
    sites: list[Site],
    assets: list[tuple[str, str, str, str]],
    meters: list[Meter],
    readings: list[Reading],
    curtailments: list[Curtailment] | None = None,
) -> Shared:
    register = Shared(tmp_path / "fleet.db")
    _build(register, sites, assets, meters, readings, curtailments or [])
    return register


def _one_site(
    tmp_path: Path,
    readings: list[Reading],
    *,
    meters: list[Meter] | None = None,
    curtailments: list[Curtailment] | None = None,
    rated_kw: str = "500",
) -> Shared:
    sites: list[Site] = [("SITE-01", "hybrid", "operating", int(rated_kw) * 1000 + 250_000)]
    assets = [
        ("PV-01", "SITE-01", "solar_array", rated_kw),
        ("BAT-01", "SITE-01", "battery", "250"),
    ]
    default_meters: list[Meter] = [
        ("GEN-01", "SITE-01", "generation", "PV-01", 1),
        ("EXP-01", "SITE-01", "export", None, 1),
        ("IMP-01", "SITE-01", "import", None, 1),
        ("CHG-01", "SITE-01", "charge", "BAT-01", 1),
        ("DIS-01", "SITE-01", "discharge", "BAT-01", 1),
    ]
    return _fresh(tmp_path, sites, assets, meters or default_meters, readings, curtailments)


def _pair(meter: str, before_kwh: int, after_kwh: int) -> list[Reading]:
    return [
        _r(meter, "2026-02-01T00:00:00Z", before_kwh),
        _r(meter, "2026-03-01T00:00:00Z", after_kwh),
    ]


def test_exactly_at_default_threshold_passes(tmp_path: Path) -> None:
    # Sources 1000 kWh, sinks 950, residual 50 kWh = exactly 500 bp.
    register = _one_site(tmp_path, _pair("GEN-01", 0, 1000) + _pair("EXP-01", 0, 950))
    status, report, _ = balance(register)
    assert status == 0
    site = entry(report, "SITE-01")
    assert site["residual_wh"] == 50_000
    assert site["residual_bp"] == 500
    assert site["over_threshold"] is False
    status, _, _ = balance(register, max_bp=499)
    assert status == 1


def test_negative_residual_breaches_by_absolute_value(tmp_path: Path) -> None:
    # Export exceeds generation: residual -100 kWh on 1000 sources.
    register = _one_site(tmp_path, _pair("GEN-01", 0, 1000) + _pair("EXP-01", 0, 1100))
    status, report, text = balance(register, as_json=False)
    assert status == 1
    assert "residual -100000 Wh (-1000 bp) exceeds 500 bp" in text
    status, report, _ = balance(register)
    site = entry(report, "SITE-01")
    assert site["residual_wh"] == -100_000
    assert site["residual_kwh"] == "-100.000"
    assert site["residual_bp"] == -1000
    assert site["residual_percent"] == "-10.00%"
    assert site["export_share_bp"] == 11_000
    status, _, _ = balance(register, max_bp=1000)
    assert status == 0
    status, _, _ = balance(register, max_bp=999)
    assert status == 1


def test_perfect_closure_zero_residual(tmp_path: Path) -> None:
    readings = (
        _pair("GEN-01", 100, 1100)
        + _pair("EXP-01", 0, 900)
        + _pair("IMP-01", 0, 50)
        + _pair("CHG-01", 0, 180)
        + _pair("DIS-01", 0, 30)
    )
    register = _one_site(tmp_path, readings)
    status, report, _ = balance(register, max_bp=1)
    assert status == 0
    site = entry(report, "SITE-01")
    assert site["sources_wh"] == 1_080_000
    assert site["sinks_wh"] == 1_080_000
    assert site["residual_wh"] == 0
    assert site["residual_bp"] == 0
    assert site["residual_percent"] == "0.00%"


def test_zero_sources_nonzero_residual_always_breaches(tmp_path: Path) -> None:
    # Generation interval exists but is zero; export still flowed.
    register = _one_site(tmp_path, _pair("GEN-01", 500, 500) + _pair("EXP-01", 0, 10))
    status, report, _ = balance(register, max_bp=10_000)
    assert status == 1
    site = entry(report, "SITE-01")
    assert site["complete"] is True
    assert site["sources_wh"] == 0
    assert site["residual_wh"] == -10_000
    assert site["residual_bp"] is None
    assert site["residual_percent"] == "n/a"
    assert site["over_threshold"] is True
    assert report["worst_sites"][0]["site"] == "SITE-01"
    assert report["rollup"]["residual_bp"] is None


def test_zero_sources_zero_residual_is_clean(tmp_path: Path) -> None:
    register = _one_site(tmp_path, _pair("GEN-01", 500, 500) + _pair("EXP-01", 7, 7))
    status, report, _ = balance(register, max_bp=1)
    assert status == 0
    site = entry(report, "SITE-01")
    assert site["residual_wh"] == 0
    assert site["residual_bp"] == 0
    assert site["export_share_bp"] is None


def test_boundary_readings_included_excluded(tmp_path: Path) -> None:
    readings = [
        _r("GEN-01", "2026-01-01T00:00:00Z", 0),
        _r("GEN-01", "2026-02-01T00:00:00Z", 100),  # ends at from: excluded
        _r("GEN-01", "2026-03-01T00:00:00Z", 400),  # ends at to: included
        _r("GEN-01", "2026-04-01T00:00:00Z", 900),  # after to: excluded
        _r("EXP-01", "2026-02-01T00:00:00Z", 0),
        _r("EXP-01", "2026-03-01T00:00:00Z", 300),
    ]
    register = _one_site(tmp_path, readings)
    status, report, _ = balance(register, max_bp=10_000)
    assert status == 0
    site = entry(report, "SITE-01")
    assert site["generated_wh"] == 300_000
    assert site["intervals_by_kind"]["generation"] == 1
    assert site["spanning_intervals"] == 0
    # The following window picks up the April interval instead.
    _, report, _ = balance(register, "2026-03-01", "2026-04-01")
    assert entry(report, "SITE-01")["generated_wh"] == 500_000


def test_first_reading_alone_is_no_interval(tmp_path: Path) -> None:
    readings = [_r("GEN-01", "2026-02-15T00:00:00Z", 100), *_pair("EXP-01", 0, 90)]
    register = _one_site(tmp_path, readings)
    status, report, _ = balance(register)
    assert status == 0
    site = entry(report, "SITE-01")
    assert site["generated_wh"] == 0
    assert site["missing_kinds"] == ["generation"]
    assert site["complete"] is False


def test_reset_interval_counts_from_zero_and_partial(tmp_path: Path) -> None:
    readings = [
        _r("GEN-01", "2026-02-01T00:00:00Z", 900),
        ("GEN-01", "2026-02-20T00:00:00Z", 120_000, "actual", True),
        _r("GEN-01", "2026-03-01T00:00:00Z", 220),
        _r("EXP-01", "2026-02-01T00:00:00Z", 0),
        _r("EXP-01", "2026-03-01T00:00:00Z", 200),
    ]
    register = _one_site(tmp_path, readings)
    status, report, _ = balance(register, max_bp=10_000)
    assert status == 0
    site = entry(report, "SITE-01")
    # Reset interval contributes its post-reset cumulative 120 kWh,
    # then a normal 100 kWh interval: 220 generated, 20 residual.
    assert site["generated_wh"] == 220_000
    assert site["reset_intervals"] == 1
    assert site["partial"] is True
    assert site["residual_wh"] == 20_000


def test_estimated_predecessor_marks_partial(tmp_path: Path) -> None:
    readings = [
        _r("GEN-01", "2026-02-01T00:00:00Z", 0, "estimated"),
        _r("GEN-01", "2026-03-01T00:00:00Z", 100),
        _r("EXP-01", "2026-02-01T00:00:00Z", 0),
        _r("EXP-01", "2026-03-01T00:00:00Z", 100),
    ]
    register = _one_site(tmp_path, readings)
    _, report, _ = balance(register)
    site = entry(report, "SITE-01")
    assert site["estimated_intervals"] == 1
    assert site["partial"] is True
    assert site["residual_wh"] == 0


def test_multiplier_scales_energy(tmp_path: Path) -> None:
    meters: list[Meter] = [
        ("GEN-01", "SITE-01", "generation", "PV-01", 10),
        ("EXP-01", "SITE-01", "export", None, 2),
    ]
    readings = _pair("GEN-01", 0, 100) + _pair("EXP-01", 0, 480)
    register = _one_site(tmp_path, readings, meters=meters)
    _, report, _ = balance(register)
    site = entry(report, "SITE-01")
    assert site["generated_wh"] == 1_000_000
    assert site["exported_wh"] == 960_000
    assert site["residual_wh"] == 40_000
    assert site["residual_bp"] == 400


def test_multiple_meters_same_kind_sum(tmp_path: Path) -> None:
    meters: list[Meter] = [
        ("GEN-01", "SITE-01", "generation", "PV-01", 1),
        ("GEN-02", "SITE-01", "generation", "PV-01", 1),
        ("EXP-01", "SITE-01", "export", None, 1),
        ("EXP-02", "SITE-01", "export", None, 1),
    ]
    readings = (
        _pair("GEN-01", 0, 600)
        + _pair("GEN-02", 0, 400)
        + _pair("EXP-01", 0, 700)
        + _pair("EXP-02", 0, 280)
    )
    register = _one_site(tmp_path, readings, meters=meters)
    _, report, _ = balance(register)
    site = entry(report, "SITE-01")
    assert site["generated_wh"] == 1_000_000
    assert site["exported_wh"] == 980_000
    assert site["meters_by_kind"]["generation"] == 2
    assert site["meters_by_kind"]["export"] == 2
    assert site["interval_count"] == 4
    assert site["residual_bp"] == 200


def test_retired_meter_history_still_counts(tmp_path: Path) -> None:
    register = _one_site(tmp_path, _pair("GEN-01", 0, 100) + _pair("EXP-01", 0, 100))
    register.must("meter", "retire", "GEN-01")
    status, report, _ = balance(register)
    assert status == 0
    assert entry(report, "SITE-01")["generated_wh"] == 100_000


def test_negative_interval_excluded_and_incomplete(tmp_path: Path) -> None:
    register = _one_site(tmp_path, _pair("GEN-01", 0, 1000) + _pair("EXP-01", 0, 900))
    # Rollback inserted directly: reading add refuses this shape.
    with sqlite3.connect(register.db_path) as conn:
        meter_id = conn.execute("SELECT id FROM meters WHERE code = 'EXP-01'").fetchone()[0]
        conn.execute(
            "INSERT INTO readings (meter_id, at, cumulative_wh, quality,"
            " is_reset, note, created_at) VALUES (?, '2026-02-15T00:00:00Z',"
            " 950000, 'actual', 0, '', '2026-02-15T00:00:00Z')",
            (meter_id,),
        )
    # Now export intervals are +950 kWh then -50 kWh (excluded).
    status, report, text = balance(register, as_json=False)
    assert status == 0  # incomplete never breaches the threshold gate
    assert "incomplete SITE-01" in text
    assert "1 negative intervals" in text
    _, report, _ = balance(register)
    site = entry(report, "SITE-01")
    assert site["exported_wh"] == 950_000
    assert site["negative_intervals"] == 1
    assert site["negative_meters"] == ["EXP-01"]
    assert site["complete"] is False
    assert site["partial"] is True
    assert site["residual_wh"] is None
    assert site["missing_kinds"] == []
    assert report["rollup"]["residual_wh"] is None


def test_overlapping_curtailments_not_double_counted(tmp_path: Path) -> None:
    # Operating 750 kW. CUR-A ceiling 250 kW 10:00-12:00, CUR-B ceiling
    # 500 kW 11:00-13:00. Binding sweep: 10-11 spill 500, 11-12 spill
    # 500 (lower ceiling), 12-13 spill 250 => 1250 kWh, not 1500.
    curtailments: list[Curtailment] = [
        ("CUR-A", "SITE-01", "2026-02-10T10:00:00Z", "2026-02-10T12:00:00Z", 250_000, "active"),
        ("CUR-B", "SITE-01", "2026-02-10T11:00:00Z", "2026-02-10T13:00:00Z", 500_000, "active"),
    ]
    register = _one_site(
        tmp_path,
        _pair("GEN-01", 0, 1000) + _pair("EXP-01", 0, 1000),
        curtailments=curtailments,
    )
    _, report, _ = balance(register)
    site = entry(report, "SITE-01")
    assert site["curtailed_wh"] == 1_250_000
    assert site["curtailment_events"] == 2
    assert site["potential_wh"] == 2_250_000
    assert site["residual_wh"] == 0


def test_curtailment_clipped_to_window(tmp_path: Path) -> None:
    curtailments: list[Curtailment] = [
        ("CUR-A", "SITE-01", "2026-01-31T22:00:00Z", "2026-02-01T02:00:00Z", 250_000, "active"),
    ]
    register = _one_site(
        tmp_path,
        _pair("GEN-01", 0, 100) + _pair("EXP-01", 0, 100),
        curtailments=curtailments,
    )
    _, report, _ = balance(register)
    site = entry(report, "SITE-01")
    # Only Feb 1 00:00-02:00 is inside: 500 kW excess for 2 h.
    assert site["curtailed_wh"] == 1_000_000
    assert site["curtailment_events"] == 1


def test_empty_fleet(tmp_path: Path) -> None:
    register = Shared(tmp_path / "fleet.db")
    status, report, text = balance(register, as_json=False)
    assert status == 0
    assert "0 sites (0 complete, 0 partial)" in text
    _, report, _ = balance(register)
    assert report["by_site"] == []
    assert report["rollup"]["site_count"] == 0
    assert report["rollup"]["residual_wh"] is None
    assert report["attention_required"] is False
    assert all(row["energy_wh"] == 0 for row in report["by_kind"])


def test_report_is_read_only_and_viewer_may_read(tmp_path: Path) -> None:
    # Isolated register: creating users would change who the shared
    # register's default actor is for every later test.
    register = _one_site(tmp_path, _pair("GEN-01", 0, 1000) + _pair("EXP-01", 0, 900))
    assert "site balance" not in MUTATING

    def audit_count() -> int:
        with sqlite3.connect(register.db_path) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0])

    before = audit_count()
    status, report, _ = balance(register)
    assert status == 1  # 1000 bp residual over the default gate
    assert report["rollup"]["residual_wh"] == 100_000
    assert audit_count() == before
    status, _, _ = balance(register, as_json=False)
    assert status == 1
    assert audit_count() == before
    # A viewer gets the report, threshold exit included.
    register.must("user", "add", "ADMIN-01", "--name", "Ada", "--role", "admin", actor="ADMIN-01")
    register.must("user", "add", "VIEW-01", "--name", "Vera", "--role", "viewer", actor="ADMIN-01")
    status, report, _ = balance(register, actor="VIEW-01")
    assert status == 1
    assert report["rollup"]["residual_wh"] == 100_000
    status, _, _ = balance(register, max_bp=1000, actor="VIEW-01")
    assert status == 0


# ---------------------------------------------------------------------------
# Hand-dataset sweep: full-payload oracle equality
# ---------------------------------------------------------------------------

SWEEP_WINDOWS = [
    ("2026-02-01", "2026-03-01"),
    ("2026-01-01", "2026-02-01"),
    ("2026-03-01", "2026-04-01"),
    ("2026-01-01", "2026-04-01"),
    ("2026-02-10", "2026-02-20"),
    ("2026-02-15T00:00:00Z", "2026-03-15T00:00:00Z"),
    ("2026-02-01", "2026-02-02"),
    ("2025-01-01", "2025-02-01"),
]
SWEEP_CASES = [
    dict(start=start, end=end, site=site, max_bp=max_bp, top=top)
    for start, end in SWEEP_WINDOWS
    for site, max_bp, top in [
        (None, 500, 5),
        ("SITE-01", 1, 1),
        ("SITE-03", 10_000, 100),
    ]
]


@pytest.mark.parametrize("case", SWEEP_CASES)
def test_hand_sweep(shared: Shared, case: dict) -> None:  # type: ignore[type-arg]
    status, report, _ = balance(
        shared,
        case["start"],
        case["end"],
        site=case["site"],
        max_bp=case["max_bp"],
        top=case["top"],
    )
    expected = oracle(
        SITES,
        METERS,
        READINGS,
        CURTAILMENTS,
        start_text=case["start"],
        end_text=case["end"],
        site_code=case["site"],
        max_bp=case["max_bp"],
        top=case["top"],
    )
    assert report == expected
    assert status == (1 if expected["attention_required"] else 0)


def test_hand_invariants(shared: Shared) -> None:
    _, report, _ = balance(shared, "2026-01-01", "2026-04-01", max_bp=10_000)
    for site in report["by_site"]:
        assert site["sources_wh"] == (
            site["generated_wh"] + site["imported_wh"] + site["battery_discharge_wh"]
        )
        assert site["sinks_wh"] == site["exported_wh"] + site["battery_charge_wh"]
        assert site["potential_wh"] == site["generated_wh"] + site["curtailed_wh"]
        assert site["auxiliary_wh"] is None and site["losses_wh"] is None
        if site["complete"]:
            assert site["residual_wh"] == site["sources_wh"] - site["sinks_wh"]
            assert site["unaccounted_wh"] == site["residual_wh"]
        else:
            assert site["residual_wh"] is None
    rollup = report["rollup"]
    for key in (*FLOW.values(), "curtailed_wh", "sources_wh", "sinks_wh"):
        assert rollup[key] == sum(e[key] for e in report["by_site"])
    assert sum(row["energy_wh"] for row in report["by_kind"]) == sum(
        rollup[key] for key in FLOW.values()
    )


# ---------------------------------------------------------------------------
# Generated registers
# ---------------------------------------------------------------------------


def _generated(
    seed: int,
) -> tuple[
    list[Site], list[tuple[str, str, str, str]], list[Meter], list[Reading], list[Curtailment]
]:
    rng = random.Random(seed)
    sites: list[Site] = []
    assets: list[tuple[str, str, str, str]] = []
    meters: list[Meter] = []
    readings: list[Reading] = []
    curtailments: list[Curtailment] = []
    base = datetime(2026, 1, 20, tzinfo=UTC)
    for index in range(1, 5):
        site = f"SITE-{index:02d}"
        pv_kw = rng.choice([200, 300, 400, 500])
        bat_kw = rng.choice([100, 250])
        sites.append((site, "hybrid", "operating", (pv_kw + bat_kw) * 1000))
        assets.append((f"PV-{index:02d}", site, "solar_array", str(pv_kw)))
        assets.append((f"BAT-{index:02d}", site, "battery", str(bat_kw)))
        kinds = ["generation", "export", "import", "charge", "discharge"]
        if index == 1:
            kinds.remove("export")  # guaranteed incomplete site
        if index == 3:
            kinds.remove("charge")
            kinds.remove("discharge")
        for kind in kinds:
            if kind not in ("generation", "export") and rng.random() < 0.2:
                continue
            code = f"{kind[:3].upper()}-{index:02d}"
            asset = (
                f"PV-{index:02d}"
                if kind == "generation"
                else f"BAT-{index:02d}"
                if kind in ("charge", "discharge")
                else None
            )
            multiplier = rng.choice([1, 1, 1, 2, 10]) if index != 2 else rng.choice([2, 10])
            meters.append((code, site, kind, asset, multiplier))
            cumulative = rng.randrange(0, 500) * 1000
            moment = base + timedelta(days=rng.randrange(0, 5))
            for step in range(rng.randrange(3, 6)):
                quality = "estimated" if rng.random() < 0.15 else "actual"
                reset = step > 0 and rng.random() < 0.08
                if reset:
                    cumulative = rng.randrange(0, 50) * 1000
                elif step:
                    cumulative += rng.randrange(0, 400) * 1000
                readings.append(
                    (code, moment.strftime("%Y-%m-%dT%H:%M:%SZ"), cumulative, quality, reset)
                )
                moment += timedelta(days=rng.randrange(5, 20))
        if index in (2, 4):
            start = datetime(2026, 2, rng.randrange(3, 20), 10, tzinfo=UTC)
            ends = start + timedelta(hours=rng.choice([1, 2, 3]))
            curtailments.append(
                (
                    f"CUR-{index:02d}",
                    site,
                    start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    ends.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    rng.choice([0, 100_000, 250_000]),
                    "cancelled" if index == 4 else "active",
                )
            )
    # Guarantee one estimated and one reset interval in every seed,
    # whatever the dice did: rewrite two generation readings in place
    # (keeping cumulative order valid for the CLI).
    gen_readings = [i for i, r in enumerate(readings) if r[0].startswith("GEN")]
    first = readings[gen_readings[1]]
    readings[gen_readings[1]] = (first[0], first[1], first[2], "estimated", first[4])
    second = readings[gen_readings[-1]]
    if not second[4]:
        readings[gen_readings[-1]] = (second[0], second[1], 10_000, second[3], True)
    return sites, assets, meters, readings, curtailments


GENERATED_SEEDS = (11, 23, 37)


@pytest.fixture(scope="module", params=GENERATED_SEEDS)
def generated(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[tuple[Shared, tuple]]:  # type: ignore[type-arg]
    data = _generated(request.param)
    register = Shared(tmp_path_factory.mktemp(f"balance-{request.param}") / "fleet.db")
    _build(register, *data)
    yield register, data


def test_generated_covers_dimensions() -> None:
    for seed in GENERATED_SEEDS:
        sites, _assets, meters, readings, curtailments = _generated(seed)
        assert len(sites) == 4
        assert any(m[4] > 1 for m in meters), seed
        assert any(r[3] == "estimated" for r in readings), seed
        assert any(r[4] for r in readings), seed
        assert {m[2] for m in meters} == set(KINDS), seed
        assert not any(m[1] == "SITE-01" and m[2] == "export" for m in meters)
        assert {c[5] for c in curtailments} == {"active", "cancelled"}


def test_generated_full_payload_sweep(generated: tuple[Shared, tuple]) -> None:  # type: ignore[type-arg]
    register, (sites, _assets, meters, readings, curtailments) = generated
    cases = [
        dict(start="2026-02-01", end="2026-03-01", site=None, max_bp=500, top=5),
        dict(start="2026-01-01", end="2026-04-15", site=None, max_bp=1, top=2),
        dict(start="2026-02-15", end="2026-03-15", site="SITE-02", max_bp=250, top=1),
        dict(start="2026-01-20", end="2026-02-20", site="SITE-01", max_bp=10_000, top=5),
        dict(start="2026-03-01", end="2026-04-01", site=None, max_bp=1000, top=3),
        dict(start="2025-06-01", end="2025-07-01", site=None, max_bp=500, top=5),
    ]
    for case in cases:
        status, report, _ = balance(
            register,
            case["start"],  # type: ignore[arg-type]
            case["end"],  # type: ignore[arg-type]
            site=case["site"],  # type: ignore[arg-type]
            max_bp=case["max_bp"],  # type: ignore[arg-type]
            top=case["top"],  # type: ignore[arg-type]
        )
        expected = oracle(
            sites,
            meters,
            readings,
            curtailments,
            start_text=case["start"],  # type: ignore[arg-type]
            end_text=case["end"],  # type: ignore[arg-type]
            site_code=case["site"],  # type: ignore[arg-type]
            max_bp=case["max_bp"],  # type: ignore[arg-type]
            top=case["top"],  # type: ignore[arg-type]
        )
        assert report == expected, case
        assert status == (1 if expected["attention_required"] else 0), case


def test_generated_invariants(generated: tuple[Shared, tuple]) -> None:  # type: ignore[type-arg]
    register, _data = generated
    _, report, _ = balance(register, "2026-01-01", "2026-04-15", max_bp=10_000)
    assert entry(report, "SITE-01")["complete"] is False
    assert "export" in entry(report, "SITE-01")["missing_kinds"]
    for site in report["by_site"]:
        assert site["auxiliary_wh"] is None
        assert site["losses_wh"] is None
        assert site["potential_wh"] >= site["generated_wh"]
        if site["complete"] and site["residual_bp"] is not None:
            assert site["over_threshold"] == (abs(site["residual_bp"]) > 10_000)
    ranked = [e["site"] for e in report["by_site"]]
    assert ranked[-1] == "SITE-01" or not entry(report, ranked[-1])["complete"]


# ---------------------------------------------------------------------------
# Rounding, ranking and multi-site shapes (batched into few registers)
# ---------------------------------------------------------------------------


def _multi_site(tmp_path: Path, specs: list[tuple[str, int, int]]) -> Shared:
    """Sites with one generation and one export meter each.

    ``specs`` is (site, generated kWh, exported kWh) over February,
    readings on both bounds. One register carries many shapes so the
    CLI seeding cost is paid once per test, not once per shape.
    """
    sites: list[Site] = []
    assets: list[tuple[str, str, str, str]] = []
    meters: list[Meter] = []
    readings: list[Reading] = []
    for site, generated, exported in specs:
        sites.append((site, "hybrid", "operating", 750_000))
        assets.append((f"PV-{site[-2:]}", site, "solar_array", "500"))
        assets.append((f"BAT-{site[-2:]}", site, "battery", "250"))
        meters.append((f"GEN-{site[-2:]}", site, "generation", f"PV-{site[-2:]}", 1))
        meters.append((f"EXP-{site[-2:]}", site, "export", None, 1))
        readings += _pair(f"GEN-{site[-2:]}", 0, generated)
        readings += _pair(f"EXP-{site[-2:]}", 0, exported)
    return _fresh(tmp_path, sites, assets, meters, readings)


def test_residual_bp_rounding_half_up(tmp_path: Path) -> None:
    # Residuals chosen so bp lands on exact .5 boundaries and either
    # side of them; half-up (away from zero) is the house rule.
    register = _multi_site(
        tmp_path,
        [
            ("SITE-01", 2000, 1999),  # 1/2000 = 5.0 bp exactly
            ("SITE-02", 1600, 1599),  # 1/1600 = 6.25 bp -> 6
            ("SITE-03", 800, 799),  # 1/800 = 12.5 bp -> 13
            ("SITE-04", 800, 801),  # -1/800 = -12.5 bp -> -13
            ("SITE-05", 3000, 2999),  # 1/3000 = 3.33 bp -> 3
            ("SITE-06", 3000, 2998),  # 2/3000 = 6.67 bp -> 7
        ],
    )
    _, report, _ = balance(register, max_bp=10_000)
    bps = {e["site"]: e["residual_bp"] for e in report["by_site"]}
    assert bps == {
        "SITE-01": 5,
        "SITE-02": 6,
        "SITE-03": 13,
        "SITE-04": -13,
        "SITE-05": 3,
        "SITE-06": 7,
    }
    percents = {e["site"]: e["residual_percent"] for e in report["by_site"]}
    assert percents["SITE-03"] == "0.13%"
    assert percents["SITE-04"] == "-0.13%"
    assert percents["SITE-01"] == "0.05%"


def test_ranking_ties_break_by_site_code(tmp_path: Path) -> None:
    register = _multi_site(
        tmp_path,
        [
            ("SITE-03", 1000, 900),  # +1000 bp
            ("SITE-01", 1000, 1100),  # -1000 bp, same magnitude
            ("SITE-02", 1000, 950),  # +500 bp
            ("SITE-04", 1000, 1000),  # 0 bp
        ],
    )
    status, report, _ = balance(register)
    assert status == 1
    assert [e["site"] for e in report["by_site"]] == [
        "SITE-01",
        "SITE-03",
        "SITE-02",
        "SITE-04",
    ]
    assert report["sites_over_threshold"] == ["SITE-01", "SITE-03"]
    _, report, _ = balance(register, top=2)
    assert [w["site"] for w in report["worst_sites"]] == ["SITE-01", "SITE-03"]


def test_zero_source_breach_ranks_first(tmp_path: Path) -> None:
    register = _multi_site(
        tmp_path,
        [
            ("SITE-01", 1000, 500),  # +5000 bp
            ("SITE-02", 0, 10),  # zero sources, residual -10 kWh, no bp
            ("SITE-03", 1000, 990),  # +100 bp
        ],
    )
    status, report, _ = balance(register, max_bp=10_000)
    assert status == 1
    assert [e["site"] for e in report["by_site"]] == ["SITE-02", "SITE-01", "SITE-03"]
    assert report["worst_sites"][0] == {
        "site": "SITE-02",
        "residual_wh": -10_000,
        "residual_bp": None,
        "over_threshold": True,
        "partial": False,
    }
    # Rollup residual nets all three complete sites; its bp uses
    # their combined sources, so it is finite even though SITE-02's
    # own bp is not.
    assert report["rollup"]["residual_wh"] == 500_000 - 10_000 + 10_000
    assert report["rollup"]["complete_sources_wh"] == 2_000_000
    assert report["rollup"]["residual_bp"] == 2500


def test_import_heavy_night_site(tmp_path: Path) -> None:
    # A site that mostly imports: generation small, import feeds
    # charge and auxiliary load; residual is what import cannot
    # explain after export and charge.
    readings = (
        _pair("GEN-01", 0, 100)
        + _pair("EXP-01", 0, 20)
        + _pair("IMP-01", 0, 900)
        + _pair("CHG-01", 0, 800)
        + _pair("DIS-01", 0, 0)
    )
    register = _one_site(tmp_path, readings)
    _, report, _ = balance(register, max_bp=10_000)
    site = entry(report, "SITE-01")
    assert site["sources_wh"] == 1_000_000
    assert site["sinks_wh"] == 820_000
    assert site["residual_wh"] == 180_000
    assert site["residual_bp"] == 1800
    assert site["export_share_bp"] == 2000


def test_battery_round_trip_shortfall_is_negative_residual(tmp_path: Path) -> None:
    # Charge 100 kWh, discharge 85, generation == export, no import:
    # sinks exceed sources by the 15 kWh round-trip shortfall, so the
    # residual is negative. The report does not label it a loss --
    # it is unaccounted, exactly like auxiliary consumption, and a
    # negative residual is the signal to chase (here: stored energy
    # or an unmetered source covering the shortfall).
    readings = (
        _pair("GEN-01", 0, 500)
        + _pair("EXP-01", 0, 500)
        + _pair("CHG-01", 0, 100)
        + _pair("DIS-01", 0, 85)
        + _pair("IMP-01", 0, 0)
    )
    register = _one_site(tmp_path, readings)
    status, report, _ = balance(register)
    assert status == 0  # |-256 bp| is inside the 500 bp gate
    site = entry(report, "SITE-01")
    assert site["sources_wh"] == 585_000
    assert site["sinks_wh"] == 600_000
    assert site["residual_wh"] == -15_000
    assert site["residual_bp"] == -256
    assert site["losses_wh"] is None
    assert site["unaccounted_wh"] == -15_000


def test_curtailment_above_operating_rated_spills_nothing(tmp_path: Path) -> None:
    curtailments: list[Curtailment] = [
        ("CUR-A", "SITE-01", "2026-02-10T10:00:00Z", "2026-02-10T12:00:00Z", 900_000, "active"),
        ("CUR-B", "SITE-01", "2026-02-11T10:00:00Z", "2026-02-11T12:00:00Z", 750_000, "active"),
    ]
    register = _one_site(
        tmp_path,
        _pair("GEN-01", 0, 100) + _pair("EXP-01", 0, 100),
        curtailments=curtailments,
    )
    _, report, _ = balance(register)
    site = entry(report, "SITE-01")
    # Ceilings at or above the 750 kW operating fleet bind nothing,
    # but the events still count as curtailment windows.
    assert site["curtailed_wh"] == 0
    assert site["curtailment_events"] == 2
    assert site["potential_wh"] == 100_000
    assert site["curtailment_bp"] == 0


def test_estimated_both_ends_counts_interval_once(tmp_path: Path) -> None:
    readings = [
        _r("GEN-01", "2026-02-01T00:00:00Z", 0, "estimated"),
        _r("GEN-01", "2026-02-15T00:00:00Z", 60, "estimated"),
        _r("GEN-01", "2026-03-01T00:00:00Z", 100, "estimated"),
        _r("EXP-01", "2026-02-01T00:00:00Z", 0),
        _r("EXP-01", "2026-03-01T00:00:00Z", 100),
    ]
    register = _one_site(tmp_path, readings)
    _, report, _ = balance(register)
    site = entry(report, "SITE-01")
    assert site["estimated_intervals"] == 2
    assert site["interval_count"] == 3
    assert site["partial"] is True


def test_reset_exactly_on_window_bounds(tmp_path: Path) -> None:
    readings = [
        _r("GEN-01", "2026-01-15T00:00:00Z", 900),
        ("GEN-01", "2026-02-01T00:00:00Z", 10_000, "actual", True),
        _r("GEN-01", "2026-03-01T00:00:00Z", 110),
        _r("EXP-01", "2026-02-01T00:00:00Z", 0),
        _r("EXP-01", "2026-03-01T00:00:00Z", 100),
    ]
    register = _one_site(tmp_path, readings)
    _, report, _ = balance(register)
    site = entry(report, "SITE-01")
    # The reset interval ends exactly at `from`, so it is excluded;
    # February generation is the clean 100 kWh after it.
    assert site["generated_wh"] == 100_000
    assert site["reset_intervals"] == 0
    assert site["partial"] is False
    # January's window contains the reset interval itself.
    _, report, _ = balance(register, "2026-01-01", "2026-02-01")
    site = entry(report, "SITE-01")
    assert site["generated_wh"] == 10_000
    assert site["reset_intervals"] == 1
    assert site["complete"] is False  # no export interval in January


def test_planned_site_with_meters_still_reported(tmp_path: Path) -> None:
    sites: list[Site] = [("SITE-01", "solar", "planned", 0)]
    assets = [("PV-01", "SITE-01", "solar_array", "500")]
    meters: list[Meter] = [
        ("GEN-01", "SITE-01", "generation", "PV-01", 1),
        ("EXP-01", "SITE-01", "export", None, 1),
    ]
    readings = _pair("GEN-01", 0, 100) + _pair("EXP-01", 0, 90)
    register = _fresh(tmp_path, sites, assets, meters, readings)
    status, report, _ = balance(register)
    assert status == 1  # 1000 bp residual breaches regardless of status
    site = entry(report, "SITE-01")
    assert site["status"] == "planned"
    assert site["complete"] is True
    assert site["residual_bp"] == 1000


def test_small_wh_amounts_format_exactly(tmp_path: Path) -> None:
    readings = [
        ("GEN-01", "2026-02-01T00:00:00Z", 0, "actual", False),
        ("GEN-01", "2026-03-01T00:00:00Z", 1_500, "actual", False),
        ("EXP-01", "2026-02-01T00:00:00Z", 0, "actual", False),
        ("EXP-01", "2026-03-01T00:00:00Z", 2_000, "actual", False),
    ]
    register = _one_site(tmp_path, readings)
    _, report, _ = balance(register, max_bp=10_000)
    site = entry(report, "SITE-01")
    assert site["generated_wh"] == 1_500
    assert site["generated_kwh"] == "1.500"
    assert site["residual_wh"] == -500
    assert site["residual_kwh"] == "-0.500"


def test_window_before_any_data(shared: Shared) -> None:
    status, report, text = balance(shared, "2020-01-01", "2020-02-01", as_json=False)
    assert status == 0
    assert "4 sites (0 complete, 0 partial)" in text
    _, report, _ = balance(shared, "2020-01-01", "2020-02-01")
    assert report == oracle(
        SITES,
        METERS,
        READINGS,
        CURTAILMENTS,
        start_text="2020-01-01",
        end_text="2020-02-01",
    )
    assert all(e["interval_count"] == 0 for e in report["by_site"])
    assert report["rollup"]["generated_wh"] == 0


def test_generated_text_rendering(generated: tuple[Shared, tuple]) -> None:  # type: ignore[type-arg]
    register, _data = generated
    status, report, _ = balance(register, "2026-01-01", "2026-04-15")
    text_status, _, text = balance(register, "2026-01-01", "2026-04-15", as_json=False)
    assert text_status == status
    assert "fleet energy balance 2026-01-01T00:00:00Z..2026-04-15T00:00:00Z" in text
    assert "4 sites" in text
    assert "incomplete SITE-01" in text
    for site in report["sites_over_threshold"]:
        assert f"over threshold {site}" in text


# ---------------------------------------------------------------------------
# Cross-checks against neighbouring commands and surface shape
# ---------------------------------------------------------------------------


def test_generation_matches_energy_command(shared: Shared) -> None:
    # `energy` attributes intervals to [from, to), so starting it a
    # day into February and ending a day past the balance window's
    # inclusive end selects the same February intervals (flagged
    # partial there for spanning, hence exit 1) and must agree
    # exactly on generation/export for SITE-01.
    _, report, _ = balance(shared, site="SITE-01")
    site = entry(report, "SITE-01")
    for kind, key in (("generation", "generated_wh"), ("export", "exported_wh")):
        status, payload, _ = shared(
            "energy",
            "--site",
            "SITE-01",
            "--kind",
            kind,
            "--from",
            "2026-02-02T00:00:00Z",
            "--to",
            "2026-03-02T00:00:00Z",
        )
        assert status == 1  # partial: first interval spans Feb 2
        assert isinstance(payload, dict)
        assert payload["energy"]["partial"] is True
        assert payload["energy"]["energy_wh"] == site[key]


def test_curtailed_matches_curtailment_loss_command(shared: Shared) -> None:
    _, report, _ = balance(shared)
    status, payload, _ = shared("curtailment", "loss", "--from", FROM, "--to", TO)
    assert status == 0
    assert isinstance(payload, dict)
    loss_by_site = {e["site"]: e for e in payload["curtailment_loss"]["by_site"]}
    for site in report["by_site"]:
        assert site["curtailed_wh"] == loss_by_site[site["site"]]["curtailed_wh"]
        assert site["curtailment_events"] == loss_by_site[site["site"]]["event_count"]


def test_payload_key_sets_are_exact(shared: Shared) -> None:
    _, report, _ = balance(shared)
    assert set(report) == {
        "from",
        "to",
        "site",
        "max_residual_bp",
        "curtailed_estimate",
        "attention_required",
        "sites_over_threshold",
        "incomplete_sites",
        "partial_sites",
        "rollup",
        "by_site",
        "by_kind",
        "worst_sites",
    }
    assert set(report["by_site"][0]) == {
        "site",
        "kind",
        "status",
        "generated_wh",
        "generated_kwh",
        "exported_wh",
        "exported_kwh",
        "imported_wh",
        "imported_kwh",
        "battery_charge_wh",
        "battery_charge_kwh",
        "battery_discharge_wh",
        "battery_discharge_kwh",
        "curtailed_wh",
        "curtailed_kwh",
        "curtailment_events",
        "potential_wh",
        "curtailment_bp",
        "sources_wh",
        "sinks_wh",
        "residual_wh",
        "residual_kwh",
        "residual_bp",
        "residual_percent",
        "auxiliary_wh",
        "auxiliary_metered",
        "losses_wh",
        "unaccounted_wh",
        "export_share_bp",
        "complete",
        "partial",
        "over_threshold",
        "meter_count",
        "interval_count",
        "intervals_by_kind",
        "meters_by_kind",
        "estimated_intervals",
        "reset_intervals",
        "spanning_intervals",
        "negative_intervals",
        "negative_meters",
        "missing_kinds",
    }
    assert set(report["rollup"]) == {
        "site_count",
        "complete_sites",
        "incomplete_sites",
        "partial_sites",
        "over_threshold_sites",
        "interval_count",
        "residual_wh",
        "residual_kwh",
        "residual_bp",
        "residual_percent",
        "complete_sources_wh",
        "auxiliary_wh",
        "losses_wh",
        "generated_wh",
        "exported_wh",
        "imported_wh",
        "battery_charge_wh",
        "battery_discharge_wh",
        "curtailed_wh",
        "potential_wh",
        "sources_wh",
        "sinks_wh",
        "curtailment_bp",
        "export_share_bp",
    }
    for row in report["by_kind"]:
        assert set(row) == {"kind", "energy_wh", "energy_kwh", "intervals", "meters", "sites"}
    for row in report["worst_sites"]:
        assert set(row) == {"site", "residual_wh", "residual_bp", "over_threshold", "partial"}


def test_report_is_deterministic(shared: Shared) -> None:
    first_status, first, _ = balance(shared)
    second_status, second, _ = balance(shared)
    assert first_status == second_status == 1
    assert first == second


def test_help_lists_balance(shared: Shared) -> None:
    with pytest.raises(SystemExit) as excinfo:
        shared("site", "--help", as_json=False)
    assert excinfo.value.code == 0
    with pytest.raises(SystemExit) as excinfo:
        shared("site", "balance", "--help", as_json=False)
    assert excinfo.value.code == 0


def test_help_text_mentions_residual_gate(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["site", "balance", "--help"])
    out = capsys.readouterr().out
    assert "--max-residual-bp" in out
    assert "--from" in out and "--to" in out and "--site" in out
    assert "residual" in out


@pytest.mark.parametrize(
    ("max_bp", "expected_status", "expected_over"),
    [
        (1, 1, ["SITE-01", "SITE-02"]),
        (293, 1, ["SITE-01", "SITE-02"]),
        (294, 1, ["SITE-01"]),
        (500, 1, ["SITE-01"]),
        (1149, 1, ["SITE-01"]),
        (1150, 0, []),
        (5000, 0, []),
        (10_000, 0, []),
    ],
)
def test_threshold_table(
    shared: Shared, max_bp: int, expected_status: int, expected_over: list[str]
) -> None:
    status, report, _ = balance(shared, max_bp=max_bp)
    assert status == expected_status
    assert report["sites_over_threshold"] == expected_over
    assert report["attention_required"] is bool(expected_over)
