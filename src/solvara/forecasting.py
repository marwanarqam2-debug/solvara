"""Generation forecasts: inputs, revisions, and accuracy against metering.

A forecast is an operator- or model-supplied expectation of generation
energy for one site over a future window, with the inputs that produced
it recorded alongside: source, issue time, confidence, assumed
availability, and expected peak power. The tool does not invent a
weather model; it validates the forecast against installed capacity,
keeps revisions honest (a re-issued forecast for the same site, source
and window supersedes the previous one instead of overwriting it), and
scores forecasts against metered generation with partial metering
reported as partial.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from solvara import metering
from solvara.entity import Spec, present, present_all, require_row, require_unique_code
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row, site_capacity
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_instant, period_seconds, require_period
from solvara.units import (
    format_bp,
    format_kw,
    format_kwh,
    half_up_div,
    ratio_bp,
    require_non_negative,
)
from solvara.validate import optional_text, require_choice, require_code, require_name

FORECAST_STATUSES = ("active", "superseded")

_SPEC: Spec = (
    ("code", "code"),
    ("site", "site_code"),
    ("source", "source"),
    ("status", "status"),
    ("revision", "revision"),
    ("issued_at", "issued_at"),
    ("valid_from", "valid_from"),
    ("valid_to", "valid_to"),
    ("expected_wh", "expected_wh"),
    ("expected_kwh", lambda r: format_kwh(int(r["expected_wh"]))),
    ("expected_peak_w", "expected_peak_w"),
    ("expected_peak_kw", lambda r: format_kw(int(r["expected_peak_w"]))),
    ("confidence_bp", "confidence_bp"),
    ("confidence", lambda r: format_bp(int(r["confidence_bp"]))),
    ("availability_bp", "availability_bp"),
    ("availability", lambda r: format_bp(int(r["availability_bp"]))),
    ("note", "note"),
)

_SELECT = (
    "SELECT forecasts.*, sites.code AS site_code FROM forecasts"
    " JOIN sites ON sites.id = forecasts.site_id"
)


def _forecast_row(store: Store, code: str) -> Row:
    row = store.fetch_one(f"{_SELECT} WHERE forecasts.code = ?", (require_code(code),))
    return require_row(row, "forecast", code)


def _require_bp(value: int, field: str) -> None:
    if not 0 <= value <= 10_000:
        raise ValidationError(f"{field} must be between 0% and 100%", code="percent_out_of_range")


def add_forecast(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    source: str,
    issued_at: str,
    valid_from: str,
    valid_to: str,
    expected_wh: int,
    expected_peak_w: int = 0,
    confidence_bp: int = 5000,
    availability_bp: int = 10_000,
    note: str = "",
) -> Payload:
    code = require_code(code)
    source = require_name(source, "source", max_len=80)
    issued = parse_instant(issued_at, "issued_at")
    start = parse_instant(valid_from, "valid_from")
    end = parse_instant(valid_to, "valid_to")
    require_period(start, end, "forecast window")
    if issued > start:
        raise ValidationError(
            "a forecast must be issued no later than its window starts;"
            " later values are hindcasts, not forecasts",
            code="forecast_issued_late",
        )
    require_non_negative(expected_wh, "expected_energy")
    require_non_negative(expected_peak_w, "expected_peak")
    _require_bp(confidence_bp, "confidence")
    _require_bp(availability_bp, "availability")
    note = optional_text(note, "note")
    start_stamp, end_stamp = format_instant(start), format_instant(end)
    seconds = period_seconds(start, end)
    with store.transaction():
        site = get_site_row(store, site_code)
        if site["status"] == "decommissioned":
            raise ConflictError(f"site {site_code} is decommissioned", code="site_closed")
        require_unique_code(store, "forecasts", code, "forecast")
        capacity = site_capacity(store, site_code)
        installed_w = int(capacity["installed_rated_w"])
        # Nameplate energy over the window is the physical ceiling;
        # availability assumptions only lower what is credible.
        ceiling_wh = half_up_div(installed_w * availability_bp * seconds, 10_000 * 3600)
        if expected_wh > ceiling_wh:
            raise ConflictError(
                f"expected energy {expected_wh}Wh exceeds the {ceiling_wh}Wh ceiling"
                f" from {installed_w}W installed at {format_bp(availability_bp)}"
                " assumed availability",
                code="forecast_above_capacity",
            )
        if expected_peak_w > installed_w:
            raise ConflictError(
                f"expected peak {expected_peak_w}W exceeds installed {installed_w}W",
                code="forecast_above_capacity",
            )
        if expected_peak_w and expected_wh * 3600 > expected_peak_w * seconds:
            raise ConflictError(
                "expected energy implies average power above the expected peak",
                code="forecast_inconsistent",
            )
        overlapping = store.fetch_all(
            "SELECT code, valid_from, valid_to FROM forecasts"
            " WHERE site_id = ? AND source = ? AND status = 'active'"
            " AND valid_from < ? AND ? < valid_to",
            (site["id"], source, end_stamp, start_stamp),
        )
        superseded: list[str] = []
        for row in overlapping:
            if row["valid_from"] == start_stamp and row["valid_to"] == end_stamp:
                superseded.append(str(row["code"]))
            else:
                raise ConflictError(
                    f"forecast window overlaps active forecast {row['code']}"
                    f" from source {source}; identical windows supersede,"
                    " partial overlaps are ambiguous",
                    code="forecast_overlap",
                )
        revision_row = store.fetch_one(
            "SELECT COUNT(*) AS n FROM forecasts WHERE site_id = ? AND source = ?"
            " AND valid_from = ? AND valid_to = ?",
            (site["id"], source, start_stamp, end_stamp),
        )
        revision = int(revision_row["n"]) + 1 if revision_row else 1
        for old_code in superseded:
            store.execute("UPDATE forecasts SET status = 'superseded' WHERE code = ?", (old_code,))
            store.audit(actor, "forecast.supersede", "forecast", old_code, f"by {code}")
        store.execute(
            "INSERT INTO forecasts(code, site_id, source, status, revision, issued_at,"
            " valid_from, valid_to, expected_wh, expected_peak_w, confidence_bp,"
            " availability_bp, note, created_at)"
            " VALUES (?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                site["id"],
                source,
                revision,
                format_instant(issued),
                start_stamp,
                end_stamp,
                expected_wh,
                expected_peak_w,
                confidence_bp,
                availability_bp,
                note,
                format_instant(now_utc()),
            ),
        )
        store.audit(
            actor,
            "forecast.add",
            "forecast",
            code,
            f"{source} {site_code} {start_stamp}..{end_stamp} revision {revision}",
        )
        return present(_forecast_row(store, code), _SPEC)


def get_forecast(store: Store, code: str) -> Payload:
    return present(_forecast_row(store, code), _SPEC)


def list_forecasts(
    store: Store,
    *,
    site_code: str | None = None,
    source: str | None = None,
    status: str | None = None,
) -> list[Payload]:
    site_code = require_code(site_code) if site_code is not None else None
    source = require_name(source, "source", max_len=80) if source is not None else None
    status = require_choice(status, FORECAST_STATUSES, "status") if status is not None else None
    rows = store.fetch_all(
        _SELECT + " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR forecasts.source = ?)"
        " AND (? IS NULL OR forecasts.status = ?)"
        " ORDER BY forecasts.valid_from, forecasts.source, forecasts.revision",
        (site_code, site_code, source, source, status, status),
    )
    return present_all(rows, _SPEC)


def _score(store: Store, row: Row) -> Payload:
    start = parse_instant(str(row["valid_from"]))
    end = parse_instant(str(row["valid_to"]))
    # A forecast window's energy includes the interval ending exactly at
    # valid_to, while metering windows attribute intervals to the
    # half-open period containing their end reading. Widen by a second
    # and drop any interval ending at valid_from, which belongs to the
    # previous window.
    intervals = [
        interval
        for interval in metering.intervals_between(
            store,
            site_code=str(row["site_code"]),
            kind="generation",
            start=start,
            end=end + timedelta(seconds=1),
        )
        if str(interval["ends_at"]) != str(row["valid_from"])
    ]
    expected_wh = int(row["expected_wh"])
    actual_wh = sum(int(interval["energy_wh"]) for interval in intervals)
    error_wh = actual_wh - expected_wh
    return {
        "code": row["code"],
        "source": row["source"],
        "revision": row["revision"],
        "status": row["status"],
        "valid_from": row["valid_from"],
        "valid_to": row["valid_to"],
        "expected_wh": expected_wh,
        "actual_wh": actual_wh,
        "error_wh": error_wh,
        "abs_error_wh": abs(error_wh),
        "error_bp": ratio_bp(error_wh, expected_wh) if expected_wh else None,
        "partial": not intervals or any(bool(i["partial"]) for i in intervals),
        "intervals": len(intervals),
    }


def forecast_accuracy(
    store: Store,
    *,
    site_code: str,
    start: datetime,
    end: datetime,
    source: str | None = None,
    include_superseded: bool = False,
) -> Payload:
    """Score forecasts whose windows fall inside [start, end).

    Mean absolute error and bias are in watt-hours; mean absolute
    percentage error is in basis points over forecasts with a non-zero
    expectation. ``partial`` is true when any scored window's metering
    is partial or no forecast matched at all.
    """
    require_period(start, end, "accuracy period")
    site = get_site_row(store, site_code)
    source = require_name(source, "source", max_len=80) if source is not None else None
    rows = store.fetch_all(
        _SELECT + " WHERE forecasts.site_id = ?"
        " AND forecasts.valid_from >= ? AND forecasts.valid_to <= ?"
        " AND (? IS NULL OR forecasts.source = ?)"
        " AND (? = 1 OR forecasts.status = 'active')"
        " ORDER BY forecasts.valid_from, forecasts.source, forecasts.revision",
        (
            site["id"],
            format_instant(start),
            format_instant(end),
            source,
            source,
            1 if include_superseded else 0,
        ),
    )
    scores = [_score(store, row) for row in rows]
    count = len(scores)
    mape_values = [abs(int(s["error_bp"])) for s in scores if s["error_bp"] is not None]
    return {
        "site": site["code"],
        "from": format_instant(start),
        "to": format_instant(end),
        "source": source,
        "forecasts": count,
        "partial": count == 0 or any(bool(s["partial"]) for s in scores),
        "mean_abs_error_wh": (
            half_up_div(sum(int(s["abs_error_wh"]) for s in scores), count) if count else None
        ),
        "bias_wh": (half_up_div(sum(int(s["error_wh"]) for s in scores), count) if count else None),
        "mean_abs_error_bp": (
            half_up_div(sum(mape_values), len(mape_values)) if mape_values else None
        ),
        "scores": scores,
    }
