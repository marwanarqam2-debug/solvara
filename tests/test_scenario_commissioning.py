"""End-to-end commissioning: empty database to an operating site.

The first day of a site's life runs through registers that later
scenarios take for granted: init and schema, the land lease, the
operating permit, insurance, asset and site lifecycles, crew,
metering, and finally the operator's proof that the whole thing is
sound -- health, metrics, status counts, an export, and a backup
that restores into a database answering the same questions.  A
second scenario hands the commissioned site to named users and
checks the role gates hold from that moment on.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from solvara import __version__
from solvara.cli import main
from solvara.schema import SCHEMA_VERSION
from tests.conftest import Runner, active_lease, add_permit, add_policy, err, ok


def _commission(run: Runner) -> None:
    ok(run, "site add SITE-01 --name NorthField --kind hybrid --grid-limit-kw 1000")
    active_lease(run)
    add_permit(run)
    add_policy(run)
    ok(
        run,
        "asset add PV-01 --site SITE-01 --kind solar_array --name Array1 --rated-kw 500",
    )
    ok(
        run,
        "asset add BAT-01 --site SITE-01 --kind battery --name Battery1"
        " --rated-kw 250 --capacity-kwh 1000",
    )
    for code in ("PV-01", "BAT-01"):
        ok(run, f"asset status {code} installed")
        ok(run, f"asset status {code} operating")
    ok(run, "site status SITE-01 commissioning")
    ok(run, "site status SITE-01 operating")


def test_greenfield_site_commissions_and_proves_sound(
    run: Runner, db_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    init = ok(run, "init")
    assert init["database"] == str(db_path)
    assert init["schema_version"] == SCHEMA_VERSION == 72
    assert init["version"] == __version__
    # Init is idempotent, which container start scripts rely on.
    assert ok(run, "init") == init
    empty = ok(run, "status")["counts"]
    assert empty["sites"] == 0 and empty["assets"] == 0

    _commission(run)
    # The site is operating but its permit is only applied for: the
    # compliance report must call that out, not pass silently.
    status, payload, _ = run("sitepermit", "compliance", "--as-of", "2026-06-01")
    assert status == 1
    compliance = payload["compliance"]  # type: ignore[index]
    assert compliance["operating_sites"] == 1 and compliance["compliant_sites"] == 0
    assert compliance["violations"][0]["reason"] == "no_operating_permit"
    granted = ok(
        run,
        "sitepermit status SP-01 granted --issued-on 2026-01-01 --expires-on 2031-01-01",
    )["site_permit"]
    assert granted["in_force"] is True
    status, payload, _ = run("sitepermit", "compliance", "--as-of", "2026-06-01")
    assert status == 0 and payload["compliance"]["compliant_sites"] == 1  # type: ignore[index]

    # First generation day: meter, readings, site performance.
    ok(run, "meter add M-GEN-01 --site SITE-01 --kind generation --asset PV-01")
    ok(run, "reading add M-GEN-01 --at 2026-01-01T00:00:00Z --cumulative-kwh 0")
    ok(run, "reading add M-GEN-01 --at 2026-01-01T12:00:00Z --cumulative-kwh 2400")
    report = ok(
        run,
        "report site --site SITE-01" " --from 2026-01-01T00:00:00Z --to 2026-01-02T00:00:00Z",
    )["report"]
    assert report["generation_wh"] == 2_400_000
    # 2,400 kWh against 750 kW operating for 24 hours is 13.33%.
    assert report["capacity_factor_bp"] == 1333
    assert report["availability_bp"] == 10_000

    health = ok(run, "health")["health"]
    assert health["integrity"] == "ok"
    assert health["schema_version"] == 80
    assert health["schema_version"] == 80
    assert health["schema_version"] == 80
    assert health["schema_version"] == 80
    metrics = ok(run, "metrics")["metrics"]
    assert metrics["sites_operating"] == 1 and metrics["assets_operating"] == 2
    assert metrics["operating_rated_w"] == 750_000
    assert metrics["open_faults"] == 0 and metrics["open_work_orders"] == 0
    counts = ok(run, "status")["counts"]
    assert counts["sites"] == 1 and counts["assets"] == 2
    assert counts["land_leases"] == 1 and counts["insurance_policies"] == 1
    assert counts["audit_log"] >= 10

    # Export carries the whole register at the same schema version;
    # re-importing it into its own database conflicts row by row
    # and reports partial rather than duplicating anything.
    export_path = tmp_path / "export.json"
    ok(run, f"export {export_path}")
    document = json.loads(export_path.read_text())
    assert document["schema_version"] == 80
    assert document["schema_version"] == 80
    assert document["schema_version"] == 80
    assert document["schema_version"] == 80
    assert [row["code"] for row in document["tables"]["sites"]] == ["SITE-01"]
    assert len(document["tables"]["assets"]) == 2
    assert len(document["tables"]["audit_log"]) == counts["audit_log"]
    status, payload, _ = run("import", str(export_path))
    assert status == 1 and payload["import"]["partial"] is True  # type: ignore[index]
    assert ok(run, "status")["counts"]["sites"] == 1

    # Backup restores into a fresh database that answers identically,
    # and restoring over an existing target needs an explicit force.
    backup_path = tmp_path / "backup.db"
    ok(run, f"backup {backup_path}")
    assert oct(backup_path.stat().st_mode & 0o777) == "0o600"
    target = tmp_path / "restored.db"
    ok(run, f"restore {backup_path} --to {target}")
    assert err(run, f"restore {backup_path} --to {target}") == "target_exists"
    assert main(["--db", str(target), "--actor", "ops.lead", "--json", "status"]) == 0
    restored = json.loads(capsys.readouterr().out)
    assert restored["schema_version"] == 80
    assert restored["schema_version"] == 80
    assert restored["schema_version"] == 80
    assert restored["schema_version"] == 80
    assert restored["counts"]["sites"] == 1 and restored["counts"]["assets"] == 2
    # One more audit row than the export: the backup itself is audited.
    assert restored["counts"]["audit_log"] == counts["audit_log"] + 1


def test_commissioned_site_hands_over_to_named_users(seeded: Runner) -> None:
    # The first named user must be an admin; from then on unknown
    # actors can no longer mutate the commissioned register.
    assert err(seeded, "user add VIEWER1 --name Vic --role viewer") == "bootstrap_admin"
    ok(seeded, "user add ADMIN1 --name Ada --role admin", actor="ADMIN1")
    assert (
        err(seeded, "site add SITE-02 --name Two --kind solar --grid-limit-kw 10")
        == "unknown_actor"
    )
    ok(seeded, "user add OP1 --name Ola --role operator", actor="ADMIN1")
    ok(seeded, "user add VIEWER1 --name Vic --role viewer", actor="ADMIN1")
    # The operator works the site; the viewer only reads it.
    ok(
        seeded,
        "asset add PV-02 --site SITE-01 --kind solar_array --name Array2 --rated-kw 100",
        actor="OP1",
    )
    assert (
        err(
            seeded,
            "asset add PV-03 --site SITE-01 --kind solar_array --name Array3 --rated-kw 100",
            actor="VIEWER1",
        )
        == "viewer_read_only"
    )
    assert ok(seeded, "asset list --site SITE-01", actor="VIEWER1")["count"] == 3
    # User administration stays with the admin, and the last admin
    # cannot be disabled out from under the register.
    assert err(seeded, "user add OP2 --name Pam --role operator", actor="VIEWER1") == (
        "admin_required"
    )
    assert err(seeded, "user status ADMIN1 disabled", actor="ADMIN1") == "last_admin"
    users = ok(seeded, "user list", actor="ADMIN1")
    assert users["count"] == 3
    audit = ok(seeded, "audit --entity asset", actor="ADMIN1")["audit"]
    assert audit[-1]["entity_code"] == "PV-02" and audit[-1]["actor"] == "OP1"
