"""Avoided-emissions report (``carbon avoided``).

Everything goes through the CLI entry point. The one exception is a
negative (rollback) interval, which ``reading add`` refuses, so that
row is inserted directly -- the restore/direct-edit route the report
must flag and exclude rather than net into the avoided total.

Hand dataset, January 2026 window ``--from 2026-01-01 --to
2026-01-31`` (intervals ending in ``(2026-01-01T00:00,
2026-02-01T00:00]``), caller factor 450 kg CO2e/MWh unless stated:

- SITE-01 (hybrid, operating): generated 3000 kWh, exported 2400,
  both clean. Avoided 1350 kg generation / 1080 kg export,
  certificates 3 / 2 with 400 kWh export remainder.
- SITE-02 (solar, operating): generated 1200 kWh with an estimated
  closing reading (partial), exported 600 clean.
- SITE-03 (wind, operating): generated 800 kWh, no export meter
  (export row partial, ``no_meter``).
- SITE-04 (storage, planned): no meters at all (both rows partial).
- SITE-05 (solar, operating): export meter silent in the window
  (baseline only, next reading in February; partial), generation
  meter retired after reporting 500 kWh (counts, not silent).

Kind totals therefore: export 3000 kWh / 1350 kg / 3 pooled
certificates (2 by site: SITE-01's 2, SITE-02's 0, remainders pool
into the third); generation 5500 kWh / 2475 kg / 5 certificates.
Export and generation are never summed together. An oracle
recomputes the whole payload from the seed tables, so window / kind
/ site / factor sweeps and generated registers assert full-payload
equality, while focused tests pin literal values, exit codes, error
codes and text. Exit 1 means partial metering and nothing else.
"""

from __future__ import annotations

import contextlib
import io
import json
import random
import sqlite3
from collections.abc import Iterator
from datetime import date, timedelta
from itertools import pairwise
from pathlib import Path

import pytest

from solvara.cli import main
from solvara.cli_mutating import MUTATING

FROM, TO = "2026-01-01", "2026-01-31"
FACTOR = "450"
KINDS = ("export", "generation")

# (code, kind, status)
Site = tuple[str, str, str]
# (code, site, kind, asset or None, multiplier, status)
Meter = tuple[str, str, str, str | None, int, str]
# (meter, at, cumulative Wh, quality, is_reset)
Reading = tuple[str, str, int, str, bool]

SITES: list[Site] = [
    ("SITE-01", "hybrid", "operating"),
    ("SITE-02", "solar", "operating"),
    ("SITE-03", "wind", "operating"),
    ("SITE-04", "storage", "planned"),
    ("SITE-05", "solar", "operating"),
]
ASSETS = [
    ("PV-01", "SITE-01", "solar_array"),
    ("PV-02", "SITE-02", "solar_array"),
    ("WTG-03", "SITE-03", "wind_turbine"),
    ("PV-05", "SITE-05", "solar_array"),
]
METERS: list[Meter] = [
    ("GEN-01", "SITE-01", "generation", "PV-01", 1, "active"),
    ("EXP-01", "SITE-01", "export", None, 1, "active"),
    ("IMP-01", "SITE-01", "import", None, 1, "active"),
    ("GEN-02", "SITE-02", "generation", "PV-02", 1, "active"),
    ("EXP-02", "SITE-02", "export", None, 1, "active"),
    ("GEN-03", "SITE-03", "generation", "WTG-03", 1, "active"),
    ("GEN-05", "SITE-05", "generation", "PV-05", 1, "retired"),
    ("EXP-05", "SITE-05", "export", None, 1, "active"),
]


def _r(meter: str, at: str, kwh: int, quality: str = "actual") -> Reading:
    return (meter, at, kwh * 1000, quality, False)


READINGS: list[Reading] = [
    _r("GEN-01", "2025-12-15T00:00:00Z", 900),
    _r("GEN-01", "2026-01-01T00:00:00Z", 1000),
    _r("GEN-01", "2026-01-15T00:00:00Z", 2500),
    _r("GEN-01", "2026-02-01T00:00:00Z", 4000),
    _r("GEN-01", "2026-02-15T00:00:00Z", 4600),
    _r("EXP-01", "2026-01-01T00:00:00Z", 500),
    _r("EXP-01", "2026-02-01T00:00:00Z", 2900),
    _r("IMP-01", "2026-01-01T00:00:00Z", 100),
    _r("IMP-01", "2026-02-01T00:00:00Z", 300),
    _r("GEN-02", "2026-01-01T00:00:00Z", 0),
    _r("GEN-02", "2026-02-01T00:00:00Z", 1200, "estimated"),
    _r("EXP-02", "2026-01-01T00:00:00Z", 200),
    _r("EXP-02", "2026-02-01T00:00:00Z", 800),
    _r("GEN-03", "2026-01-01T00:00:00Z", 0),
    _r("GEN-03", "2026-01-31T23:59:59Z", 800),
    _r("GEN-05", "2026-01-01T00:00:00Z", 100),
    _r("GEN-05", "2026-02-01T00:00:00Z", 600),
    _r("EXP-05", "2026-01-01T00:00:00Z", 700),
    _r("EXP-05", "2026-02-15T00:00:00Z", 900),
]


def _milli(text: str) -> int:
    """Exact decimal text to milli-units, the CLI's factor parsing."""
    sign = -1 if text.startswith("-") else 1
    whole, _, frac = text.lstrip("-").partition(".")
    return sign * (int(whole or "0") * 1000 + int((frac + "000")[:3]))


def _fmt_milli(milli: int) -> str:
    sign = "-" if milli < 0 else ""
    return f"{sign}{abs(milli) // 1000}.{abs(milli) % 1000:03d}"


def _half_up(numerator: int, denominator: int) -> int:
    quotient, remainder = divmod(abs(numerator), denominator)
    if remainder * 2 >= denominator:
        quotient += 1
    return quotient if numerator >= 0 else -quotient


def _bp(numerator: int, denominator: int) -> int | None:
    if denominator == 0:
        return None
    return _half_up(numerator * 10_000, denominator)


def _figures(energy_wh: int, factor_milli: int) -> dict:  # type: ignore[type-arg]
    avoided = _half_up(energy_wh * factor_milli, 1_000_000)
    certificates, remainder = divmod(energy_wh, 1_000_000)
    return {
        "energy_wh": energy_wh,
        "energy_kwh": _fmt_milli(energy_wh),
        "avoided_co2e_kg_milli": avoided,
        "avoided_co2e_kg": _fmt_milli(avoided),
        "avoided_co2e_tonnes": _fmt_milli(_half_up(avoided, 1000)),
        "certificates": certificates,
        "certificate_remainder_wh": remainder,
    }


def oracle(
    sites: list[Site],
    meters: list[Meter],
    readings: list[Reading],
    *,
    from_on: str = FROM,
    to_on: str = TO,
    factor: str = FACTOR,
    site_code: str | None = None,
    kind: str = "both",
    factor_source: str | None = None,
) -> dict:  # type: ignore[type-arg]
    from_day = date.fromisoformat(from_on)
    to_day = date.fromisoformat(to_on)
    factor_milli = _milli(factor)
    kinds = KINDS if kind == "both" else (kind,)
    from_stamp = f"{from_on}T00:00:00Z"
    try:
        end_stamp = f"{(to_day + timedelta(days=1)).isoformat()}T00:00:00Z"
    except OverflowError:
        end_stamp = f"{to_on}T24:00:00Z"
    chosen = sorted(s for s in sites if site_code is None or s[0] == site_code)
    meter_by_code = {m[0]: m for m in meters}
    buckets: dict[tuple[str, str], dict] = {}  # type: ignore[type-arg]
    for site in chosen:
        for energy_kind in kinds:
            buckets[(site[0], energy_kind)] = dict(
                energy_wh=0,
                intervals=0,
                estimated=0,
                resets=0,
                spanning=0,
                negative=0,
                reporting=set(),
            )
    by_meter: dict[str, list[Reading]] = {}
    for reading in readings:
        by_meter.setdefault(reading[0], []).append(reading)
    for code, rows in by_meter.items():
        meter = meter_by_code[code]
        key = (meter[1], meter[2])
        if key not in buckets:
            continue
        bucket = buckets[key]
        for previous, current in pairwise(sorted(rows, key=lambda r: r[1])):
            if not from_stamp < current[1] <= end_stamp:
                continue
            energy = (current[2] if current[4] else current[2] - previous[2]) * meter[4]
            if energy < 0:
                bucket["negative"] += 1
                continue
            if current[4]:
                bucket["resets"] += 1
            bucket["reporting"].add(code)
            bucket["energy_wh"] += energy
            bucket["intervals"] += 1
            if current[3] == "estimated" or previous[3] == "estimated":
                bucket["estimated"] += 1
            if previous[1] < from_stamp:
                bucket["spanning"] += 1
    rows_out: list[dict] = []  # type: ignore[type-arg]
    for site in chosen:
        for energy_kind in kinds:
            bucket = buckets[(site[0], energy_kind)]
            own_meters = [m for m in meters if m[1] == site[0] and m[2] == energy_kind]
            silent = sorted(
                m[0] for m in own_meters if m[5] == "active" and m[0] not in bucket["reporting"]
            )
            reasons = []
            if not own_meters:
                reasons.append("no_meter")
            if silent:
                reasons.append("silent_active_meter")
            for key, reason in (
                ("estimated", "estimated"),
                ("resets", "reset"),
                ("spanning", "spanning"),
                ("negative", "negative_interval"),
            ):
                if bucket[key]:
                    reasons.append(reason)
            rows_out.append(
                {
                    "site": site[0],
                    "site_kind": site[1],
                    "site_status": site[2],
                    "kind": energy_kind,
                    "meter_count": len(own_meters),
                    "active_meter_count": sum(1 for m in own_meters if m[5] == "active"),
                    "meters_reporting": len(bucket["reporting"]),
                    "silent_active_meters": silent,
                    "interval_count": bucket["intervals"],
                    "estimated_intervals": bucket["estimated"],
                    "reset_intervals": bucket["resets"],
                    "spanning_intervals": bucket["spanning"],
                    "negative_intervals": bucket["negative"],
                    **_figures(bucket["energy_wh"], factor_milli),
                    "metered": bool(own_meters),
                    "partial": bool(reasons),
                    "partial_reasons": reasons,
                }
            )
    kind_rows: list[dict] = []  # type: ignore[type-arg]
    for energy_kind in kinds:
        own = [r for r in rows_out if r["kind"] == energy_kind]
        total_wh = sum(r["energy_wh"] for r in own)
        for row in own:
            row["share_bp"] = _bp(row["energy_wh"], total_wh)
        kind_rows.append(
            {
                "kind": energy_kind,
                "site_count": len(own),
                "metered_sites": sum(1 for r in own if r["metered"]),
                "partial_sites": [r["site"] for r in own if r["partial"]],
                "interval_count": sum(r["interval_count"] for r in own),
                **_figures(total_wh, factor_milli),
                "certificates_by_site": sum(r["certificates"] for r in own),
                "partial": any(r["partial"] for r in own),
            }
        )
    site_rows: list[dict] = []  # type: ignore[type-arg]
    for site in chosen:
        own = [r for r in rows_out if r["site"] == site[0]]
        entry: dict = {  # type: ignore[type-arg]
            "site": site[0],
            "site_kind": site[1],
            "site_status": site[2],
            "partial": any(r["partial"] for r in own),
            "partial_kinds": [r["kind"] for r in own if r["partial"]],
        }
        for energy_kind in KINDS:
            match = next((r for r in own if r["kind"] == energy_kind), None)
            entry[f"{energy_kind}_wh"] = match["energy_wh"] if match else None
            entry[f"{energy_kind}_avoided_co2e_kg"] = match["avoided_co2e_kg"] if match else None
        site_rows.append(entry)
    partial_rows = [r for r in rows_out if r["partial"]]
    return {
        "from": from_on,
        "to": to_on,
        "days": (to_day - from_day).days + 1,
        "site": site_code,
        "kind": kind,
        "factor_kg_co2e_per_mwh": _fmt_milli(factor_milli),
        "factor_kg_co2e_per_mwh_milli": factor_milli,
        "factor_basis": "caller_supplied",
        "factor_source": factor_source,
        "site_count": len(chosen),
        "row_count": len(rows_out),
        "partial": bool(partial_rows),
        "partial_rows": len(partial_rows),
        "partial_sites": sorted({r["site"] for r in partial_rows}),
        "rows": rows_out,
        "kinds": kind_rows,
        "sites": site_rows,
    }


class Shared:
    """One CLI-built register; avoided calls against it are reads."""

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
    assets: list[tuple[str, str, str]],
    meters: list[Meter],
    readings: list[Reading],
) -> None:
    for code, kind, _status in sites:
        register.must(
            "site",
            "add",
            code,
            "--name",
            code,
            "--kind",
            kind,
            "--grid-limit-kw",
            "1000",
        )
    for code, site, kind in assets:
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
            "500",
        ]
        if kind == "battery":
            argv += ["--capacity-kwh", "1000"]
        register.must(*argv)
        register.must("asset", "status", code, "installed")
        register.must("asset", "status", code, "operating")
    asset_sites = {site for _code, site, _kind in assets}
    for code, kind, status in sites:
        if status == "operating" and code not in asset_sites:
            # Operating status requires an operating asset; registers
            # that only exercise export metering get a plain array.
            auto_kind = {"wind": "wind_turbine", "storage": "battery"}.get(kind, "solar_array")
            argv = [
                "asset",
                "add",
                f"AUTO-{code}",
                "--site",
                code,
                "--kind",
                auto_kind,
                "--name",
                f"AUTO-{code}",
                "--rated-kw",
                "500",
            ]
            if auto_kind == "battery":
                argv += ["--capacity-kwh", "1000"]
            register.must(*argv)
            register.must("asset", "status", f"AUTO-{code}", "installed")
            register.must("asset", "status", f"AUTO-{code}", "operating")
        if status == "operating":
            register.must("site", "status", code, "commissioning")
            register.must("site", "status", code, "operating")
    for code, site, kind, asset, multiplier, _status in meters:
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
    for code, _site, _kind, _asset, _mult, status in meters:
        if status == "retired":
            register.must("meter", "retire", code)


@pytest.fixture(scope="module")
def shared(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Shared]:
    register = Shared(tmp_path_factory.mktemp("carbon-avoided") / "fleet.db")
    _build(register, SITES, ASSETS, METERS, READINGS)
    yield register


def avoided(
    register: Shared,
    from_on: str = FROM,
    to_on: str = TO,
    *,
    factor: str = FACTOR,
    site: str | None = None,
    kind: str | None = None,
    source: str | None = None,
    actor: str = "ops.lead",
    as_json: bool = True,
) -> tuple[int, dict, str]:  # type: ignore[type-arg]
    argv = [
        "carbon",
        "avoided",
        "--from",
        from_on,
        "--to",
        to_on,
        "--factor-kg-per-mwh",
        factor,
    ]
    if site:
        argv += ["--site", site]
    if kind:
        argv += ["--kind", kind]
    if source is not None:
        argv += ["--factor-source", source]
    status, payload, text = register(*argv, actor=actor, as_json=as_json)
    report = payload["carbon_avoided"] if isinstance(payload, dict) else {}
    return status, report if isinstance(report, dict) else {}, text


def row(report: dict, site: str, kind: str) -> dict:  # type: ignore[type-arg]
    return next(r for r in report["rows"] if r["site"] == site and r["kind"] == kind)


def kind_row(report: dict, kind: str) -> dict:  # type: ignore[type-arg]
    return next(r for r in report["kinds"] if r["kind"] == kind)


def site_row(report: dict, site: str) -> dict:  # type: ignore[type-arg]
    return next(r for r in report["sites"] if r["site"] == site)


# ---------------------------------------------------------------------------
# Hand dataset: literal pins
# ---------------------------------------------------------------------------


def test_january_full_payload_matches_oracle(shared: Shared) -> None:
    status, report, _ = avoided(shared)
    assert status == 1  # partial metering somewhere in the fleet
    assert report == oracle(SITES, METERS, READINGS)


def test_headline_fields_and_factor_echo(shared: Shared) -> None:
    _, report, _ = avoided(shared, source="CallerPolicy2026")
    assert report["from"] == "2026-01-01"
    assert report["to"] == "2026-01-31"
    assert report["days"] == 31
    assert report["site"] is None
    assert report["kind"] == "both"
    assert report["factor_kg_co2e_per_mwh"] == "450.000"
    assert report["factor_kg_co2e_per_mwh_milli"] == 450_000
    assert report["factor_basis"] == "caller_supplied"
    assert report["factor_source"] == "CallerPolicy2026"
    assert report["site_count"] == 5
    assert report["row_count"] == 10
    assert report["partial"] is True
    # SITE-02 generation, SITE-03 export, SITE-04 both, SITE-05 export.
    assert report["partial_rows"] == 5
    assert report["partial_sites"] == ["SITE-02", "SITE-03", "SITE-04", "SITE-05"]
    # No combined export+generation total exists to double count.
    assert "energy_wh" not in report
    assert "avoided_co2e_kg" not in report
    assert "certificates" not in report


def test_site01_clean_rows_literals(shared: Shared) -> None:
    status, report, _ = avoided(shared, site="SITE-01")
    assert status == 0
    export = row(report, "SITE-01", "export")
    assert export["site_kind"] == "hybrid"
    assert export["site_status"] == "operating"
    assert export["meter_count"] == 1
    assert export["active_meter_count"] == 1
    assert export["meters_reporting"] == 1
    assert export["silent_active_meters"] == []
    assert export["interval_count"] == 1
    assert export["estimated_intervals"] == 0
    assert export["reset_intervals"] == 0
    assert export["spanning_intervals"] == 0
    assert export["negative_intervals"] == 0
    assert export["energy_wh"] == 2_400_000
    assert export["energy_kwh"] == "2400.000"
    assert export["avoided_co2e_kg_milli"] == 1_080_000
    assert export["avoided_co2e_kg"] == "1080.000"
    assert export["avoided_co2e_tonnes"] == "1.080"
    assert export["certificates"] == 2
    assert export["certificate_remainder_wh"] == 400_000
    assert export["share_bp"] == 10_000
    assert export["metered"] is True
    assert export["partial"] is False
    assert export["partial_reasons"] == []
    generation = row(report, "SITE-01", "generation")
    # Two intervals: Jan 1->15 (1500 kWh) and Jan 15->Feb 1 (1500).
    # The Dec 15->Jan 1 interval ends on the bound and is excluded;
    # the Feb 1->15 interval ends after the window and is excluded.
    assert generation["interval_count"] == 2
    assert generation["energy_wh"] == 3_000_000
    assert generation["avoided_co2e_kg"] == "1350.000"
    assert generation["avoided_co2e_tonnes"] == "1.350"
    assert generation["certificates"] == 3
    assert generation["certificate_remainder_wh"] == 0
    assert generation["partial"] is False
    # Import metering never leaks into either kind.
    assert report["row_count"] == 2
    assert kind_row(report, "export")["energy_wh"] == 2_400_000
    assert kind_row(report, "generation")["energy_wh"] == 3_000_000


def test_kind_rollups_and_certificate_pooling(shared: Shared) -> None:
    _, report, _ = avoided(shared)
    export = kind_row(report, "export")
    assert export["site_count"] == 5
    assert export["metered_sites"] == 3
    assert export["partial_sites"] == ["SITE-03", "SITE-04", "SITE-05"]
    assert export["interval_count"] == 2
    assert export["energy_wh"] == 3_000_000
    assert export["energy_kwh"] == "3000.000"
    assert export["avoided_co2e_kg"] == "1350.000"
    assert export["avoided_co2e_tonnes"] == "1.350"
    # Pooled remainders (400 + 600 kWh) make a third certificate
    # that no single site earned alone; both figures are stated.
    assert export["certificates"] == 3
    assert export["certificates_by_site"] == 2
    assert export["certificate_remainder_wh"] == 0
    assert export["partial"] is True
    generation = kind_row(report, "generation")
    assert generation["metered_sites"] == 4
    assert generation["partial_sites"] == ["SITE-02", "SITE-04"]
    assert generation["interval_count"] == 5
    assert generation["energy_wh"] == 5_500_000
    assert generation["avoided_co2e_kg"] == "2475.000"
    assert generation["avoided_co2e_tonnes"] == "2.475"
    assert generation["certificates"] == 5
    assert generation["certificates_by_site"] == 4
    assert generation["certificate_remainder_wh"] == 500_000
    assert generation["partial"] is True
    # Shares are of the kind total, half-up basis points.
    assert row(report, "SITE-01", "export")["share_bp"] == 8000
    assert row(report, "SITE-02", "export")["share_bp"] == 2000
    assert row(report, "SITE-03", "export")["share_bp"] == 0
    assert row(report, "SITE-01", "generation")["share_bp"] == 5455
    assert row(report, "SITE-02", "generation")["share_bp"] == 2182
    assert row(report, "SITE-03", "generation")["share_bp"] == 1455
    assert row(report, "SITE-05", "generation")["share_bp"] == 909


def test_site_rollups_literals(shared: Shared) -> None:
    _, report, _ = avoided(shared)
    site01 = site_row(report, "SITE-01")
    assert site01 == {
        "site": "SITE-01",
        "site_kind": "hybrid",
        "site_status": "operating",
        "partial": False,
        "partial_kinds": [],
        "export_wh": 2_400_000,
        "export_avoided_co2e_kg": "1080.000",
        "generation_wh": 3_000_000,
        "generation_avoided_co2e_kg": "1350.000",
    }
    site04 = site_row(report, "SITE-04")
    assert site04["partial"] is True
    assert site04["partial_kinds"] == ["export", "generation"]
    assert site04["export_wh"] == 0
    assert site04["generation_avoided_co2e_kg"] == "0.000"
    site05 = site_row(report, "SITE-05")
    assert site05["partial_kinds"] == ["export"]
    assert site05["generation_wh"] == 500_000
    assert [s["site"] for s in report["sites"]] == [
        "SITE-01",
        "SITE-02",
        "SITE-03",
        "SITE-04",
        "SITE-05",
    ]
    assert [(r["site"], r["kind"]) for r in report["rows"]] == [
        (site, kind)
        for site in ("SITE-01", "SITE-02", "SITE-03", "SITE-04", "SITE-05")
        for kind in KINDS
    ]


def test_estimated_closing_reading_is_partial(shared: Shared) -> None:
    status, report, _ = avoided(shared, site="SITE-02")
    assert status == 1
    generation = row(report, "SITE-02", "generation")
    assert generation["energy_wh"] == 1_200_000
    assert generation["avoided_co2e_kg"] == "540.000"
    assert generation["estimated_intervals"] == 1
    assert generation["partial"] is True
    assert generation["partial_reasons"] == ["estimated"]
    export = row(report, "SITE-02", "export")
    assert export["energy_wh"] == 600_000
    assert export["certificates"] == 0
    assert export["certificate_remainder_wh"] == 600_000
    assert export["partial"] is False


def test_no_meter_rows_are_partial_not_zero_claims(shared: Shared) -> None:
    status, report, _ = avoided(shared, site="SITE-03")
    assert status == 1
    export = row(report, "SITE-03", "export")
    assert export["meter_count"] == 0
    assert export["active_meter_count"] == 0
    assert export["meters_reporting"] == 0
    assert export["metered"] is False
    assert export["energy_wh"] == 0
    assert export["avoided_co2e_kg"] == "0.000"
    assert export["partial_reasons"] == ["no_meter"]
    generation = row(report, "SITE-03", "generation")
    # Closing reading at Jan 31 23:59:59 is inside the inclusive window.
    assert generation["energy_wh"] == 800_000
    assert generation["avoided_co2e_kg"] == "360.000"
    assert generation["partial"] is False
    # Restricting to the metered kind is a clean, exit-0 answer.
    status, report, _ = avoided(shared, site="SITE-03", kind="generation")
    assert status == 0
    assert report["row_count"] == 1
    assert report["kinds"][0]["kind"] == "generation"
    assert site_row(report, "SITE-03")["export_wh"] is None
    assert site_row(report, "SITE-03")["export_avoided_co2e_kg"] is None


def test_silent_active_and_retired_reporting(shared: Shared) -> None:
    status, report, _ = avoided(shared, site="SITE-05")
    assert status == 1
    export = row(report, "SITE-05", "export")
    assert export["meter_count"] == 1
    assert export["meters_reporting"] == 0
    assert export["silent_active_meters"] == ["EXP-05"]
    assert export["interval_count"] == 0
    assert export["partial_reasons"] == ["silent_active_meter"]
    generation = row(report, "SITE-05", "generation")
    # A retired meter's in-window intervals still count, and a
    # retired meter is never "silent" for reporting nothing later.
    assert generation["active_meter_count"] == 0
    assert generation["meters_reporting"] == 1
    assert generation["silent_active_meters"] == []
    assert generation["energy_wh"] == 500_000
    assert generation["partial"] is False


def test_kind_filter_scopes_rows_and_exit(shared: Shared) -> None:
    status, report, _ = avoided(shared, kind="export")
    assert status == 1
    assert report == oracle(SITES, METERS, READINGS, kind="export")
    assert [r["kind"] for r in report["rows"]] == ["export"] * 5
    assert [k["kind"] for k in report["kinds"]] == ["export"]
    status, report, _ = avoided(shared, kind="generation", site="SITE-01")
    assert status == 0
    assert report["partial"] is False
    assert site_row(report, "SITE-01")["generation_wh"] == 3_000_000
    assert site_row(report, "SITE-01")["export_wh"] is None


def test_factor_scales_exactly_and_zero_is_clean(shared: Shared) -> None:
    status, report, _ = avoided(shared, site="SITE-01", factor="450.5")
    assert status == 0
    assert report["factor_kg_co2e_per_mwh"] == "450.500"
    assert report["factor_kg_co2e_per_mwh_milli"] == 450_500
    # 2.4 MWh * 450.5 = 1081.2 kg; 3 MWh * 450.5 = 1351.5 kg.
    assert row(report, "SITE-01", "export")["avoided_co2e_kg"] == "1081.200"
    assert row(report, "SITE-01", "generation")["avoided_co2e_kg"] == "1351.500"
    status, report, _ = avoided(shared, site="SITE-01", factor="0")
    assert status == 0
    assert report["partial"] is False
    for entry in report["rows"]:
        assert entry["avoided_co2e_kg_milli"] == 0
        assert entry["avoided_co2e_kg"] == "0.000"
        assert entry["avoided_co2e_tonnes"] == "0.000"
    # Certificates are energy-derived and survive a zero factor.
    assert kind_row(report, "export")["certificates"] == 2
    status, report, _ = avoided(shared, site="SITE-01", factor="0.001")
    assert status == 0
    # 2.4 MWh at 0.001 kg/MWh = 0.0024 kg = 2.4 milli-kg, half-up 2.
    assert row(report, "SITE-01", "export")["avoided_co2e_kg_milli"] == 2
    assert row(report, "SITE-01", "export")["avoided_co2e_kg"] == "0.002"
    # 3 MWh at 0.001 = exactly 3 milli-kg.
    assert row(report, "SITE-01", "generation")["avoided_co2e_kg"] == "0.003"


def test_text_output_headline_and_tables(shared: Shared) -> None:
    status, _report, text = avoided(shared, as_json=False)
    assert status == 1
    assert "5 sites, 10 site/kind rows over 31 days at 450.000" in text
    assert "kg CO2e/MWh (caller-supplied); 5 partial rows" in text
    assert "export" in text
    assert "generation" in text
    assert "SITE-01" in text
    assert "1080.000" in text
    status, _report, text = avoided(shared, site="SITE-01", as_json=False)
    assert status == 0
    assert "1 sites, 2 site/kind rows over 31 days" in text
    assert "0 partial rows" in text


def test_read_only_and_repeatable(shared: Shared) -> None:
    def counts() -> tuple[int, int, int]:
        with sqlite3.connect(shared.db_path) as conn:
            return tuple(  # type: ignore[return-value]
                conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
                for table in ("readings", "meters", "audit_log")
            )

    before = counts()
    first = avoided(shared)
    second = avoided(shared, factor="123.456", source="WhatIf")
    third = avoided(shared)
    assert counts() == before
    assert first == third
    assert second[1]["factor_kg_co2e_per_mwh"] == "123.456"


def test_not_classified_mutating_and_reader_actor(shared: Shared) -> None:
    assert "carbon avoided" not in MUTATING
    status, report, _ = avoided(shared, site="SITE-01", actor="reader.one")
    assert status == 0
    assert report["site"] == "SITE-01"


# ---------------------------------------------------------------------------
# Sweeps against the oracle: windows, kinds, sites, factors
# ---------------------------------------------------------------------------

WINDOWS = [
    ("2026-01-01", "2026-01-31"),
    ("2026-01-01", "2026-01-01"),
    ("2026-01-15", "2026-01-31"),
    ("2026-01-16", "2026-01-31"),
    ("2025-12-01", "2025-12-31"),
    ("2025-12-15", "2026-01-14"),
    ("2026-02-01", "2026-02-28"),
    ("2026-02-02", "2026-02-28"),
    ("2026-01-01", "2026-02-28"),
    ("2025-01-01", "2026-12-31"),
    ("2026-03-01", "2026-03-31"),
    ("2024-02-01", "2024-02-29"),
]


@pytest.mark.parametrize(("from_on", "to_on"), WINDOWS)
def test_window_sweep_matches_oracle(shared: Shared, from_on: str, to_on: str) -> None:
    status, report, _ = avoided(shared, from_on, to_on)
    expected = oracle(SITES, METERS, READINGS, from_on=from_on, to_on=to_on)
    assert report == expected
    assert status == (1 if expected["partial"] else 0)


@pytest.mark.parametrize("kind", ["export", "generation", "both"])
@pytest.mark.parametrize(("from_on", "to_on"), WINDOWS)
def test_window_kind_sweep_matches_oracle(
    shared: Shared, from_on: str, to_on: str, kind: str
) -> None:
    status, report, _ = avoided(shared, from_on, to_on, kind=kind)
    expected = oracle(SITES, METERS, READINGS, from_on=from_on, to_on=to_on, kind=kind)
    assert report == expected
    assert status == (1 if expected["partial"] else 0)


@pytest.mark.parametrize("site", ["SITE-01", "SITE-02", "SITE-03", "SITE-04", "SITE-05"])
@pytest.mark.parametrize("kind", ["export", "generation", "both"])
def test_site_kind_sweep_matches_oracle(shared: Shared, site: str, kind: str) -> None:
    status, report, _ = avoided(shared, site=site, kind=kind)
    expected = oracle(SITES, METERS, READINGS, site_code=site, kind=kind)
    assert report == expected
    assert status == (1 if expected["partial"] else 0)


@pytest.mark.parametrize(
    "factor",
    ["0", "0.001", "0.5", "1", "12.345", "450", "450.500", "999.999", "1000", "12345.678"],
)
def test_factor_sweep_matches_oracle(shared: Shared, factor: str) -> None:
    status, report, _ = avoided(shared, factor=factor)
    assert report == oracle(SITES, METERS, READINGS, factor=factor)
    assert status == 1  # partial metering is factor-independent


@pytest.mark.parametrize(
    ("from_on", "to_on", "days"),
    [
        ("2026-01-01", "2026-01-01", 1),
        ("2026-01-01", "2026-01-31", 31),
        ("2024-02-01", "2024-02-29", 29),
        ("2026-02-01", "2026-02-28", 28),
        ("2025-12-31", "2026-01-01", 2),
        ("2026-01-01", "2026-12-31", 365),
        ("2024-01-01", "2024-12-31", 366),
    ],
)
def test_day_counts(shared: Shared, from_on: str, to_on: str, days: int) -> None:
    _status, report, _ = avoided(shared, from_on, to_on, site="SITE-01")
    assert report["days"] == days
    assert report["from"] == from_on
    assert report["to"] == to_on


def test_single_day_window_attribution(shared: Shared) -> None:
    # Jan 31 alone: SITE-03's interval ends Jan 31 23:59:59 and its
    # previous reading is Jan 1, before the window: spanning, and
    # the whole 800 kWh is attributed to the ending day.
    status, report, _ = avoided(
        shared, "2026-01-31", "2026-01-31", site="SITE-03", kind="generation"
    )
    assert status == 1
    generation = row(report, "SITE-03", "generation")
    assert generation["energy_wh"] == 800_000
    assert generation["spanning_intervals"] == 1
    assert generation["partial_reasons"] == ["spanning"]
    # Jan 1 alone: no interval ends in (Jan 1 00:00, Jan 2 00:00]
    # for SITE-01, so both active meters are silent, not zero-clean.
    status, report, _ = avoided(shared, "2026-01-01", "2026-01-01", site="SITE-01")
    assert status == 1
    for entry in report["rows"]:
        assert entry["energy_wh"] == 0
        assert entry["partial_reasons"] == ["silent_active_meter"]


def test_february_window_uses_february_intervals(shared: Shared) -> None:
    status, report, _ = avoided(shared, "2026-02-01", "2026-02-28", site="SITE-01")
    assert status == 1
    generation = row(report, "SITE-01", "generation")
    # Feb 1->15 interval: 600 kWh, previous reading on the bound.
    assert generation["energy_wh"] == 600_000
    assert generation["partial"] is False
    export = row(report, "SITE-01", "export")
    # No export interval ends in February: silent, not zero.
    assert export["energy_wh"] == 0
    assert export["partial_reasons"] == ["silent_active_meter"]
    # SITE-05's export interval ends Feb 15 but starts Jan 1:
    # spanning, 200 kWh attributed to February.
    status, report, _ = avoided(shared, "2026-02-01", "2026-02-28", site="SITE-05", kind="export")
    assert status == 1
    export = row(report, "SITE-05", "export")
    assert export["energy_wh"] == 200_000
    assert export["spanning_intervals"] == 1
    assert export["partial_reasons"] == ["spanning"]


def test_empty_window_before_any_reading(shared: Shared) -> None:
    status, report, _ = avoided(shared, "2025-06-01", "2025-06-30")
    assert status == 1
    # Nine of ten: SITE-05's retired generation meter reporting
    # nothing in 2025 is not partial metering.
    assert report["partial_rows"] == 9
    assert row(report, "SITE-05", "generation")["partial"] is False
    for entry in report["rows"]:
        assert entry["energy_wh"] == 0
        assert entry["avoided_co2e_kg"] == "0.000"
        assert entry["share_bp"] is None
    for entry in report["kinds"]:
        assert entry["energy_wh"] == 0
        assert entry["certificates"] == 0
        assert entry["partial"] is True


def test_factor_source_echo_and_strip(shared: Shared) -> None:
    _status, report, _ = avoided(shared, site="SITE-01", source="  Policy A  ")
    assert report["factor_source"] == "Policy A"
    _status, report, _ = avoided(shared, site="SITE-01", source="")
    assert report["factor_source"] is None
    _status, report, _ = avoided(shared, site="SITE-01")
    assert report["factor_source"] is None
    assert report["factor_basis"] == "caller_supplied"


# ---------------------------------------------------------------------------
# Validation and error codes
# ---------------------------------------------------------------------------


def _error(register: Shared, *argv: str) -> tuple[int, str]:
    status, payload, _text = register(*argv)
    assert status in (1, 2), argv
    assert isinstance(payload, dict)
    return status, str(payload["error"])


def _argv(**over: str) -> list[str]:
    fields = {
        "--from": FROM,
        "--to": TO,
        "--factor-kg-per-mwh": FACTOR,
    }
    fields.update(over)
    argv = ["carbon", "avoided"]
    for flag, value in fields.items():
        if value:
            argv += [flag, value]
    return argv


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"--from": "2026-13-01"}, "bad_date"),
        ({"--from": "01/01/2026"}, "bad_date"),
        ({"--from": "2026-01-01T00:00:00Z"}, "bad_date"),
        ({"--to": "2026-02-30"}, "bad_date"),
        ({"--to": "not-a-date"}, "bad_date"),
        ({"--from": "2026-02-01", "--to": "2026-01-31"}, "bad_period"),
        ({"--from": "2026-01-02", "--to": "2026-01-01"}, "bad_period"),
        ({"--factor-kg-per-mwh": "-1"}, "negative_value"),
        ({"--factor-kg-per-mwh": "-0.001"}, "negative_value"),
        ({"--factor-kg-per-mwh": "450.0001"}, "fractional_unit"),
        ({"--factor-kg-per-mwh": "0.0005"}, "fractional_unit"),
        ({"--factor-kg-per-mwh": "abc"}, "not_a_number"),
        ({"--factor-kg-per-mwh": "1_000"}, "not_a_number"),
        ({"--factor-kg-per-mwh": "NaN"}, "not_finite"),
        ({"--factor-kg-per-mwh": "inf"}, "not_finite"),
        ({"--factor-kg-per-mwh": "1e999999"}, "out_of_range"),
    ],
)
def test_validation_errors(shared: Shared, over: dict, code: str) -> None:  # type: ignore[type-arg]
    status, error = _error(shared, *_argv(**over))
    assert status == 2
    assert error == code


def test_unknown_site_is_not_found(shared: Shared) -> None:
    status, error = _error(shared, *_argv(), "--site", "SITE-99")
    assert status in (1, 2)
    assert error == "site_not_found"


def test_factor_source_too_long(shared: Shared) -> None:
    status, error = _error(shared, *_argv(), "--factor-source", "x" * 201)
    assert status == 2
    assert error == "value_too_long"
    status, report, _ = avoided(shared, site="SITE-01", source="x" * 200)
    assert status == 0
    assert report["factor_source"] == "x" * 200


@pytest.mark.parametrize(
    "argv",
    [
        ["carbon", "avoided", "--to", TO, "--factor-kg-per-mwh", FACTOR],
        ["carbon", "avoided", "--from", FROM, "--factor-kg-per-mwh", FACTOR],
        ["carbon", "avoided", "--from", FROM, "--to", TO],
        ["carbon", "avoided"],
        [
            "carbon",
            "avoided",
            "--from",
            FROM,
            "--to",
            TO,
            "--factor-kg-per-mwh",
            FACTOR,
            "--kind",
            "import",
        ],
        [
            "carbon",
            "avoided",
            "--from",
            FROM,
            "--to",
            TO,
            "--factor-kg-per-mwh",
            FACTOR,
            "--kind",
            "charge",
        ],
        [
            "carbon",
            "avoided",
            "--from",
            FROM,
            "--to",
            TO,
            "--factor-kg-per-mwh",
            FACTOR,
            "--bogus",
            "x",
        ],
    ],
)
def test_argparse_refusals(shared: Shared, argv: list[str]) -> None:
    # The factor has no default: omitting it is a usage error, never
    # a silently invented grid factor.
    with pytest.raises(SystemExit) as excinfo:
        shared(*argv)
    assert excinfo.value.code == 2


def test_factor_spellings_exact_decimal(shared: Shared) -> None:
    for text, milli, rendered in [
        ("450", 450_000, "450.000"),
        ("450.0", 450_000, "450.000"),
        ("450.500", 450_500, "450.500"),
        ("+450", 450_000, "450.000"),
        (".5", 500, "0.500"),
        ("0.001", 1, "0.001"),
        ("1000000", 1_000_000_000, "1000000.000"),
    ]:
        status, report, _ = avoided(shared, site="SITE-01", factor=text)
        assert status == 0, text
        assert report["factor_kg_co2e_per_mwh_milli"] == milli
        assert report["factor_kg_co2e_per_mwh"] == rendered


def test_date_max_window_does_not_overflow(shared: Shared) -> None:
    status, report, _ = avoided(shared, "9999-12-31", "9999-12-31", site="SITE-01")
    assert status == 1  # silent meters, but no crash at the calendar edge
    assert report["days"] == 1
    assert report["to"] == "9999-12-31"
    status, report, _ = avoided(shared, "0001-01-01", "0001-01-31", site="SITE-01")
    assert status == 1
    assert report["days"] == 31


# ---------------------------------------------------------------------------
# Focused registers: partial reasons, rounding, multipliers, pooling
# ---------------------------------------------------------------------------


def _register(
    tmp_path: Path,
    sites: list[Site],
    assets: list[tuple[str, str, str]],
    meters: list[Meter],
    readings: list[Reading],
) -> Shared:
    register = Shared(tmp_path / "fleet.db")
    _build(register, sites, assets, meters, readings)
    return register


def _one_site(
    tmp_path: Path,
    readings: list[Reading],
    *,
    meters: list[Meter] | None = None,
    assets: list[tuple[str, str, str]] | None = None,
) -> Shared:
    return _register(
        tmp_path,
        [("SITE-01", "hybrid", "operating")],
        assets if assets is not None else [("PV-01", "SITE-01", "solar_array")],
        meters
        if meters is not None
        else [
            ("EXP-01", "SITE-01", "export", None, 1, "active"),
            ("GEN-01", "SITE-01", "generation", "PV-01", 1, "active"),
        ],
        readings,
    )


def _both_clean(export_kwh: int = 1000, generation_kwh: int = 1000) -> list[Reading]:
    return [
        _r("EXP-01", "2026-01-01T00:00:00Z", 0),
        _r("EXP-01", "2026-02-01T00:00:00Z", export_kwh),
        _r("GEN-01", "2026-01-01T00:00:00Z", 0),
        _r("GEN-01", "2026-02-01T00:00:00Z", generation_kwh),
    ]


def test_flat_counters_are_zero_not_partial(tmp_path: Path) -> None:
    register = _one_site(tmp_path, _both_clean(0, 0))
    status, report, _ = avoided(register)
    assert status == 0
    assert report["partial"] is False
    for entry in report["rows"]:
        assert entry["energy_wh"] == 0
        assert entry["interval_count"] == 1
        assert entry["meters_reporting"] == 1
        assert entry["share_bp"] is None
        assert entry["certificates"] == 0
        assert entry["certificate_remainder_wh"] == 0


def test_estimated_previous_reading_is_partial(tmp_path: Path) -> None:
    readings = _both_clean()
    readings[0] = _r("EXP-01", "2026-01-01T00:00:00Z", 0, "estimated")
    register = _one_site(tmp_path, readings)
    status, report, _ = avoided(register)
    assert status == 1
    export = row(report, "SITE-01", "export")
    assert export["estimated_intervals"] == 1
    assert export["partial_reasons"] == ["estimated"]
    assert row(report, "SITE-01", "generation")["partial"] is False


def test_reset_interval_counts_new_counter_partial(tmp_path: Path) -> None:
    readings = [
        _r("EXP-01", "2026-01-01T00:00:00Z", 5000),
        ("EXP-01", "2026-01-20T00:00:00Z", 300_000, "actual", True),
        _r("EXP-01", "2026-02-01T00:00:00Z", 700),
        _r("GEN-01", "2026-01-01T00:00:00Z", 0),
        _r("GEN-01", "2026-02-01T00:00:00Z", 1000),
    ]
    register = _one_site(tmp_path, readings)
    status, report, _ = avoided(register)
    assert status == 1
    export = row(report, "SITE-01", "export")
    # Reset delta is the new counter (300 kWh), then 400 kWh more.
    assert export["energy_wh"] == 700_000
    assert export["interval_count"] == 2
    assert export["reset_intervals"] == 1
    assert export["partial_reasons"] == ["reset"]
    assert export["avoided_co2e_kg"] == "315.000"


def test_spanning_interval_partial_but_counted(tmp_path: Path) -> None:
    readings = [
        _r("EXP-01", "2025-12-20T00:00:00Z", 0),
        _r("EXP-01", "2026-01-20T00:00:00Z", 1000),
        _r("GEN-01", "2026-01-01T00:00:00Z", 0),
        _r("GEN-01", "2026-02-01T00:00:00Z", 1000),
    ]
    register = _one_site(tmp_path, readings)
    status, report, _ = avoided(register)
    assert status == 1
    export = row(report, "SITE-01", "export")
    assert export["energy_wh"] == 1_000_000
    assert export["spanning_intervals"] == 1
    assert export["partial_reasons"] == ["spanning"]
    # Widening the window to cover the previous reading cleans it.
    status, report, _ = avoided(register, "2025-12-20", "2026-01-31")
    assert status == 0
    assert row(report, "SITE-01", "export")["partial"] is False


def test_negative_interval_excluded_and_partial(tmp_path: Path) -> None:
    register = _one_site(tmp_path, _both_clean())
    with sqlite3.connect(register.db_path) as conn:
        meter_id = conn.execute("SELECT id FROM meters WHERE code = 'EXP-01'").fetchone()[0]
        conn.execute(
            "INSERT INTO readings(meter_id, at, cumulative_wh, quality,"
            " is_reset, note, created_at) VALUES (?, ?, ?, 'actual', 0, '', ?)",
            (meter_id, "2026-01-15T00:00:00Z", 2_000_000, "2026-01-15T00:00:00Z"),
        )
    status, report, _ = avoided(register)
    assert status == 1
    export = row(report, "SITE-01", "export")
    # Jan 1->15 counts 2000 kWh; Jan 15->Feb 1 rolls back to
    # 1000 kWh and is excluded, never netted against the total.
    assert export["energy_wh"] == 2_000_000
    assert export["interval_count"] == 1
    assert export["negative_intervals"] == 1
    assert export["partial_reasons"] == ["negative_interval"]
    assert export["avoided_co2e_kg"] == "900.000"


def test_multiple_meters_same_kind_sum_and_silence(tmp_path: Path) -> None:
    meters: list[Meter] = [
        ("EXP-01", "SITE-01", "export", None, 1, "active"),
        ("EXP-02", "SITE-01", "export", None, 1, "active"),
        ("GEN-01", "SITE-01", "generation", "PV-01", 1, "active"),
        ("GEN-02", "SITE-01", "generation", "PV-01", 1, "retired"),
    ]
    readings = [
        _r("EXP-01", "2026-01-01T00:00:00Z", 0),
        _r("EXP-01", "2026-02-01T00:00:00Z", 600),
        _r("EXP-02", "2026-01-01T00:00:00Z", 0),
        _r("GEN-01", "2026-01-01T00:00:00Z", 0),
        _r("GEN-01", "2026-02-01T00:00:00Z", 900),
    ]
    register = _one_site(tmp_path, readings, meters=meters)
    status, report, _ = avoided(register)
    assert status == 1
    export = row(report, "SITE-01", "export")
    assert export["meter_count"] == 2
    assert export["meters_reporting"] == 1
    assert export["silent_active_meters"] == ["EXP-02"]
    assert export["energy_wh"] == 600_000
    generation = row(report, "SITE-01", "generation")
    # Retired GEN-02 never reported and is not silent; GEN-01 is clean.
    assert generation["meter_count"] == 2
    assert generation["active_meter_count"] == 1
    assert generation["silent_active_meters"] == []
    assert generation["partial"] is False


def test_meter_multiplier_applies(tmp_path: Path) -> None:
    meters: list[Meter] = [
        ("EXP-01", "SITE-01", "export", None, 10, "active"),
        ("GEN-01", "SITE-01", "generation", "PV-01", 1, "active"),
    ]
    register = _one_site(tmp_path, _both_clean(240, 1000), meters=meters)
    status, report, _ = avoided(register)
    assert status == 0
    export = row(report, "SITE-01", "export")
    assert export["energy_wh"] == 2_400_000
    assert export["avoided_co2e_kg"] == "1080.000"
    assert export["certificates"] == 2


def test_half_up_rounding_edges(tmp_path: Path) -> None:
    # 1 Wh at 500 kg/MWh = 0.5 milli-kg, half-up to 1.
    readings = [
        ("EXP-01", "2026-01-01T00:00:00Z", 0, "actual", False),
        ("EXP-01", "2026-02-01T00:00:00Z", 1, "actual", False),
        ("GEN-01", "2026-01-01T00:00:00Z", 0, "actual", False),
        ("GEN-01", "2026-02-01T00:00:00Z", 3, "actual", False),
    ]
    register = _one_site(tmp_path, readings)
    status, report, _ = avoided(register, factor="500")
    assert status == 0
    assert row(report, "SITE-01", "export")["avoided_co2e_kg_milli"] == 1
    assert row(report, "SITE-01", "export")["avoided_co2e_kg"] == "0.001"
    # 3 Wh at 500 = 1.5 milli-kg, half-up to 2 (never banker's).
    assert row(report, "SITE-01", "generation")["avoided_co2e_kg_milli"] == 2
    # Just under half rounds down: 1 Wh at 499.999 kg/MWh.
    _status, report, _ = avoided(register, factor="499.999")
    assert row(report, "SITE-01", "export")["avoided_co2e_kg_milli"] == 0
    # Tonnes derive from milli-kg half-up: 500 milli-kg = 0.001 t.
    _status, report, _ = avoided(register, factor="500000")
    export = row(report, "SITE-01", "export")
    assert export["avoided_co2e_kg"] == "0.500"
    assert export["avoided_co2e_tonnes"] == "0.001"


def test_kind_total_rounds_once_not_from_rows(tmp_path: Path) -> None:
    sites: list[Site] = [
        ("SITE-01", "solar", "operating"),
        ("SITE-02", "solar", "operating"),
    ]
    meters: list[Meter] = [
        ("EXP-01", "SITE-01", "export", None, 1, "active"),
        ("EXP-02", "SITE-02", "export", None, 1, "active"),
    ]
    readings = [
        ("EXP-01", "2026-01-01T00:00:00Z", 0, "actual", False),
        ("EXP-01", "2026-02-01T00:00:00Z", 1, "actual", False),
        ("EXP-02", "2026-01-01T00:00:00Z", 0, "actual", False),
        ("EXP-02", "2026-02-01T00:00:00Z", 1, "actual", False),
    ]
    register = _register(tmp_path, sites, [], meters, readings)
    status, report, _ = avoided(register, factor="400", kind="export")
    assert status == 0
    # Each row: 1 Wh * 400 = 0.4 milli-kg, rounds to 0. The kind
    # total from 2 Wh is 0.8 milli-kg, rounds to 1 -- not 0 + 0.
    assert [r["avoided_co2e_kg_milli"] for r in report["rows"]] == [0, 0]
    assert kind_row(report, "export")["avoided_co2e_kg_milli"] == 1
    assert kind_row(report, "export")["avoided_co2e_kg"] == "0.001"
    assert [r["share_bp"] for r in report["rows"]] == [5000, 5000]


def test_certificate_boundary_exact_mwh(tmp_path: Path) -> None:
    register = _one_site(tmp_path, _both_clean(999, 1000))
    _status, report, _ = avoided(register)
    export = row(report, "SITE-01", "export")
    assert export["certificates"] == 0
    assert export["certificate_remainder_wh"] == 999_000
    generation = row(report, "SITE-01", "generation")
    assert generation["certificates"] == 1
    assert generation["certificate_remainder_wh"] == 0


def test_empty_fleet_is_clean_zero(tmp_path: Path) -> None:
    register = Shared(tmp_path / "empty.db")
    register.must("site", "list")  # forces schema creation
    status, report, _ = avoided(register)
    assert status == 0
    assert report["site_count"] == 0
    assert report["row_count"] == 0
    assert report["rows"] == []
    assert report["sites"] == []
    assert report["partial"] is False
    assert report["partial_sites"] == []
    for entry in report["kinds"]:
        assert entry["energy_wh"] == 0
        assert entry["partial"] is False
        assert entry["partial_sites"] == []


def test_matches_environment_avoided_at_same_factor(shared: Shared) -> None:
    # Deepening, not duplicating: at the stored factor's value the
    # caller-factor report agrees with environment avoided on the
    # same site/kind energy, avoided kg and certificates. The
    # environment window is half-open timestamps, so its --to is
    # Feb 2 to include the interval ending Feb 1 00:00 that the
    # inclusive January date window here already contains.
    shared.must(
        "environment",
        "factor-add",
        "EF-EG",
        "--region",
        "EG",
        "--kg-per-mwh",
        "450",
        "--valid-from",
        "2025-01-01",
    )
    status, payload, _ = shared(
        "environment",
        "avoided",
        "--site",
        "SITE-01",
        "--region",
        "EG",
        "--from",
        "2026-01-01T00:00:00Z",
        "--to",
        "2026-02-02T00:00:00Z",
    )
    assert status == 0
    env = payload["environment"]  # type: ignore[index]
    _status, report, _ = avoided(shared, site="SITE-01", kind="export")
    export = row(report, "SITE-01", "export")
    assert export["energy_wh"] == env["energy_wh"]
    assert export["avoided_co2e_kg"] == env["avoided_co2e_kg"]
    assert export["certificates"] == env["certificates"]
    assert export["certificate_remainder_wh"] == env["certificate_remainder_wh"]
    assert report["factor_basis"] == "caller_supplied"
    assert env["factor_code"] == "EF-EG"


# ---------------------------------------------------------------------------
# Generated registers
# ---------------------------------------------------------------------------


def _generated(
    seed: int,
) -> tuple[list[Site], list[tuple[str, str, str]], list[Meter], list[Reading]]:
    rng = random.Random(seed)
    sites: list[Site] = []
    assets: list[tuple[str, str, str]] = []
    meters: list[Meter] = []
    readings: list[Reading] = []
    site_kinds = ["hybrid", "solar", "wind", "storage", "solar"]
    for index in range(1, 6):
        site = f"SITE-{index:02d}"
        site_kind = site_kinds[index - 1]
        status = "planned" if index == 4 else "operating"
        sites.append((site, site_kind, status))
        asset = None
        if site_kind in ("hybrid", "solar"):
            asset = f"PV-{index:02d}"
            assets.append((asset, site, "solar_array"))
        elif site_kind == "wind":
            asset = f"WTG-{index:02d}"
            assets.append((asset, site, "wind_turbine"))
        kinds = ["export", "generation", "import"]
        if index == 1:
            kinds.remove("generation")  # guaranteed no_meter row
        if index == 4:
            kinds = []  # guaranteed unmetered site
        for kind in kinds:
            if kind == "generation" and asset is None:
                continue
            if kind == "import" and rng.random() < 0.4:
                continue
            code = f"{kind[:3].upper()}-{index:02d}"
            multiplier = rng.choice([1, 1, 2, 10]) if index != 2 else rng.choice([2, 10])
            meter_status = "retired" if (index == 5 and kind == "export") else "active"
            meters.append(
                (
                    code,
                    site,
                    kind,
                    asset if kind == "generation" else None,
                    multiplier,
                    meter_status,
                )
            )
            cumulative = rng.randrange(0, 500) * 1000
            moment = date(2025, 12, 20) + timedelta(days=rng.randrange(0, 10))
            for step in range(rng.randrange(3, 7)):
                quality = "estimated" if rng.random() < 0.15 else "actual"
                reset = step > 0 and rng.random() < 0.08
                if reset:
                    cumulative = rng.randrange(0, 50) * 1000
                elif step:
                    cumulative += rng.randrange(0, 600) * 1000
                readings.append(
                    (
                        code,
                        f"{moment.isoformat()}T00:00:00Z",
                        cumulative,
                        quality,
                        reset,
                    )
                )
                moment += timedelta(days=rng.randrange(4, 18))
    # Guarantee one estimated and one reset interval in every seed,
    # whatever the dice did, keeping cumulative order CLI-valid.
    gen = [i for i, r in enumerate(readings) if r[0].startswith("GEN")]
    first = readings[gen[1]]
    readings[gen[1]] = (first[0], first[1], first[2], "estimated", first[4])
    last = readings[gen[-1]]
    if not last[4]:
        readings[gen[-1]] = (last[0], last[1], 10_000, last[3], True)
    return sites, assets, meters, readings


GENERATED_SEEDS = (7, 19, 42, 101)


@pytest.fixture(scope="module", params=GENERATED_SEEDS)
def generated(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[tuple[Shared, tuple]]:  # type: ignore[type-arg]
    data = _generated(request.param)
    register = Shared(tmp_path_factory.mktemp(f"avoided-{request.param}") / "fleet.db")
    _build(register, *data)
    yield register, data


def test_generated_covers_dimensions() -> None:
    for seed in GENERATED_SEEDS:
        sites, _assets, meters, readings = _generated(seed)
        assert len(sites) == 5
        assert any(m[4] > 1 for m in meters), seed
        assert any(m[5] == "retired" for m in meters), seed
        assert any(r[3] == "estimated" for r in readings), seed
        assert any(r[4] for r in readings), seed
        assert not any(m[1] == "SITE-01" and m[2] == "generation" for m in meters), seed
        assert not any(m[1] == "SITE-04" for m in meters), seed
        assert {s[1] for s in sites} == {"hybrid", "solar", "wind", "storage"}


def test_generated_full_payload_sweep(generated: tuple[Shared, tuple]) -> None:  # type: ignore[type-arg]
    register, (sites, _assets, meters, readings) = generated
    cases = [
        dict(from_on="2026-01-01", to_on="2026-01-31", factor="450", site=None, kind=None),
        dict(from_on="2025-12-01", to_on="2026-03-31", factor="0", site=None, kind="export"),
        dict(from_on="2026-01-10", to_on="2026-02-10", factor="123.456", site="SITE-02", kind=None),
        dict(
            from_on="2026-02-01", to_on="2026-02-28", factor="999.999", site=None, kind="generation"
        ),
        dict(from_on="2025-06-01", to_on="2025-06-30", factor="450", site=None, kind=None),
        dict(from_on="2026-01-01", to_on="2026-12-31", factor="0.001", site="SITE-04", kind=None),
        dict(from_on="2026-01-01", to_on="2026-01-31", factor="450", site="SITE-05", kind="export"),
    ]
    for case in cases:
        status, report, _ = avoided(
            register,
            case["from_on"],
            case["to_on"],  # type: ignore[arg-type]
            factor=case["factor"],  # type: ignore[arg-type]
            site=case["site"],
            kind=case["kind"],  # type: ignore[arg-type]
        )
        expected = oracle(
            sites,
            meters,
            readings,
            from_on=case["from_on"],
            to_on=case["to_on"],  # type: ignore[arg-type]
            factor=case["factor"],  # type: ignore[arg-type]
            site_code=case["site"],  # type: ignore[arg-type]
            kind=case["kind"] or "both",  # type: ignore[arg-type]
        )
        assert report == expected, case
        assert status == (1 if expected["partial"] else 0), case


def test_generated_invariants(generated: tuple[Shared, tuple]) -> None:  # type: ignore[type-arg]
    register, _data = generated
    _status, report, _ = avoided(register, "2025-12-01", "2026-03-31", factor="321.5")
    assert report["row_count"] == report["site_count"] * 2
    assert report["partial"] == any(r["partial"] for r in report["rows"])
    assert report["partial_rows"] == sum(1 for r in report["rows"] if r["partial"])
    assert report["partial_sites"] == sorted({r["site"] for r in report["rows"] if r["partial"]})
    for entry in report["kinds"]:
        own = [r for r in report["rows"] if r["kind"] == entry["kind"]]
        assert entry["energy_wh"] == sum(r["energy_wh"] for r in own)
        assert entry["interval_count"] == sum(r["interval_count"] for r in own)
        assert entry["certificates_by_site"] == sum(r["certificates"] for r in own)
        assert entry["certificates"] >= entry["certificates_by_site"]
        assert entry["partial"] == any(r["partial"] for r in own)
        if entry["energy_wh"]:
            shares = [r["share_bp"] for r in own]
            assert all(share is not None for share in shares)
            # Half-up shares land within a bp or two of 10000 total.
            assert abs(sum(shares) - 10_000) <= len(own)  # type: ignore[arg-type]
    for entry in report["rows"]:
        assert entry["partial"] == bool(entry["partial_reasons"])
        assert entry["metered"] == (entry["meter_count"] > 0)
        assert (
            entry["certificates"] * 1_000_000 + entry["certificate_remainder_wh"]
            == entry["energy_wh"]
        )
        assert 0 <= entry["certificate_remainder_wh"] < 1_000_000
        if entry["partial_reasons"] == ["no_meter"]:
            assert entry["energy_wh"] == 0
            assert entry["interval_count"] == 0
    for entry in report["sites"]:
        own = [r for r in report["rows"] if r["site"] == entry["site"]]
        assert entry["partial"] == any(r["partial"] for r in own)
        assert entry["export_wh"] == row(report, entry["site"], "export")["energy_wh"]
        assert entry["generation_wh"] == row(report, entry["site"], "generation")["energy_wh"]


def test_generated_factor_monotonicity(generated: tuple[Shared, tuple]) -> None:  # type: ignore[type-arg]
    register, _data = generated
    reports = [avoided(register, factor=factor)[1] for factor in ("0", "100", "450", "900")]
    for low, high in pairwise(reports):
        for low_row, high_row in zip(low["rows"], high["rows"], strict=True):
            assert low_row["energy_wh"] == high_row["energy_wh"]
            assert low_row["partial"] == high_row["partial"]
            assert low_row["avoided_co2e_kg_milli"] <= high_row["avoided_co2e_kg_milli"]
    # Doubling the factor doubles milli-kg within one rounding unit.
    base = reports[2]["kinds"][0]["avoided_co2e_kg_milli"]
    doubled = reports[3]["kinds"][0]["avoided_co2e_kg_milli"]
    assert abs(doubled - 2 * base) <= 1


def test_generated_text_rendering(generated: tuple[Shared, tuple]) -> None:  # type: ignore[type-arg]
    register, _data = generated
    status, report, _ = avoided(register)
    text_status, _payload, text = avoided(register, as_json=False)
    assert text_status == status
    assert f"{report['site_count']} sites" in text
    assert f"{report['partial_rows']} partial rows" in text
    assert "caller-supplied" in text
    for entry in report["kinds"]:
        assert entry["avoided_co2e_kg"] in text


# ---------------------------------------------------------------------------
# Boundaries and miscellany
# ---------------------------------------------------------------------------


def test_interval_ending_on_from_bound_excluded(tmp_path: Path) -> None:
    readings = [
        _r("EXP-01", "2025-12-01T00:00:00Z", 0),
        _r("EXP-01", "2026-01-01T00:00:00Z", 1000),
        _r("EXP-01", "2026-01-02T00:00:00Z", 1100),
        _r("GEN-01", "2026-01-01T00:00:00Z", 0),
        _r("GEN-01", "2026-01-02T00:00:00Z", 100),
    ]
    register = _one_site(tmp_path, readings)
    status, report, _ = avoided(register, "2026-01-01", "2026-01-01")
    assert status == 0
    export = row(report, "SITE-01", "export")
    # Only the Jan 1->2 interval: the December energy ending exactly
    # on the from bound belongs to December, and does not span.
    assert export["energy_wh"] == 100_000
    assert export["interval_count"] == 1
    assert export["spanning_intervals"] == 0
    assert export["partial"] is False


def test_interval_ending_after_to_bound_excluded(tmp_path: Path) -> None:
    readings = [
        _r("EXP-01", "2026-01-01T00:00:00Z", 0),
        _r("EXP-01", "2026-02-01T00:00:01Z", 1000),
        _r("GEN-01", "2026-01-01T00:00:00Z", 0),
        _r("GEN-01", "2026-02-01T00:00:00Z", 1000),
    ]
    register = _one_site(tmp_path, readings)
    status, report, _ = avoided(register)
    assert status == 1
    export = row(report, "SITE-01", "export")
    # One second past the inclusive end: outside, meter silent here.
    assert export["energy_wh"] == 0
    assert export["partial_reasons"] == ["silent_active_meter"]
    generation = row(report, "SITE-01", "generation")
    # Exactly at to+1day 00:00: inside, measuring January exactly.
    assert generation["energy_wh"] == 1_000_000
    assert generation["partial"] is False


def test_charge_discharge_import_never_counted(tmp_path: Path) -> None:
    meters: list[Meter] = [
        ("EXP-01", "SITE-01", "export", None, 1, "active"),
        ("GEN-01", "SITE-01", "generation", "PV-01", 1, "active"),
        ("IMP-01", "SITE-01", "import", None, 1, "active"),
        ("CHG-01", "SITE-01", "charge", "BAT-01", 1, "active"),
        ("DIS-01", "SITE-01", "discharge", "BAT-01", 1, "active"),
    ]
    assets = [
        ("PV-01", "SITE-01", "solar_array"),
        ("BAT-01", "SITE-01", "battery"),
    ]
    readings = [
        *_both_clean(),
        _r("IMP-01", "2026-01-01T00:00:00Z", 0),
        _r("IMP-01", "2026-02-01T00:00:00Z", 9000),
        _r("CHG-01", "2026-01-01T00:00:00Z", 0),
        _r("CHG-01", "2026-02-01T00:00:00Z", 8000),
        _r("DIS-01", "2026-01-01T00:00:00Z", 0),
        _r("DIS-01", "2026-02-01T00:00:00Z", 7000),
    ]
    register = _one_site(tmp_path, readings, meters=meters, assets=assets)
    status, report, _ = avoided(register)
    assert status == 0
    assert report["row_count"] == 2
    assert kind_row(report, "export")["energy_wh"] == 1_000_000
    assert kind_row(report, "generation")["energy_wh"] == 1_000_000


def test_large_energy_and_factor_exact(tmp_path: Path) -> None:
    register = _one_site(tmp_path, _both_clean(1_000_000, 2_000_000))
    status, report, _ = avoided(register, factor="1234.567")
    assert status == 0
    export = row(report, "SITE-01", "export")
    # 1000 MWh at 1234.567 kg/MWh, exact to the milli-kg.
    assert export["energy_wh"] == 1_000_000_000
    assert export["avoided_co2e_kg"] == "1234567.000"
    assert export["avoided_co2e_tonnes"] == "1234.567"
    assert export["certificates"] == 1000
    generation = row(report, "SITE-01", "generation")
    assert generation["avoided_co2e_kg"] == "2469134.000"
    assert generation["certificates"] == 2000


def test_blank_factor_refused(shared: Shared) -> None:
    status, error = _error(
        shared,
        "carbon",
        "avoided",
        "--from",
        FROM,
        "--to",
        TO,
        "--factor-kg-per-mwh",
        "",
    )
    assert status == 2
    assert error == "blank_value"
    status, error = _error(
        shared,
        "carbon",
        "avoided",
        "--from",
        FROM,
        "--to",
        TO,
        "--factor-kg-per-mwh",
        "   ",
    )
    assert status == 2
    assert error == "blank_value"


def test_help_names_factor_and_partial_exit(shared: Shared) -> None:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), pytest.raises(SystemExit) as excinfo:
        main(["--db", str(shared.db_path), "carbon", "avoided", "--help"])
    assert excinfo.value.code == 0
    assert "--factor-kg-per-mwh" in out.getvalue()
    assert "--factor-source" in out.getvalue()


def test_carbon_group_help_lists_avoided(shared: Shared) -> None:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), pytest.raises(SystemExit) as excinfo:
        main(["--db", str(shared.db_path), "carbon", "--help"])
    assert excinfo.value.code == 0
    assert "avoided" in out.getvalue()
    assert "partial metering" in out.getvalue()


@pytest.mark.parametrize(
    ("from_on", "to_on"),
    [
        ("2026-01-31", "2026-01-31"),
        ("2026-12-31", "2027-01-01"),
        ("2024-02-28", "2024-03-01"),
        ("2026-02-28", "2026-03-01"),
    ],
)
def test_calendar_edges_match_oracle(shared: Shared, from_on: str, to_on: str) -> None:
    status, report, _ = avoided(shared, from_on, to_on)
    expected = oracle(SITES, METERS, READINGS, from_on=from_on, to_on=to_on)
    assert report == expected
    assert status == (1 if expected["partial"] else 0)


def test_partial_only_exit_code_contract(tmp_path: Path) -> None:
    # Every non-partial oddity at once -- zero factor, zero energy,
    # single day, source note -- still exits 0.
    register = _one_site(tmp_path, _both_clean(0, 0))
    status, report, _ = avoided(
        register,
        "2026-01-01",
        "2026-01-31",
        factor="0",
        source="ZeroPolicy",
    )
    assert status == 0
    assert report["partial"] is False
    # And partial metering exits 1 even with a zero factor.
    status, report, _ = avoided(register, "2026-02-01", "2026-02-28", factor="0")
    assert status == 1
    assert report["partial"] is True
    for entry in report["rows"]:
        assert entry["avoided_co2e_kg"] == "0.000"
        assert entry["partial_reasons"] == ["silent_active_meter"]


# ---------------------------------------------------------------------------
# Literal tables and reason combinations
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("factor", "export_kg", "generation_kg", "export_tonnes"),
    [
        ("0", "0.000", "0.000", "0.000"),
        ("0.001", "0.002", "0.003", "0.000"),
        ("0.01", "0.024", "0.030", "0.000"),
        ("0.1", "0.240", "0.300", "0.000"),
        ("1", "2.400", "3.000", "0.002"),
        ("10", "24.000", "30.000", "0.024"),
        ("100", "240.000", "300.000", "0.240"),
        ("250.25", "600.600", "750.750", "0.601"),
        ("450", "1080.000", "1350.000", "1.080"),
        ("450.5", "1081.200", "1351.500", "1.081"),
        ("700", "1680.000", "2100.000", "1.680"),
        ("999.999", "2399.998", "2999.997", "2.400"),
        ("1000", "2400.000", "3000.000", "2.400"),
        ("2000", "4800.000", "6000.000", "4.800"),
    ],
)
def test_site01_factor_literal_table(
    shared: Shared,
    factor: str,
    export_kg: str,
    generation_kg: str,
    export_tonnes: str,
) -> None:
    status, report, _ = avoided(shared, site="SITE-01", factor=factor)
    assert status == 0
    export = row(report, "SITE-01", "export")
    generation = row(report, "SITE-01", "generation")
    assert export["avoided_co2e_kg"] == export_kg
    assert export["avoided_co2e_tonnes"] == export_tonnes
    assert generation["avoided_co2e_kg"] == generation_kg
    # Energy and certificates never move with the factor.
    assert export["energy_wh"] == 2_400_000
    assert generation["energy_wh"] == 3_000_000
    assert export["certificates"] == 2
    assert generation["certificates"] == 3


@pytest.mark.parametrize(
    ("from_on", "to_on", "export_wh", "generation_wh"),
    [
        ("2026-01-01", "2026-01-31", 2_400_000, 3_000_000),
        ("2026-01-01", "2026-01-14", 0, 1_500_000),
        ("2026-01-01", "2026-01-15", 0, 1_500_000),
        ("2026-01-15", "2026-01-31", 2_400_000, 1_500_000),
        ("2026-01-16", "2026-01-31", 2_400_000, 1_500_000),
        ("2025-12-01", "2025-12-31", 0, 100_000),
        ("2025-12-15", "2026-01-14", 0, 1_600_000),
        ("2026-02-01", "2026-02-28", 0, 600_000),
        ("2026-01-01", "2026-02-28", 2_400_000, 3_600_000),
        ("2025-01-01", "2026-12-31", 2_400_000, 3_700_000),
    ],
)
def test_site01_window_energy_table(
    shared: Shared,
    from_on: str,
    to_on: str,
    export_wh: int,
    generation_wh: int,
) -> None:
    _status, report, _ = avoided(shared, from_on, to_on, site="SITE-01")
    assert row(report, "SITE-01", "export")["energy_wh"] == export_wh
    assert row(report, "SITE-01", "generation")["energy_wh"] == generation_wh


def test_combined_partial_reasons_ordered(tmp_path: Path) -> None:
    readings = [
        _r("EXP-01", "2025-12-20T00:00:00Z", 5000, "estimated"),
        ("EXP-01", "2026-01-10T00:00:00Z", 200_000, "estimated", True),
        _r("EXP-01", "2026-02-01T00:00:00Z", 500),
        _r("GEN-01", "2026-01-01T00:00:00Z", 0),
        _r("GEN-01", "2026-02-01T00:00:00Z", 1000),
    ]
    register = _one_site(tmp_path, readings)
    status, report, _ = avoided(register)
    assert status == 1
    export = row(report, "SITE-01", "export")
    # Reset interval spans the window start and is estimated at
    # both ends; the following interval is estimated at its start.
    assert export["energy_wh"] == 500_000
    assert export["estimated_intervals"] == 2
    assert export["reset_intervals"] == 1
    assert export["spanning_intervals"] == 1
    assert export["partial_reasons"] == ["estimated", "reset", "spanning"]
    assert report["partial_rows"] == 1
    assert report["partial_sites"] == ["SITE-01"]


def test_silent_plus_reporting_meter_reasons(tmp_path: Path) -> None:
    meters: list[Meter] = [
        ("EXP-01", "SITE-01", "export", None, 1, "active"),
        ("EXP-02", "SITE-01", "export", None, 1, "active"),
        ("GEN-01", "SITE-01", "generation", "PV-01", 1, "active"),
    ]
    readings = [
        _r("EXP-01", "2025-12-20T00:00:00Z", 0),
        _r("EXP-01", "2026-01-20T00:00:00Z", 100, "estimated"),
        _r("EXP-02", "2026-01-01T00:00:00Z", 0),
        _r("GEN-01", "2026-01-01T00:00:00Z", 0),
        _r("GEN-01", "2026-02-01T00:00:00Z", 100),
    ]
    register = _one_site(tmp_path, readings, meters=meters)
    status, report, _ = avoided(register)
    assert status == 1
    export = row(report, "SITE-01", "export")
    assert export["silent_active_meters"] == ["EXP-02"]
    assert export["partial_reasons"] == [
        "silent_active_meter",
        "estimated",
        "spanning",
    ]


def test_sites_sorted_regardless_of_insert_order(tmp_path: Path) -> None:
    sites: list[Site] = [
        ("SITE-Z", "solar", "operating"),
        ("SITE-A", "solar", "operating"),
        ("SITE-M", "wind", "planned"),
    ]
    meters: list[Meter] = [
        ("EXP-Z", "SITE-Z", "export", None, 1, "active"),
        ("EXP-A", "SITE-A", "export", None, 1, "active"),
    ]
    readings = [
        _r("EXP-Z", "2026-01-01T00:00:00Z", 0),
        _r("EXP-Z", "2026-02-01T00:00:00Z", 100),
        _r("EXP-A", "2026-01-01T00:00:00Z", 0),
        _r("EXP-A", "2026-02-01T00:00:00Z", 300),
    ]
    register = _register(tmp_path, sites, [], meters, readings)
    status, report, _ = avoided(register, kind="export")
    assert status == 1  # SITE-M has no export meter
    assert [s["site"] for s in report["sites"]] == ["SITE-A", "SITE-M", "SITE-Z"]
    assert [r["site"] for r in report["rows"]] == ["SITE-A", "SITE-M", "SITE-Z"]
    assert row(report, "SITE-A", "export")["share_bp"] == 7500
    assert row(report, "SITE-Z", "export")["share_bp"] == 2500
    assert report["partial_sites"] == ["SITE-M"]


def test_planned_site_with_meters_still_reported(tmp_path: Path) -> None:
    sites: list[Site] = [("SITE-01", "solar", "planned")]
    meters: list[Meter] = [("EXP-01", "SITE-01", "export", None, 1, "active")]
    readings = [
        _r("EXP-01", "2026-01-01T00:00:00Z", 0),
        _r("EXP-01", "2026-02-01T00:00:00Z", 1000),
    ]
    register = _register(tmp_path, sites, [], meters, readings)
    status, report, _ = avoided(register, kind="export")
    # Site status is reported, never a filter or a partial reason.
    assert status == 0
    export = row(report, "SITE-01", "export")
    assert export["site_status"] == "planned"
    assert export["partial"] is False
    assert export["avoided_co2e_kg"] == "450.000"


@pytest.mark.parametrize(
    ("export_kwh", "certificates", "remainder_wh"),
    [
        (0, 0, 0),
        (1, 0, 1000),
        (999, 0, 999_000),
        (1000, 1, 0),
        (1001, 1, 1000),
        (1999, 1, 999_000),
        (2000, 2, 0),
        (2500, 2, 500_000),
        (10000, 10, 0),
    ],
)
def test_certificate_table(
    tmp_path: Path, export_kwh: int, certificates: int, remainder_wh: int
) -> None:
    register = _one_site(tmp_path, _both_clean(export_kwh, 1000))
    status, report, _ = avoided(register)
    assert status == 0
    export = row(report, "SITE-01", "export")
    assert export["certificates"] == certificates
    assert export["certificate_remainder_wh"] == remainder_wh
    assert kind_row(report, "export")["certificates"] == certificates


def test_share_bp_thirds_rounding(tmp_path: Path) -> None:
    sites: list[Site] = [(f"SITE-0{index}", "solar", "operating") for index in (1, 2, 3)]
    meters: list[Meter] = [
        (f"EXP-0{index}", f"SITE-0{index}", "export", None, 1, "active") for index in (1, 2, 3)
    ]
    readings: list[Reading] = []
    for index in (1, 2, 3):
        readings += [
            _r(f"EXP-0{index}", "2026-01-01T00:00:00Z", 0),
            _r(f"EXP-0{index}", "2026-02-01T00:00:00Z", 100),
        ]
    register = _register(tmp_path, sites, [], meters, readings)
    status, report, _ = avoided(register, kind="export")
    assert status == 0
    # A third each: 3333 bp apiece, stated as rounded, not fudged.
    assert [r["share_bp"] for r in report["rows"]] == [3333, 3333, 3333]
    assert kind_row(report, "export")["energy_wh"] == 300_000
    assert kind_row(report, "export")["avoided_co2e_kg"] == "135.000"


@pytest.mark.parametrize(
    ("kind", "expected_kinds", "expected_rows"),
    [
        ("export", ["export"], 5),
        ("generation", ["generation"], 5),
        ("both", ["export", "generation"], 10),
        (None, ["export", "generation"], 10),
    ],
)
def test_kind_selection_shapes(
    shared: Shared,
    kind: str | None,
    expected_kinds: list[str],
    expected_rows: int,
) -> None:
    _status, report, _ = avoided(shared, kind=kind)
    assert [entry["kind"] for entry in report["kinds"]] == expected_kinds
    assert report["row_count"] == expected_rows
    assert report["kind"] == (kind or "both")
    for entry in report["sites"]:
        for energy_kind in KINDS:
            if energy_kind in expected_kinds:
                assert entry[f"{energy_kind}_wh"] is not None
            else:
                assert entry[f"{energy_kind}_wh"] is None
                assert entry[f"{energy_kind}_avoided_co2e_kg"] is None


def test_every_row_field_present(shared: Shared) -> None:
    _status, report, _ = avoided(shared)
    expected = {
        "site",
        "site_kind",
        "site_status",
        "kind",
        "meter_count",
        "active_meter_count",
        "meters_reporting",
        "silent_active_meters",
        "interval_count",
        "estimated_intervals",
        "reset_intervals",
        "spanning_intervals",
        "negative_intervals",
        "energy_wh",
        "energy_kwh",
        "avoided_co2e_kg_milli",
        "avoided_co2e_kg",
        "avoided_co2e_tonnes",
        "certificates",
        "certificate_remainder_wh",
        "metered",
        "partial",
        "partial_reasons",
        "share_bp",
    }
    for entry in report["rows"]:
        assert set(entry) == expected
    kind_expected = {
        "kind",
        "site_count",
        "metered_sites",
        "partial_sites",
        "interval_count",
        "energy_wh",
        "energy_kwh",
        "avoided_co2e_kg_milli",
        "avoided_co2e_kg",
        "avoided_co2e_tonnes",
        "certificates",
        "certificate_remainder_wh",
        "certificates_by_site",
        "partial",
    }
    for entry in report["kinds"]:
        assert set(entry) == kind_expected
    assert set(report) == {
        "from",
        "to",
        "days",
        "site",
        "kind",
        "factor_kg_co2e_per_mwh",
        "factor_kg_co2e_per_mwh_milli",
        "factor_basis",
        "factor_source",
        "site_count",
        "row_count",
        "partial",
        "partial_rows",
        "partial_sites",
        "rows",
        "kinds",
        "sites",
    }


def test_json_payload_key_and_types(shared: Shared) -> None:
    status, payload, _text = shared(
        "carbon",
        "avoided",
        "--from",
        FROM,
        "--to",
        TO,
        "--factor-kg-per-mwh",
        FACTOR,
        "--site",
        "SITE-01",
    )
    assert status == 0
    assert isinstance(payload, dict)
    assert set(payload) == {"carbon_avoided"}
    report = payload["carbon_avoided"]
    assert isinstance(report["days"], int)
    assert isinstance(report["partial"], bool)
    assert isinstance(report["rows"], list)
    assert isinstance(report["rows"][0]["energy_wh"], int)
    assert isinstance(report["rows"][0]["energy_kwh"], str)
    assert isinstance(report["rows"][0]["partial_reasons"], list)


def test_repeated_calls_with_different_actors_agree(shared: Shared) -> None:
    results = [avoided(shared, actor=actor) for actor in ("ops.lead", "finance.lead", "reader.one")]
    assert results[0] == results[1] == results[2]


def test_window_before_meter_install_silent_not_no_meter(
    tmp_path: Path,
) -> None:
    register = _one_site(tmp_path, _both_clean())
    status, report, _ = avoided(register, "2025-01-01", "2025-01-31")
    assert status == 1
    for entry in report["rows"]:
        # Meters exist; they simply reported nothing in the window.
        assert entry["metered"] is True
        assert entry["partial_reasons"] == ["silent_active_meter"]
        assert entry["silent_active_meters"] == [
            "EXP-01" if entry["kind"] == "export" else "GEN-01"
        ]
