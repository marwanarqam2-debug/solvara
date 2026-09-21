"""Audit-trail summary: windowed aggregation over ``audit_log``.

The bare ``audit`` command lists entries; this is the standalone
rollup: who did what to which entities, how busy each day was, and
whether any entry trips a watch rule.

Window conventions follow the sibling reports. ``--from``/``--to``
are ISO-8601 instants forming the half-open window ``[from, to)``
(the ``portfolio audit`` shape). ``--days N`` is the ``errors
trend`` shape: ``N`` whole UTC calendar days ending on ``--as-of``
(today UTC when omitted), so ``--days 1`` is today so far. The two
shapes do not mix; naming both, half of the instant pair, or
``--as-of`` beside instants is a validation error, never a guess.

Watch rules (``--watch-actor`` / ``--watch-action``, both
repeatable) are alerting rules, not narrowing filters: an entry
trips the watch when its actor matches *any* watched actor **or**
its action matches *any* watched action, so either red flag is
reported, never only their intersection. The CLI exits 1 when at
least one entry trips. The ``--entity``/``--code`` scope filters
from the bare ``audit`` listing apply first: the watch is evaluated
over exactly the entries the counts describe.

Every aggregate is a batched ``GROUP BY`` over bound parameters:
the query count is fixed however large the log grows. Group lists
sort by count descending, then name; shares are basis points.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from solvara import sqlident
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import (
    date_or_today,
    day_start,
    exclusive_end_stamp,
    format_instant,
    parse_instant,
    shifted_day,
    window_stamps,
)
from solvara.units import ratio_bp

DEFAULT_DAYS = 30
# Same ceiling as the errors trend (a decade of daily buckets).
MAX_DAYS = 3660

# Grouped dimensions: fixed literals, never operator input.
_DIMENSIONS = ("actor", "action", "entity")


def _clean_watch(values: list[str] | None, field: str) -> list[str]:
    """Watched names stripped, de-duplicated and sorted.

    A blank watch value is refused, not ignored: a watch that can
    never match would report a false all-clear.
    """
    cleaned: set[str] = set()
    for value in values or []:
        name = value.strip()
        if not name:
            raise ValidationError(f"{field} must not be blank", code="blank_value")
        cleaned.add(name)
    return sorted(cleaned)


def resolve_window(
    *,
    from_at: str | None,
    to_at: str | None,
    days: int | None,
    as_of: str | None,
) -> tuple[str, str, int | None, str | None]:
    """Window stamps ``[start, end)`` plus the day shape that made them.

    Returns ``(start, end, days, as_of_day)``; the last two are
    ``None`` for an explicit instant window.
    """
    if from_at or to_at:
        if not (from_at and to_at):
            raise ValidationError("--from and --to must be given together", code="bad_period")
        if days is not None or as_of:
            raise ValidationError(
                "--days/--as-of cannot be combined with --from/--to",
                code="bad_period",
            )
        start, end = window_stamps(
            parse_instant(from_at, "from"), parse_instant(to_at, "to"), "audit window"
        )
        return start, end, None, None
    count = DEFAULT_DAYS if days is None else days
    if count < 1:
        raise ValidationError("days must be positive", code="non_positive_value")
    if count > MAX_DAYS:
        raise ValidationError(f"days must be 1..{MAX_DAYS}", code="days_out_of_range")
    last_day = date_or_today(as_of, "as_of")
    # shifted_day: typed out_of_range before year 1, no OverflowError.
    first_day = shifted_day(last_day, -(count - 1), "as_of")
    start = format_instant(day_start(first_day))
    if last_day == date.max:
        # Day after 9999-12-31 is unrepresentable; the bound past its
        # final second sorts after every stamp: exact as a window end.
        end = exclusive_end_stamp(day_start(last_day) + timedelta(hours=23, minutes=59, seconds=59))
    else:
        end = format_instant(day_start(last_day + timedelta(days=1)))
    return start, end, count, last_day.isoformat()


def _scope(entity: str | None, code: str | None) -> tuple[str, list[Any]]:
    """Constant WHERE fragments and bound values for the scope filters."""
    clause = "at >= ? AND at < ?"
    params: list[Any] = []
    if entity is not None:
        clause += " AND entity = ?"
        params.append(entity)
    if code is not None:
        clause += " AND entity_code = ?"
        params.append(code)
    return clause, params


def _grouped(rows: list[Row], total: int) -> list[Payload]:
    return [
        {
            "name": str(row["name"]),
            "count": int(row["n"]),
            "share_bp": ratio_bp(int(row["n"]), total),
        }
        for row in rows
    ]


def _watch(
    store: Store,
    clause: str,
    params: list[Any],
    actors: list[str],
    actions: list[str],
) -> Payload:
    """Watch outcome over the scoped window; one grouped query.

    Grouping by (actor, action) counts each tripping entry once in
    ``matched`` even when it trips both rule kinds, while per-rule
    lists credit each rule. Quiet rules list with count 0.
    """
    by_actor: dict[str, int] = dict.fromkeys(actors, 0)
    by_action: dict[str, int] = dict.fromkeys(actions, 0)
    matched = 0
    if actors or actions:
        rules: list[str] = []
        rule_params: list[Any] = []
        if actors:
            rules.append(f"actor IN ({sqlident.placeholders(len(actors))})")
            rule_params += actors
        if actions:
            rules.append(f"action IN ({sqlident.placeholders(len(actions))})")
            rule_params += actions
        rows = store.fetch_all(
            "SELECT actor, action, COUNT(*) AS n FROM audit_log"  # noqa: S608 - constant fragments, bound values
            f" WHERE {clause} AND ({' OR '.join(rules)})"
            " GROUP BY actor, action",
            [*params, *rule_params],
        )
        for row in rows:
            count = int(row["n"])
            matched += count
            if str(row["actor"]) in by_actor:
                by_actor[str(row["actor"])] += count
            if str(row["action"]) in by_action:
                by_action[str(row["action"])] += count
    return {
        "actors": actors,
        "actions": actions,
        "matched": matched,
        "tripped": matched > 0,
        "by_actor": [{"name": name, "count": by_actor[name]} for name in actors],
        "by_action": [{"name": name, "count": by_action[name]} for name in actions],
    }


def summarize(
    store: Store,
    *,
    from_at: str | None = None,
    to_at: str | None = None,
    days: int | None = None,
    as_of: str | None = None,
    entity: str | None = None,
    code: str | None = None,
    watch_actors: list[str] | None = None,
    watch_actions: list[str] | None = None,
) -> Payload:
    """Aggregate the audit log over one window. Read-only.

    ``entity``/``code`` scope exactly as the bare ``audit`` listing
    filters (exact match; unknown value = empty summary). First/last
    entries break same-second ties by id, the listing's order.
    """
    start, end, day_count, as_of_day = resolve_window(
        from_at=from_at, to_at=to_at, days=days, as_of=as_of
    )
    actors = _clean_watch(watch_actors, "watch-actor")
    actions = _clean_watch(watch_actions, "watch-action")
    scope, scope_params = _scope(entity, code)
    params: list[Any] = [start, end, *scope_params]

    totals = store.fetch_one(
        "SELECT COUNT(*) AS n,"  # noqa: S608 - constant fragments, bound values
        " COUNT(DISTINCT actor) AS actors,"
        " COUNT(DISTINCT action) AS actions,"
        " COUNT(DISTINCT entity) AS entities,"
        " COUNT(DISTINCT entity_code) AS entity_codes,"
        " MIN(at) AS first_at, MAX(at) AS last_at"
        f" FROM audit_log WHERE {scope}",
        params,
    )
    total = int(totals["n"]) if totals else 0

    grouped: dict[str, list[Payload]] = {}
    for dimension in _DIMENSIONS:
        # Dimension is a fixed literal; every value is bound.
        rows = store.fetch_all(
            f"SELECT {dimension} AS name, COUNT(*) AS n FROM audit_log"  # noqa: S608 - fixed dimension literal
            f" WHERE {scope} GROUP BY name ORDER BY n DESC, name",
            params,
        )
        grouped[dimension] = _grouped(rows, total)

    day_rows = store.fetch_all(
        "SELECT substr(at, 1, 10) AS day, COUNT(*) AS n FROM audit_log"  # noqa: S608 - constant fragments
        f" WHERE {scope} GROUP BY day ORDER BY day",
        params,
    )
    by_day: list[Payload] = [
        {"day": str(row["day"]), "count": int(row["n"]), "share_bp": ratio_bp(int(row["n"]), total)}
        for row in day_rows
    ]
    # Earliest day wins a busiest-day tie.
    busiest = max(by_day, key=lambda item: int(item["count"]), default=None)

    def edge(order: str) -> Payload | None:
        row = store.fetch_one(
            "SELECT id, at, actor, action, entity, entity_code, detail"  # noqa: S608 - constant fragments
            f" FROM audit_log WHERE {scope} ORDER BY at {order}, id {order} LIMIT 1",
            params,
        )
        return dict(row) if row is not None else None

    return {
        "from": start,
        "to": end,
        "days": day_count,
        "as_of": as_of_day,
        "entity": entity,
        "code": code,
        "total": total,
        "distinct_actors": int(totals["actors"]) if totals else 0,
        "distinct_actions": int(totals["actions"]) if totals else 0,
        "distinct_entities": int(totals["entities"]) if totals else 0,
        "distinct_entity_codes": int(totals["entity_codes"]) if totals else 0,
        "active_days": len(by_day),
        "first_at": totals["first_at"] if totals else None,
        "last_at": totals["last_at"] if totals else None,
        "first_entry": edge("ASC"),
        "last_entry": edge("DESC"),
        "busiest_day": (
            {"day": busiest["day"], "count": busiest["count"]} if busiest is not None else None
        ),
        "by_actor": grouped["actor"],
        "by_action": grouped["action"],
        "by_entity": grouped["entity"],
        "by_day": by_day,
        "watch": _watch(store, scope, params, actors, actions),
    }
