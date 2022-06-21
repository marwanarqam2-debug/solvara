"""Environmental reporting: avoided emissions and certificates.

Exported renewable energy avoids grid emissions at a regional factor
(kg CO2e per MWh, stored in exact milli-units with its source and
valid-from date). The report multiplies metered export — the same
intervals settlements price — by the factor in force at the window
start, states partial metering as partial, and derives whole
renewable-energy certificates (1 per MWh exported) with the
remainder carried explicitly rather than rounded away.
"""

from __future__ import annotations

from datetime import datetime

from solvara import entity, validate
from solvara.errors import ValidationError
from solvara.metering import energy_between
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import format_instant, now_utc, parse_day, require_period
from solvara.units import format_milliunits, half_up_div

_FACTOR_SELECT = "SELECT * FROM emission_factors"
_FACTOR_SPEC: entity.Spec = (
    "code",
    "region",
    ("kg_co2e_per_mwh", lambda r: format_milliunits(int(r["kg_co2e_per_mwh_milli"]))),
    "valid_from",
    "source",
)
factor_row = entity.row_lookup(_FACTOR_SELECT, "emission_factors", "emission factor")


def add_factor(
    store: Store,
    actor: str,
    *,
    code: str,
    region: str,
    kg_per_mwh_milli: int,
    valid_from: str,
    source: str = "",
) -> Payload:
    code = validate.require_code(code)
    region = validate.require_name(region, "region", max_len=80)
    if kg_per_mwh_milli < 0:
        raise ValidationError("emission factor must not be negative", code="negative_value")
    valid = parse_day(valid_from, "valid_from")
    with store.transaction():
        entity.require_unique_code(store, "emission_factors", code, "emission factor")
        store.execute(
            "INSERT INTO emission_factors(code, region, kg_co2e_per_mwh_milli,"
            " valid_from, source, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                code,
                region,
                kg_per_mwh_milli,
                valid.isoformat(),
                validate.optional_text(source, "source", max_len=200),
                format_instant(now_utc()),
            ),
        )
        store.audit(actor, "environment.factor_add", "emission_factor", code, region)
        return entity.present(factor_row(store, code), _FACTOR_SPEC)


list_factors = entity.lister(
    "list_factors",
    _FACTOR_SELECT,
    _FACTOR_SPEC,
    "emission_factors.region, emission_factors.valid_from",
    (("region", "emission_factors.region", validate.name_filter("region")),),
)


def factor_for(store: Store, region: str, on: str) -> Payload:
    """The factor in force for a region on a date (latest valid_from)."""
    day = parse_day(on, "on")
    row = store.fetch_one(
        "SELECT * FROM emission_factors WHERE region = ? AND valid_from <= ?"
        " ORDER BY valid_from DESC, code LIMIT 1",
        (region, day.isoformat()),
    )
    if row is None:
        raise ValidationError(
            f"no emission factor for region {region} on {day}",
            code="factor_missing",
        )
    return entity.present(row, _FACTOR_SPEC) | {
        "kg_co2e_per_mwh_milli": int(row["kg_co2e_per_mwh_milli"])
    }


def _avoided_milli_kg(energy_wh: int, factor_milli: int) -> int:
    """Milli-kg CO2e avoided: Wh * milli-kg/MWh / 1e6, half-up once."""
    return half_up_div(energy_wh * factor_milli, 1_000_000)


def avoided_emissions(
    store: Store,
    *,
    site_code: str,
    region: str,
    start: datetime,
    end: datetime,
    kind: str = "export",
) -> Payload:
    """Avoided CO2e and certificates for one site over a window."""
    require_period(start, end)
    site = get_site_row(store, site_code)
    factor = factor_for(store, region, start.date().isoformat())
    energy = energy_between(store, site_code=site_code, kind=kind, start=start, end=end)
    energy_wh = int(energy["energy_wh"])
    # Wh -> MWh is /1e6; factor is milli-kg per MWh, so milli-kg
    # avoided = Wh * factor_milli / 1e6, rounded half-up once.
    avoided_milli_kg = half_up_div(energy_wh * int(factor["kg_co2e_per_mwh_milli"]), 1_000_000)
    certificates, remainder_wh = divmod(energy_wh, 1_000_000)
    return {
        "site": site["code"],
        "region": region,
        "kind": kind,
        "from": format_instant(start),
        "to": format_instant(end),
        "energy_wh": energy_wh,
        "energy_kwh": energy["energy_kwh"],
        "factor_code": factor["code"],
        "kg_co2e_per_mwh": factor["kg_co2e_per_mwh"],
        "avoided_co2e_kg": format_milliunits(avoided_milli_kg),
        "avoided_co2e_tonnes": format_milliunits(half_up_div(avoided_milli_kg, 1000)),
        "certificates": certificates,
        "certificate_remainder_wh": remainder_wh,
        "partial": bool(energy["partial"]),
    }


def fleet_emissions(
    store: Store, *, region: str, start: datetime, end: datetime, kind: str = "export"
) -> Payload:
    """Avoided emissions across every site, partial sites flagged."""
    require_period(start, end)
    sites = store.fetch_all("SELECT code FROM sites ORDER BY code")
    reports = [
        avoided_emissions(
            store,
            site_code=str(site["code"]),
            region=region,
            start=start,
            end=end,
            kind=kind,
        )
        for site in sites
    ]
    total_wh = sum(int(report["energy_wh"]) for report in reports)
    factor = factor_for(store, region, start.date().isoformat())
    avoided_milli_kg = half_up_div(total_wh * int(factor["kg_co2e_per_mwh_milli"]), 1_000_000)
    return {
        "region": region,
        "kind": kind,
        "from": format_instant(start),
        "to": format_instant(end),
        "sites": reports,
        "energy_wh": total_wh,
        "avoided_co2e_kg": format_milliunits(avoided_milli_kg),
        "certificates": total_wh // 1_000_000,
        "partial": any(bool(report["partial"]) for report in reports),
    }
