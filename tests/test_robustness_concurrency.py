"""Robustness under concurrent writers and interrupted transactions.

Solvara is a single-file SQLite register that several operator
processes may open at once. These suites prove the guarantees that
shape relies on: parallel writers on separate connections all land
without lost updates, a race for one code has exactly one winner,
a held write lock makes other writers wait (busy timeout) rather
than corrupt or partially write, readers keep seeing the last
committed state while a transaction is open, and a transaction
that fails midway rolls back whole -- audit rows included.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

import pytest

from solvara import sites
from solvara.errors import ConflictError, ValidationError
from solvara.store import Store


def migrated_store(db_path: Path) -> Store:
    store = Store(db_path)
    store.migrate()
    return store


def add_site(store: Store, code: str) -> None:
    sites.add_site(
        store,
        "ops.lead",
        code=code,
        name=f"Site {code}",
        kind="solar",
        grid_limit_w=1000,
    )


def test_parallel_writers_all_land(db_path: Path) -> None:
    migrated_store(db_path).close()
    workers, per_worker = 8, 10
    barrier = threading.Barrier(workers)
    failures: list[BaseException] = []

    def write_batch(worker: int) -> None:
        try:
            with Store(db_path) as store:
                barrier.wait(timeout=30)
                for slot in range(per_worker):
                    add_site(store, f"W{worker}-{slot:02d}")
        except BaseException as exc:  # collected, asserted below
            failures.append(exc)

    threads = [threading.Thread(target=write_batch, args=(w,)) for w in range(workers)]
    started = time.perf_counter()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not any(thread.is_alive() for thread in threads)
    assert failures == []
    assert time.perf_counter() - started < 60.0
    with Store(db_path) as store:
        assert store.count_rows("sites") == workers * per_worker
        # No lost or doubled audit rows under contention either.
        assert store.count_rows("audit_log") == workers * per_worker
        codes = {row["code"] for row in store.fetch_all("SELECT code FROM sites")}
    assert len(codes) == workers * per_worker


def test_same_code_race_has_exactly_one_winner(db_path: Path) -> None:
    migrated_store(db_path).close()
    workers = 8
    barrier = threading.Barrier(workers)
    outcomes: list[str] = []
    lock = threading.Lock()

    def race() -> None:
        try:
            with Store(db_path) as store:
                barrier.wait(timeout=30)
                add_site(store, "RACE-01")
            outcome = "created"
        except ConflictError as exc:
            outcome = exc.code
        with lock:
            outcomes.append(outcome)

    threads = [threading.Thread(target=race) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert outcomes.count("created") == 1
    assert outcomes.count("duplicate_code") == workers - 1
    with Store(db_path) as store:
        assert store.count_rows("sites") == 1
        assert store.count_rows("audit_log") == 1


def test_held_write_lock_blocks_then_releases_cleanly(db_path: Path) -> None:
    holder = migrated_store(db_path)
    waiter = Store(db_path)
    try:
        # The store promises a five-second busy timeout by default.
        timeout = waiter.fetch_one("PRAGMA busy_timeout")
        assert timeout is not None and int(next(iter(timeout.values()))) == 5000
        with holder.transaction():
            add_site(holder, "HELD-01")
            # Readers on another connection still see the last
            # committed state, never the uncommitted row.
            assert waiter.count_rows("sites") == 0
            # A writer with a short timeout fails cleanly instead of
            # writing partially or corrupting the register.
            waiter.conn.execute("PRAGMA busy_timeout = 200")
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                add_site(waiter, "WAIT-01")
            assert waiter.count_rows("sites") == 0
        # Once the lock releases, the same write lands whole.
        waiter.conn.execute("PRAGMA busy_timeout = 5000")
        add_site(waiter, "WAIT-01")
        assert waiter.count_rows("sites") == 2
        assert waiter.count_rows("audit_log") == 2
    finally:
        holder.close()
        waiter.close()


def test_failed_transaction_rolls_back_whole(db_path: Path) -> None:
    with migrated_store(db_path) as store:
        add_site(store, "KEEP-01")
        with (
            pytest.raises(RuntimeError, match="simulated crash"),
            store.transaction(),
        ):
            add_site(store, "LOST-01")
            add_site(store, "LOST-02")
            raise RuntimeError("simulated crash")
        codes = [row["code"] for row in store.fetch_all("SELECT code FROM sites")]
        assert codes == ["KEEP-01"]
        # Audit rows from the rolled-back transaction are gone too:
        # the log never claims a mutation that did not commit.
        assert store.count_rows("audit_log") == 1
        # The store is immediately usable again after the rollback.
        add_site(store, "AFTER-01")
        assert store.count_rows("sites") == 2


def test_nested_transactions_join_the_outer_one(db_path: Path) -> None:
    with migrated_store(db_path) as store:
        # Domain writes open their own transaction; nesting them in
        # an outer block makes the batch atomic as a unit.
        with (
            pytest.raises(RuntimeError, match="abort batch"),
            store.transaction(),
        ):
            add_site(store, "BATCH-01")
            with store.transaction():
                add_site(store, "BATCH-02")
            raise RuntimeError("abort batch")
        assert store.count_rows("sites") == 0
        assert store.count_rows("audit_log") == 0
        with store.transaction():
            add_site(store, "BATCH-01")
            add_site(store, "BATCH-02")
        assert store.count_rows("sites") == 2
        # Audit writes outside any transaction are refused outright,
        # so a mutation can never land unaudited by accident.
        with pytest.raises(ValidationError) as excinfo:
            store.audit("ops.lead", "site.add", "site", "BATCH-01")
        assert excinfo.value.code == "audit_outside_tx"
