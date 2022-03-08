import json
from pathlib import Path

from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner


def _generation(run: Runner) -> None:
    run("meter", "add", "M-GEN-01", "--site", "SITE-01", "--kind", "generation", "--asset", "PV-01")
    run("meter", "add", "M-EXP-01", "--site", "SITE-01", "--kind", "export")
    for meter, start, end in (("M-GEN-01", "0", "2400"), ("M-EXP-01", "0", "2000")):
        run("reading", "add", meter, "--at", "2026-01-01T00:00:00Z", "--cumulative-kwh", start)
        run("reading", "add", meter, "--at", "2026-01-01T12:00:00Z", "--cumulative-kwh", end)


def test_site_performance_math(seeded: Runner) -> None:
    _generation(seeded)
    # 6h unplanned outage on PV-01 (500 of 750 kW installed).
    seeded(
        "outage",
        "add",
        "OUT-01",
        "--asset",
        "PV-01",
        "--starts-at",
        "2026-01-01T00:00:00Z",
        "--ends-at",
        "2026-01-01T06:00:00Z",
        "--cause",
        "fault",
    )
    status, payload, _ = seeded(
        "report",
        "site",
        "--site",
        "SITE-01",
        "--from",
        "2026-01-01T00:00:00Z",
        "--to",
        "2026-01-02T00:00:00Z",
    )
    assert status == 0
    report = payload["report"]  # type: ignore[index]
    assert report["generation_wh"] == 2_400_000
    # Operating 750 kW x 24h = 18000 kWh max; 2400/18000 = 13.33%.
    assert report["capacity_factor_bp"] == 1333
    # Availability: 1 - (500kW*6h)/(750kW*24h) = 1 - 1/6 = 83.33%.
    assert report["availability_bp"] == 8333
    assert report["specific_yield_wh_per_kwp"] == 3200
    status, payload, _ = seeded(
        "report", "fleet", "--from", "2026-01-01T00:00:00Z", "--to", "2026-01-02T00:00:00Z"
    )
    assert payload["report"]["generation_wh"] == 2_400_000  # type: ignore[index]


def test_health_and_metrics(seeded: Runner) -> None:
    status, payload, _ = seeded("health")
    assert status == 0
    assert payload["health"]["integrity"] == "ok"  # type: ignore[index]
    status, payload, _ = seeded("metrics")
    metrics = payload["metrics"]  # type: ignore[index]
    assert metrics["sites_operating"] == 1
    assert metrics["assets_operating"] == 2
    assert metrics["operating_rated_w"] == 750_000


def test_export_import_round_trip(seeded: Runner, tmp_path: Path) -> None:
    _generation(seeded)
    export_path = tmp_path / "export.json"
    assert seeded("export", str(export_path))[0] == 0
    document = json.loads(export_path.read_text())
    assert document["tables"]["sites"][0]["code"] == "SITE-01"
    # Import into the same database: every row conflicts, reported partial.
    status, payload, _ = seeded("import", str(export_path))
    assert status == 1
    assert payload["import"]["partial"] is True  # type: ignore[index]
    assert payload["import"]["failures"]  # type: ignore[index]


def test_import_rejects_unknown_table(seeded: Runner, tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"schema_version": SCHEMA_VERSION, "tables": {"secrets": []}}))
    status, payload, _ = seeded("import", str(bad))
    assert status == 2
    assert payload["error"] == "bad_export"  # type: ignore[index]


def test_backup_and_restore(seeded: Runner, tmp_path: Path) -> None:
    backup_path = tmp_path / "backup.db"
    assert seeded("backup", str(backup_path))[0] == 0
    assert oct(backup_path.stat().st_mode & 0o777) == "0o600"
    target = tmp_path / "restored.db"
    assert seeded("restore", str(backup_path), "--to", str(target))[0] == 0
    status, payload, _ = seeded("restore", str(backup_path), "--to", str(target))
    assert status == 2
    assert payload["error"] == "target_exists"  # type: ignore[index]
    assert seeded("restore", str(backup_path), "--to", str(target), "--force")[0] == 0


def test_user_roles_enforced(seeded: Runner) -> None:
    # First user must be admin.
    status, payload, _ = seeded("user", "add", "VIEWER1", "--name", "Vic", "--role", "viewer")
    assert payload["error"] == "bootstrap_admin"  # type: ignore[index]
    assert (
        seeded("user", "add", "ADMIN1", "--name", "Ada", "--role", "admin", actor="ADMIN1")[0] == 0
    )
    # Unknown actor can no longer mutate.
    status, payload, _ = seeded(
        "site", "add", "SITE-02", "--name", "Two", "--kind", "solar", "--grid-limit-kw", "10"
    )
    assert status == 1
    assert payload["error"] == "unknown_actor"  # type: ignore[index]
    assert (
        seeded("user", "add", "VIEWER1", "--name", "Vic", "--role", "viewer", actor="ADMIN1")[0]
        == 0
    )
    # Viewer is read-only but can read.
    status, payload, _ = seeded(
        "site",
        "add",
        "SITE-02",
        "--name",
        "Two",
        "--kind",
        "solar",
        "--grid-limit-kw",
        "10",
        actor="VIEWER1",
    )
    assert payload["error"] == "viewer_read_only"  # type: ignore[index]
    assert seeded("site", "list", actor="VIEWER1")[0] == 0
    # Viewer cannot manage users.
    status, payload, _ = seeded(
        "user", "add", "OP1", "--name", "Op", "--role", "operator", actor="VIEWER1"
    )
    assert payload["error"] == "admin_required"  # type: ignore[index]
    # Last admin cannot be disabled.
    status, payload, _ = seeded("user", "status", "ADMIN1", "disabled", actor="ADMIN1")
    assert payload["error"] == "last_admin"  # type: ignore[index]
    status, payload, _ = seeded("user", "list", actor="ADMIN1")
    assert payload["count"] == 2  # type: ignore[index]
