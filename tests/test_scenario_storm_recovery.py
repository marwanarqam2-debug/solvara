"""End-to-end storm recovery: damage, incident, claim, corrective action.

A storm night writes to five registers at once: a fault and outage
on the array, a safety incident linked to that fault, an insurance
claim against the site policy, and corrective actions with owners
and due dates.  These scenarios follow the recovery to closure and
pin the money (deductible, committed cover, remaining limit) and
the gates (segregated investigation and claim decision, no closure
over open actions, no policy void over an open claim).
"""

from tests.conftest import Runner, add_claim, add_fault, add_outage, add_policy, err, ok


def _storm(run: Runner) -> None:
    add_policy(run)
    assert add_fault(run, "2026-03-01T02:00:00Z", "StormToreStringBox", severity="critical")[0] == 0
    assert (
        add_outage(run, "2026-03-01T02:00:00Z", "weather", ends_at="2026-03-01T10:00:00Z")[0] == 0
    )
    incident = ok(
        run,
        "incident report INC-01 --site SITE-01 --kind equipment"
        " --severity critical --occurred-at 2026-03-01T02:30:00Z"
        " --description StormDamageToArray --asset PV-01 --fault FLT-01",
    )["incident"]
    assert incident["status"] == "reported"


def test_storm_damage_to_settled_claim_and_closed_incident(seeded: Runner) -> None:
    _storm(seeded)
    assert ok(seeded, "asset show PV-01")["asset"]["status"] == "faulted"
    summary = ok(seeded, "incident summary --site SITE-01")["summary"]
    assert summary["open_incidents"] == 1
    assert summary["by_severity"]["critical"] == {"total": 1, "open": 1, "closed": 0}

    # The reporter cannot investigate their own critical incident.
    assert err(seeded, "incident investigate INC-01") == "segregation_of_duties"
    ok(seeded, "incident investigate INC-01", actor="safety.lead")
    ok(
        seeded,
        "action add ACT-01 --incident INC-01 --title FitStormClamps"
        " --owner tech.a --due-on 2026-03-20",
    )
    ok(
        seeded,
        "incident root-cause INC-01 --root-cause ClampTorqueBelowSpec",
        actor="safety.lead",
    )
    # Closure waits for the corrective action, however complete the
    # paperwork otherwise looks.
    assert err(seeded, "incident close INC-01", actor="safety.lead") == "actions_open"

    claim = add_claim(seeded, **{"--incident-ref": "INC-01"})
    assert claim["status"] == "draft" and claim["incident_ref"] == "INC-01"
    ok(seeded, "insclaim submit ICL-01 --on 2026-03-05")
    # The submitter cannot decide their own claim either.
    assert err(seeded, "insclaim approve ICL-01 --on 2026-03-10") == "segregation_of_duties"
    approved = ok(
        seeded,
        "insclaim approve ICL-01 --on 2026-03-10 --approved-usd 15000",
        actor="finance.lead",
    )["insclaim"]
    # $15,000 approved less the $1,000 deductible pays $14,000, and
    # that net amount is what commits against the $100,000 limit.
    assert approved["deductible_cents"] == 100_000
    assert approved["net_payable_cents"] == 1_400_000
    policy = ok(seeded, "policy show POL-01 --as-of 2026-03-11")["policy"]
    assert policy["committed_cents"] == 1_400_000
    assert policy["committed_cents"] + policy["remaining_cents"] == policy["cover_limit_cents"]
    settled = ok(seeded, "insclaim settle ICL-01 --on 2026-03-20", actor="finance.lead")["insclaim"]
    assert settled["status"] == "settled"
    # Settled money stays committed; the limit does not refill.
    policy = ok(seeded, "policy show POL-01 --as-of 2026-04-01")["policy"]
    assert policy["remaining_cents"] == 8_600_000

    # Repair, verify the action second-person, then close.
    ok(seeded, "fault status FLT-01 acknowledged")
    ok(seeded, "fault status FLT-01 resolved --resolution StringBoxReplaced")
    ok(seeded, "asset status PV-01 maintenance")
    ok(seeded, "asset status PV-01 operating")
    ok(seeded, "action complete ACT-01", actor="tech.a")
    assert err(seeded, "action verify ACT-01", actor="tech.a") == "segregation_of_duties"
    ok(seeded, "action verify ACT-01", actor="safety.lead")
    closed = ok(seeded, "incident close INC-01", actor="safety.lead")["incident"]
    assert closed["status"] == "closed"
    assert closed["root_cause"] == "ClampTorqueBelowSpec"
    summary = ok(seeded, "incident summary --site SITE-01")["summary"]
    assert summary["open_incidents"] == 0
    # Eight storm hours on the 500 kW array price the lost day.
    report = ok(
        seeded,
        "report asset --asset PV-01" " --from 2026-03-01T00:00:00Z --to 2026-03-02T00:00:00Z",
    )["report"]
    assert report["downtime_seconds"] == 8 * 3600
    assert report["estimated_lost_wh"] == 4_000_000


def test_claims_compete_for_one_cover_limit(seeded: Runner) -> None:
    add_policy(seeded, **{"--cover-limit-usd": "10000", "--deductible-usd": "1000"})
    # Two $9,000 storm claims each fit the $10,000 limit alone; the
    # second approval must respect what the first committed.
    add_claim(seeded, "ICL-A", **{"--claimed-usd": "9000"})
    add_claim(seeded, "ICL-B", **{"--claimed-usd": "9000"})
    ok(seeded, "insclaim submit ICL-A --on 2026-03-05")
    ok(seeded, "insclaim submit ICL-B --on 2026-03-05")
    # The policy cannot be voided out from under open claims.
    assert err(seeded, "policy status POL-01 void") == "open_claims"
    first = ok(seeded, "insclaim approve ICL-A --on 2026-03-10", actor="finance.lead")["insclaim"]
    assert first["net_payable_cents"] == 800_000
    assert (
        err(seeded, "insclaim approve ICL-B --on 2026-03-11", actor="finance.lead")
        == "exceeds_cover_limit"
    )
    # A reduced approval that exactly consumes the remaining cover
    # succeeds; the limit is then exhausted to the cent.
    reduced = ok(
        seeded,
        "insclaim approve ICL-B --on 2026-03-11 --approved-usd 3000",
        actor="finance.lead",
    )["insclaim"]
    assert reduced["net_payable_cents"] == 200_000
    policy = ok(seeded, "policy show POL-01 --as-of 2026-03-12")["policy"]
    assert policy["remaining_cents"] == 0
    assert policy["committed_cents"] == policy["cover_limit_cents"]


def test_overdue_actions_and_out_of_cover_claim(seeded: Runner) -> None:
    _storm(seeded)
    ok(seeded, "incident investigate INC-01", actor="safety.lead")
    ok(
        seeded,
        "action add ACT-01 --incident INC-01 --title InspectClamps"
        " --owner tech.a --due-on 2026-03-10",
    )
    ok(
        seeded,
        "action add ACT-02 --incident INC-01 --title TorqueAudit"
        " --owner tech.b --due-on 2026-03-05",
    )
    # Overdue actions list worst-first with exact ages.
    overdue = ok(seeded, "action overdue --as-of 2026-03-12")["overdue"]
    assert [action["code"] for action in overdue["actions"]] == ["ACT-02", "ACT-01"]
    assert overdue["actions"][0]["days_overdue"] == 7
    assert overdue["actions"][1]["days_overdue"] == 2
    # A claim submitted outside the cover window refuses, and the
    # refusal leaves it a draft that can still be withdrawn.
    add_claim(seeded, "ICL-LATE")
    assert err(seeded, "insclaim submit ICL-LATE --on 2027-01-01") == "outside_cover"
    assert ok(seeded, "insclaim show ICL-LATE")["insclaim"]["status"] == "draft"
    ok(seeded, "insclaim withdraw ICL-LATE")
    # Withdrawing frees the policy to void once no claim is open.
    assert ok(seeded, "policy status POL-01 void")["policy"]["status"] == "void"
