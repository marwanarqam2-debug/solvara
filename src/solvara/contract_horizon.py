"""Read-only contract expiry horizon report.

``contract list`` shows the register row by row and ``billing aging`` ages invoiced money;
neither says which live contracts run out when, what fixed-fee value sits behind each expiry
band, or whether a successor is already on the books. This snapshots every contract in scope in
its *current* status as of a day (history is not reconstructed; no transition log exists).
Windows are half-open ``[starts_on, ends_on)``: ending on ``as_of`` has lapsed, ending the next
day has one day to run. Live is ``active``/``suspended``, banded expired / 1-30 / 31-90 /
91-180 / 181-365 / over 365 days to expiry, with cumulative 30/90/180/365 totals. Live but not
yet started is pipeline, outside the bands; drafts past their end flag ``stale_draft``. Value
is exact cents on the only money the row carries, the base fixed fee per billing period:
annualised (monthly x12, quarterly x4, annual x1) and totalled over billing windows still to
run (the current partial window whole). Escalation, settlements and tariff revenue are excluded
-- no total-value column exists, and invoiced receivables belong to ``billing aging``. Zero fee
is ``unpriced``, never read as free. No renewal link column exists, so evidence is a successor
at the same site and kind, draft/active/suspended, starting after this contract starts and
ending after it ends (earliest named). It covers only when it starts on or before ``ends_on``;
a later start is a ``renewal_gap``, not cover. Fails (CLI exit 1) on expired-but-active, or
expiring within ``--warn-days`` without covering evidence. Two batched queries: sites, then
every contract.
"""

from __future__ import annotations

from datetime import date

from solvara import contract_horizon_views as views
from solvara import validate, validity
from solvara.contracts import CONTRACT_KINDS, CYCLE_MONTHS, period_windows
from solvara.errors import NotFoundError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_cents, ratio_bp, require_non_negative

DEFAULT_WITHIN_DAYS = 365
DEFAULT_WARN_DAYS = 90
SUCCESSOR_STATUSES = ("draft", "active", "suspended")
LIVE_STATUSES = views.LIVE_STATUSES
BANDS = views.BANDS
_PERIODS_PER_YEAR = {"monthly": 12, "quarterly": 4, "annual": 1}


def _band(days: int) -> str:
    return next(
        name
        for name, low, high in BANDS
        if (low is None or days >= low) and (high is None or days <= high)
    )


def _successor(row: Row, rows: list[Row]) -> Payload | None:
    """Earliest same-site/same-kind successor, or None (see module)."""
    candidates = [
        o
        for o in rows
        if o["id"] != row["id"]
        and o["site_id"] == row["site_id"]
        and o["kind"] == row["kind"]
        and o["status"] in SUCCESSOR_STATUSES
        and str(o["starts_on"]) > str(row["starts_on"])
        and str(o["ends_on"]) > str(row["ends_on"])
    ]
    if not candidates:
        return None
    best = min(candidates, key=lambda o: (str(o["starts_on"]), str(o["code"])))
    gap = (parse_day(str(best["starts_on"])) - parse_day(str(row["ends_on"]))).days
    return {
        "code": best["code"],
        "status": best["status"],
        "counterparty": best["counterparty"],
        "same_counterparty": best["counterparty"] == row["counterparty"],
        "starts_on": best["starts_on"],
        "ends_on": best["ends_on"],
        "gap_days": max(0, gap),
        "covered": gap <= 0,
    }


def _item(row: Row, rows: list[Row], day: date, warn_days: int) -> Payload:
    start, end = parse_day(str(row["starts_on"])), parse_day(str(row["ends_on"]))
    status = str(row["status"])
    live, days = status in LIVE_STATUSES, (end - day).days
    in_force, expired_live = live and start <= day < end, live and end <= day
    not_started = live and start > day
    classification = (
        f"expired_{status}"
        if expired_live
        else "in_force"
        if in_force
        else "not_yet_started"
        if not_started
        else status
    )
    fee = int(row["fixed_fee_cents"])
    annualised = fee * _PERIODS_PER_YEAR[str(row["billing_cycle"])]
    remaining = sum(
        1 for _s, win_end in period_windows(start, end, str(row["billing_cycle"])) if win_end > day
    )
    successor = _successor(row, rows) if live else None
    covered = bool(successor and successor["covered"])
    warn = in_force and days <= warn_days
    flags = [
        name
        for name, hit in (
            ("expired_but_active", status == "active" and expired_live),
            ("expired_but_suspended", status == "suspended" and expired_live),
            ("expiring_within_warn", warn),
            ("uncovered_renewal", warn and not covered),
            ("renewal_gap", bool(successor and not successor["covered"])),
            ("successor_draft", bool(successor and successor["status"] == "draft")),
            ("not_yet_started", not_started),
            ("stale_draft", status == "draft" and end <= day),
            ("zero_fixed_fee", live and fee == 0),
        )
        if hit
    ]
    term_days = (end - start).days
    elapsed = min(max((day - start).days, 0), term_days)
    return {
        "code": row["code"],
        "site": row["site_code"],
        "counterparty": row["counterparty"],
        "kind": row["kind"],
        "status": status,
        "classification": classification,
        "starts_on": row["starts_on"],
        "ends_on": row["ends_on"],
        "billing_cycle": row["billing_cycle"],
        "fixed_fee_cents": fee,
        "annualised_fixed_fee_cents": annualised,
        "annualised_fixed_fee_usd": format_cents(annualised),
        "remaining_periods": remaining,
        "remaining_fixed_fee_cents": remaining * fee,
        "term_days": term_days,
        "term_progress_bp": ratio_bp(elapsed, term_days),
        "days_to_expiry": days,
        "days_overdue": max(0, -days) if expired_live else 0,
        "band": _band(days) if in_force or expired_live else None,
        "in_force": in_force,
        "successor": successor,
        "renewal_covered": covered,
        "flags": flags,
    }


def horizon_report(
    store: Store,
    *,
    as_of: str,
    within_days: int = DEFAULT_WITHIN_DAYS,
    warn_days: int = DEFAULT_WARN_DAYS,
    site_code: str | None = None,
    kind: str | None = None,
) -> Payload:
    """Expiry horizon snapshot; ``site_code`` scopes to one site (an
    unknown code errors, never an empty report), unscoped every site
    appears in the rollup, including sites holding no contracts."""
    day = parse_day(as_of, "as_of")
    within_days = require_non_negative(within_days, "within_days")
    warn_days = require_non_negative(warn_days, "warn_days")
    site_code = validate.optional_code(site_code, "site")
    kind = validate.optional_choice(kind, CONTRACT_KINDS, "kind")
    site_rows = store.fetch_all(
        "SELECT code FROM sites WHERE (? IS NULL OR code = ?) ORDER BY code", (site_code, site_code)
    )
    if site_code is not None and not site_rows:
        raise NotFoundError(f"site not found: {site_code}", code="site_not_found")
    rows = store.fetch_all(
        "SELECT contracts.*, sites.code AS site_code FROM contracts"
        " JOIN sites ON sites.id = contracts.site_id"
        " ORDER BY contracts.ends_on, contracts.code"
    )
    items = [
        _item(row, rows, day, warn_days)
        for row in rows
        if (site_code is None or row["site_code"] == site_code)
        and (kind is None or row["kind"] == kind)
    ]
    live = [i for i in items if i["status"] in LIVE_STATUSES]
    in_force = [i for i in items if i["in_force"]]

    def by_days(i: Payload) -> tuple[int, str]:
        return int(i["days_to_expiry"]), str(i["code"])

    expired_active = sorted(
        (i for i in items if "expired_but_active" in i["flags"]),
        key=lambda i: (-int(i["days_overdue"]), str(i["code"])),
    )
    expired_suspended = [i for i in items if "expired_but_suspended" in i["flags"]]
    expiring = sorted((i for i in in_force if int(i["days_to_expiry"]) <= within_days), key=by_days)
    warn_uncovered = sorted((i for i in items if "uncovered_renewal" in i["flags"]), key=by_days)
    compliant = not expired_active and not warn_uncovered
    nearest = min(in_force, key=by_days, default=None)
    sites = views.group_rows(items, within_days, "site", [str(r["code"]) for r in site_rows])
    counterparties = views.group_rows(
        items,
        within_days,
        "counterparty",
        sorted({str(i["counterparty"]) for i in items}),
    )
    counterparties.sort(key=lambda c: (-int(c["annualised_live_cents"]), str(c["counterparty"])))
    rollup = views.rollup(
        items,
        live=live,
        in_force=in_force,
        expiring=expiring,
        expired_active=expired_active,
        expired_suspended=expired_suspended,
        warn_uncovered=warn_uncovered,
        nearest=nearest,
        compliant=compliant,
    )
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "warn_days": warn_days,
        "horizon": validity.horizon_day(day, within_days).isoformat(),
        "warn_horizon": validity.horizon_day(day, warn_days).isoformat(),
        "site": site_code,
        "kind": kind,
        "rules": {
            "window": "half-open [starts_on, ends_on)",
            "live_statuses": list(LIVE_STATUSES),
            "bands": [name for name, _low, _high in BANDS],
            "billing_cycles": dict(CYCLE_MONTHS),
            "value_basis": "base fixed fee only; annualised and remaining windows,"
            " escalation/settlements excluded",
            "renewal_evidence": "earliest draft/active/suspended contract at the same"
            " site and kind ending later; covered only when it starts on or before"
            " ends_on",
            "fails_on": "expired-but-active, or expiring within warn_days without"
            " covering successor evidence",
        },
        "contracts": items,
        "bands": views.band_rows(items),
        "cumulative": views.cumulative_rows(in_force),
        "expiring": views.pick(
            expiring,
            "code site counterparty kind status ends_on days_to_expiry"
            " band annualised_fixed_fee_cents remaining_fixed_fee_cents"
            " renewal_covered successor flags",
        ),
        "expired_active": views.pick(
            expired_active,
            "code site counterparty kind ends_on days_overdue"
            " annualised_fixed_fee_cents renewal_covered successor flags",
        ),
        "expired_suspended": views.pick(
            expired_suspended, "code site counterparty kind ends_on days_overdue flags"
        ),
        "warn_uncovered": views.pick(
            warn_uncovered,
            "code site counterparty kind status ends_on"
            " days_to_expiry annualised_fixed_fee_cents successor flags",
        ),
        "by_kind": views.kind_rows(live),
        "sites": sites,
        "counterparties": counterparties,
        "rollup": rollup,
        "compliant": compliant,
    }
