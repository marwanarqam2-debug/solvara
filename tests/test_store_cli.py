from pathlib import Path

import pytest

from solvara.cli import build_parser, leaf_commands, main
from solvara.errors import EnvironmentError_, ValidationError
from solvara.render import table
from solvara.store import Store
from solvara.timeutil import day_bounds, parse_day, period_seconds
from solvara.units import format_kw, require_non_negative, require_positive
from solvara.validate import optional_text, require_name
from tests.conftest import Runner


def test_init_and_asset_show_list(seeded: Runner) -> None:
    status, payload, _ = seeded("init")
    assert status == 0
    assert payload["schema_version"] >= 1  # type: ignore[index]
    status, payload, _ = seeded("asset", "show", "PV-01")
    assert payload["asset"]["rated_kw"] == "500.000"  # type: ignore[index]
    status, payload, _ = seeded("asset", "list", "--kind", "battery")
    assert payload["count"] == 1  # type: ignore[index]
    status, payload, _ = seeded("asset", "list", "--site", "SITE-01", "--status", "operating")
    assert payload["count"] == 2  # type: ignore[index]
    status, _, text = seeded("asset", "list", as_json=False)
    assert "BAT-01" in text


def test_leaf_commands_cover_surface() -> None:
    commands = leaf_commands(build_parser())
    assert "site add" in commands
    assert "asset status" in commands
    assert "audit" in commands
    assert commands == sorted(commands)


def test_store_transaction_rolls_back(tmp_path: Path) -> None:
    with Store(tmp_path / "x.db") as store:
        store.migrate()
        with pytest.raises(RuntimeError), store.transaction():
            store.execute(
                "INSERT INTO sites(code, name, kind, status, grid_limit_w, timezone,"
                " commissioned_on, created_at, updated_at)"
                " VALUES ('S-01', 'S', 'solar', 'planned', 0, 'UTC', NULL, 't', 't')"
            )
            raise RuntimeError("boom")
        assert store.count_rows("sites") == 0
        with store.transaction(), store.transaction():
            store.audit("ops", "test", "site", "S-01")
        assert store.count_rows("audit_log") == 1
        with pytest.raises(ValidationError):
            store.audit("ops", "test", "site", "S-01")
        with pytest.raises(ValidationError):
            store.count_rows("nope")


def test_store_refuses_newer_schema(tmp_path: Path) -> None:
    path = tmp_path / "x.db"
    with Store(path) as store:
        store.migrate()
        store.conn.execute("PRAGMA user_version = 999")
    with Store(path) as store, pytest.raises(EnvironmentError_):
        store.migrate()


def test_database_file_permissions(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "x.db"
    with Store(path) as store:
        store.migrate()
    assert oct(path.stat().st_mode & 0o777) == "0o600"


def test_main_error_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = str(tmp_path / "x.db")
    assert main(["--db", db, "--json", "site", "show", "NOPE-01"]) == 1
    assert "site_not_found" in capsys.readouterr().err
    assert main(["--db", db, "site", "show", "bad code"]) == 2
    assert "error" in capsys.readouterr().err


def test_render_empty_table() -> None:
    assert table([], [("code", "code")]) == ["(none)"]


def test_misc_units_and_validation() -> None:
    assert format_kw(-1500) == "-1.500"
    with pytest.raises(ValidationError):
        require_positive(0, "x")
    with pytest.raises(ValidationError):
        require_non_negative(-1, "x")
    assert require_name("  North   Field ") == "North Field"
    with pytest.raises(ValidationError):
        require_name("   ")
    with pytest.raises(ValidationError):
        require_name("x" * 200)
    assert optional_text(None, "note") == ""
    with pytest.raises(ValidationError):
        optional_text("x" * 600, "note")
    start, end = day_bounds(parse_day("2026-01-01"))
    assert period_seconds(start, end) == 86400
