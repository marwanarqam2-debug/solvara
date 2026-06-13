"""Batched child-row fetching for reports: one query, many parents.

Report loops used to fetch each parent's latest child, count or
aggregate with a query per row (N+1). These helpers fetch the same
rows for every parent at once through ``sqlident.in_clause_sql``
and group them in memory, so a report's query count stays flat as
the register grows. The SELECT and tail (extra predicates, ORDER
BY) are fixed literals in the calling module; parent ids and any
extra values are bound parameters. Ids are chunked so a large
register never exceeds SQLite's bound-variable limit.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from solvara import sqlident
from solvara.store import Row, Store

# Stay well under SQLite's default 999-variable ceiling once the
# caller's own parameters are added.
_CHUNK = 400


def _chunks(ids: Sequence[object]) -> list[list[object]]:
    unique = list(dict.fromkeys(ids))
    return [unique[start : start + _CHUNK] for start in range(0, len(unique), _CHUNK)]


def grouped(
    store: Store,
    select: str,
    column: str,
    ids: Sequence[object],
    *,
    key: str,
    tail: str = "",
    params: Sequence[object] = (),
) -> dict[object, list[Row]]:
    """Rows for every parent id, grouped by the ``key`` column value.

    ``select`` is a caller-literal SELECT without a WHERE clause and
    must project the grouping column (as ``key`` when it is not the
    plain column name, e.g. ``cs_gardens.code AS garden_code``).
    ``tail`` carries extra predicates and the ORDER BY; row order
    inside each group is the query's order, exactly as a per-parent
    query with the same tail would have returned.
    """
    groups: dict[object, list[Row]] = {}
    for chunk in _chunks(ids):
        sql = sqlident.in_clause_sql(select, column, len(chunk), tail)
        for row in store.fetch_all(sql, [*chunk, *params]):
            groups.setdefault(row[key], []).append(row)
    return groups


def latest(
    store: Store,
    select: str,
    column: str,
    ids: Sequence[object],
    *,
    key: str,
    tail: str = "",
    params: Sequence[object] = (),
) -> dict[object, Row]:
    """First row per parent under the tail's ORDER BY (the latest).

    The batched form of ``... WHERE parent = ? ORDER BY ... LIMIT
    1`` per row: order the tail newest-first (with the same
    tiebreak the per-row query used) and each parent keeps its
    first row; parents with no matching child are absent.
    """
    return {
        parent: rows[0]
        for parent, rows in grouped(
            store, select, column, ids, key=key, tail=tail, params=params
        ).items()
    }


def totals(
    store: Store,
    select: str,
    column: str,
    ids: Sequence[object],
    *,
    key: str,
    tail: str = "",
    params: Sequence[object] = (),
) -> dict[object, Row]:
    """One aggregate row per parent (GROUP BY in the tail).

    Parents with no child rows are absent from the result, so
    callers read a missing parent as the zero aggregate the
    per-row COUNT/SUM query would have returned.
    """
    return latest(store, select, column, ids, key=key, tail=tail, params=params)


def rows_by_id(store: Store, key: str, sql: str, params: tuple[object, ...] = ()) -> dict[int, Row]:
    """One aggregate/latest row per parent id, keyed by that id.

    Six report modules each carried a private ``_grouped`` doing
    exactly this over a GROUP BY (or latest-per-parent) SELECT,
    differing only in the id column name; the keying lives here
    once. The first row per id wins: aggregates yield one row per
    parent anyway, and a latest-per-parent query orders newest
    first. (The private copies keyed by dict comprehension, so
    the EGS well report's ``latest_rate`` silently kept the
    oldest verified flow test instead of the newest.)
    """
    keyed: dict[int, Row] = {}
    for row in store.fetch_all(sql, params):
        keyed.setdefault(int(row[key]), row)
    return keyed


def grouped_by_id(rows: list[Row], key: str) -> dict[int, list[Row]]:
    """In-memory child rows grouped by their parent-id column.

    The DAC, SAF and heat-pump reports each carried a private
    ``_by_<parent>`` loop over a whole-table scan; the grouping
    lives here once, row order inside each group preserved.
    """
    grouped: dict[int, list[Row]] = {}
    for row in rows:
        grouped.setdefault(int(row[key]), []).append(row)
    return grouped


def grouper(key: str) -> Callable[[list[Row]], dict[int, list[Row]]]:
    """Bind ``grouped_by_id`` to one parent-id column, as a declaration."""
    return lambda rows: grouped_by_id(rows, key)
