"""Contactor report: one batched DAC plant scan.

The report is one scan as of a date over every contactor
(optionally one sorbent kind): regeneration cycles and verified
carbon dioxide released with mean recovery and specific energy,
purity assays with the latest grade, ageing assays with the
latest retention and health, and the age of the latest record
of each kind. An active contactor is a concern (exit 1 through
the CLI) when a regeneration or purity assay has failed, any
record sits unverified, no regeneration is on record or the
last one is older than the cycle cadence, purity or ageing
evidence is missing or stale, mean recovery is below the plant
floor once enough cycles are verified to judge, or the latest
ageing sample grades watch or replace. Draft, suspended and
retired contactors report without concerns: they are not
capturing, so their state is information, not an alarm. Child
rows are fetched in three grouped scans keyed by contactor, not
a query per contactor.
"""

from __future__ import annotations

from datetime import date

from solvara import dac_contactors as contactors
from solvara import errors, validate
from solvara.dac_regenerations import specific_energy_milli_kwh_kg
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import date_or_today, parse_day
from solvara.units import half_up_div, ratio_bp

REGEN_CADENCE_DAYS = 7
PURITY_CADENCE_DAYS = 30
AGEING_CADENCE_DAYS = 90
MIN_MEAN_RECOVERY_BP = 8_500
MIN_CYCLES_TO_JUDGE = 3


def _by_contactor(rows: list[Row]) -> dict[int, list[Row]]:
    grouped: dict[int, list[Row]] = {}
    for row in rows:
        grouped.setdefault(int(row["contactor_id"]), []).append(row)
    return grouped


def _age_days(day: date, latest: object) -> int | None:
    if not latest:
        return None
    return (day - parse_day(str(latest), "sampled_on")).days


def contactor_report(
    store: Store,
    *,
    sorbent_kind: str | None = None,
    as_of: str | None = None,
) -> Payload:
    chosen = validate.optional_choice(sorbent_kind, contactors.SORBENT_KINDS, "sorbent_kind")
    day = date_or_today(as_of, "as_of")
    rows = store.fetch_all(
        "SELECT dac_contactors.*, sites.code AS site_code"
        " FROM dac_contactors"
        " JOIN sites ON sites.id = dac_contactors.site_id"
        " WHERE (? IS NULL OR dac_contactors.sorbent_kind = ?)"
        " ORDER BY dac_contactors.code",
        (chosen, chosen),
    )
    cycles = _by_contactor(
        store.fetch_all(
            "SELECT * FROM dac_regenerations WHERE status <> 'void'"
            " ORDER BY regenerated_on, code"
        )
    )
    purity = _by_contactor(
        store.fetch_all(
            "SELECT * FROM dac_purity_assays WHERE status <> 'void'" " ORDER BY sampled_on, code"
        )
    )
    ageing = _by_contactor(
        store.fetch_all(
            "SELECT * FROM dac_ageing_assays WHERE status <> 'void'" " ORDER BY sampled_on, code"
        )
    )
    presented: list[Payload] = []
    for row in rows:
        contactor_id = int(row["id"])
        own_cycles = cycles.get(contactor_id, [])
        own_purity = purity.get(contactor_id, [])
        own_ageing = ageing.get(contactor_id, [])
        verified = [c for c in own_cycles if c["status"] == "verified"]
        released = sum(int(c["released_co2_kg_milli"]) for c in verified)
        adsorbed = sum(int(c["adsorbed_co2_kg_milli"]) for c in verified)
        energy = sum(int(c["energy_kwh_milli"]) for c in verified)
        mean_recovery = ratio_bp(released, adsorbed)
        unverified = sum(
            1 for child in (*own_cycles, *own_purity, *own_ageing) if child["status"] == "recorded"
        )
        failed_cycles = sum(1 for c in own_cycles if c["result"] == "fail")
        failed_purity = sum(1 for p in own_purity if p["result"] == "fail")
        last_cycle = own_cycles[-1]["regenerated_on"] if own_cycles else None
        last_purity = own_purity[-1] if own_purity else None
        last_ageing = own_ageing[-1] if own_ageing else None
        cycle_age = _age_days(day, last_cycle)
        purity_age = _age_days(day, last_purity["sampled_on"] if last_purity else None)
        ageing_age = _age_days(day, last_ageing["sampled_on"] if last_ageing else None)
        reasons: list[str] = []
        if row["status"] == "active":
            if failed_cycles:
                reasons.append("regeneration_failed")
            if failed_purity:
                reasons.append("purity_failed")
            if unverified:
                reasons.append("unverified_record")
            if last_cycle is None:
                reasons.append("no_regeneration")
            elif cycle_age is not None and cycle_age > REGEN_CADENCE_DAYS:
                reasons.append("regeneration_stale")
            if last_purity is None:
                reasons.append("no_purity_assay")
            elif purity_age is not None and purity_age > PURITY_CADENCE_DAYS:
                reasons.append("purity_stale")
            if last_ageing is None:
                reasons.append("no_ageing_assay")
            elif ageing_age is not None and ageing_age > AGEING_CADENCE_DAYS:
                reasons.append("ageing_stale")
            if (
                len(verified) >= MIN_CYCLES_TO_JUDGE
                and mean_recovery is not None
                and mean_recovery < MIN_MEAN_RECOVERY_BP
            ):
                reasons.append("recovery_low")
            if last_ageing is not None and last_ageing["health"] != "healthy":
                reasons.append(f"sorbent_{last_ageing['health']}")
        presented.append(
            {
                "contactor": row["code"],
                "site": row["site_code"],
                "train_ref": row["train_ref"],
                "contactor_ref": row["contactor_ref"],
                "sorbent_kind": row["sorbent_kind"],
                "regen_mode": row["regen_mode"],
                "status": row["status"],
                "regenerations": len(own_cycles),
                "verified_regenerations": len(verified),
                "failed_regenerations": failed_cycles,
                "verified_co2_kg_milli": released,
                "mean_recovery_bp": mean_recovery,
                "specific_energy_milli_kwh_kg": specific_energy_milli_kwh_kg(energy, released),
                "last_regenerated_on": last_cycle,
                "regeneration_age_days": cycle_age,
                "purity_assays": len(own_purity),
                "failed_purity": failed_purity,
                "latest_purity_grade": last_purity["grade"] if last_purity else None,
                "latest_co2_bp": int(last_purity["co2_bp"]) if last_purity else None,
                "purity_age_days": purity_age,
                "ageing_assays": len(own_ageing),
                "latest_retention_bp": (int(last_ageing["retention_bp"]) if last_ageing else None),
                "latest_health": last_ageing["health"] if last_ageing else None,
                "ageing_age_days": ageing_age,
                "unverified_count": unverified,
                "concern": bool(reasons),
                "concerns": reasons,
            }
        )
    active = [row for row in presented if row["status"] == "active"]
    concerns = [row for row in presented if row["concern"]]
    total_released = sum(int(row["verified_co2_kg_milli"]) for row in presented)
    return {
        "as_of": day.isoformat(),
        "sorbent_kind": chosen,
        "contactor_count": len(presented),
        "active_count": len(active),
        "active_bp": ratio_bp(len(active), len(presented)),
        "concern_count": len(concerns),
        "has_dac_concern": bool(concerns),
        "regeneration_count": sum(int(row["regenerations"]) for row in presented),
        "verified_co2_kg_milli": total_released,
        "verified_co2_kg": half_up_div(total_released, 1_000),
        "failed_regeneration_count": sum(int(row["failed_regenerations"]) for row in presented),
        "failed_purity_count": sum(int(row["failed_purity"]) for row in presented),
        "unverified_count": sum(int(row["unverified_count"]) for row in presented),
        "contactors": presented,
    }


def require_report_sorbent_kind(sorbent_kind: str | None) -> str | None:
    """Validate a report sorbent filter outside a store scan."""
    chosen = validate.optional_choice(sorbent_kind, contactors.SORBENT_KINDS, "sorbent_kind")
    if sorbent_kind is not None and chosen is None:  # pragma: no cover
        raise errors.ValidationError("sorbent_kind is invalid", code="dac_sorbent_kind_invalid")
    return chosen
