"""Failure injection: a crash mid-mutation commits neither half.

The audit write is the last step of every mutation and shares its
transaction, so forcing it to fail must roll the domain change back
too. Import is one transaction for the whole file: a crash part-way
leaves the target database untouched.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from solvara import sites, transfer
from solvara.store import Store
from tests.conftest import Runner


def _boom(*args: object, **kwargs: object) -> None:
    raise RuntimeError("injected failure")


def test_audit_failure_rolls_back_mutation(
    seeded: Runner, db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Store, "audit", _boom)
    with pytest.raises(RuntimeError), Store(db_path) as store:
        store.migrate()
        sites.add_site(
            store,
            "ops.lead",
            code="SITE-02",
            name="South",
            kind="solar",
            grid_limit_w=100_000,
        )
    monkeypatch.undo()
    status, payload, _ = seeded("site", "show", "SITE-02")
    assert (status, payload["error"]) == (1, "site_not_found")  # type: ignore[index]
    status, payload, _ = seeded("audit", "--entity", "site")
    codes = [entry["entity_code"] for entry in payload["audit"]]  # type: ignore[index]
    assert "SITE-02" not in codes


def test_import_crash_rolls_back_whole_file(
    seeded: Runner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    export_path = tmp_path / "export.json"
    assert seeded("export", str(export_path))[0] == 0
    document = json.loads(export_path.read_text())
    assert document["tables"]["sites"]

    target = tmp_path / "target.db"
    real_execute = Store.execute
    calls = {"n": 0}

    def flaky(self: Store, sql: str, params: object = ()) -> int:
        calls["n"] += 1
        if calls["n"] == 5:
            raise RuntimeError("injected crash mid-import")
        return real_execute(self, sql, params)  # type: ignore[arg-type]

    monkeypatch.setattr(Store, "execute", flaky)
    with pytest.raises(RuntimeError), Store(target) as store:
        store.migrate()
        transfer.import_document(store, "ops.lead", document)
    monkeypatch.undo()
    with Store(target) as store:
        store.migrate()
        for table in ("sites", "assets", "audit_log"):
            assert store.count_rows(table) == 0, table
        # The same document imports cleanly once the fault is gone.
        result = transfer.import_document(store, "ops.lead", document)
        assert result["imported"]["sites"] == 1  # type: ignore[index]


def test_listing_is_complete_beyond_any_page_size(seeded: Runner) -> None:
    for index in range(60):
        code = f"PV-{index + 10:02d}"
        status, _, text = seeded(
            "asset",
            "add",
            code,
            "--site",
            "SITE-01",
            "--kind",
            "solar_array",
            "--name",
            f"Array {index}",
            "--rated-kw",
            "10",
        )
        assert status == 0, text
    status, payload, _ = seeded("asset", "list", "--site", "SITE-01")
    assert status == 0
    assert payload["count"] == 62  # type: ignore[index]
    codes = [row["code"] for row in payload["assets"]]  # type: ignore[index]
    assert len(set(codes)) == 62
