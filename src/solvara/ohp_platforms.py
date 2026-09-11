"""Offshore hydrogen platforms: where hydrogen is made at sea.

A platform is one offshore structure -- fixed jacket,
semi-submersible, spar or tension-leg -- carrying electrolyser
stacks fed by offshore wind, wind-and-wave or a grid cable,
desalinating seawater on deck and exporting hydrogen. It fixes
water depth, deck electrical capacity, the hydrogen production
rate and export-pressure ceilings it may run at, and the promises
a production run must meet there: minimum LHV efficiency and
minimum hydrogen purity. The envelope is physical, not
aspirational: a jacket does not stand in spar water, a spar does
not carry a jacket's deck load, a floating platform does not
export at fixed-platform pipeline pressure, no platform promises
a hydrogen rate its deck power could not make even at perfect
efficiency, and grid-cable power is not wasted at efficiencies a
curtailed wind farm might accept. One live platform reference
per field per site. Approval and retirement are second-person,
and retirement needs no unverified run or marine check left open
and no approved stack still installed. Child figures are derived
from stack, run and marine-check rows.

Distinct from onshore hydrogen production (``hydrogen_*``), the
hydrogen network (``h2net_*``), marine operations (``marine_*``)
and offshore substations (``oss_*``): this is electrolysis on a
platform, judged on electricity actually converted to exported
hydrogen at promised efficiency and purity.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.report_rows import share_checker
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day

from solvara.ohp_platforms_records import (
    PLATFORM_KINDS as PLATFORM_KINDS,
    FLOATING_KINDS as FLOATING_KINDS,
    POWER_SOURCES as POWER_SOURCES,
    PLATFORM_STATUSES as PLATFORM_STATUSES,
    PLATFORM_TRANSITIONS as PLATFORM_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    MAX_DEPTH_M_MILLI as MAX_DEPTH_M_MILLI,
    MAX_DECK_POWER_MW_MILLI as MAX_DECK_POWER_MW_MILLI,
    MAX_EXPORT_PRESSURE_BAR_MILLI as MAX_EXPORT_PRESSURE_BAR_MILLI,
    MIN_EFFICIENCY_FLOOR_BP as MIN_EFFICIENCY_FLOOR_BP,
    MAX_EFFICIENCY_PROMISE_BP as MAX_EFFICIENCY_PROMISE_BP,
    MIN_PURITY_PROMISE_BP as MIN_PURITY_PROMISE_BP,
    require_range as require_range,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    platform_row as platform_row,
    depth_cap_m_milli as depth_cap_m_milli,
    deck_power_cap_mw_milli as deck_power_cap_mw_milli,
    export_pressure_cap_bar_milli as export_pressure_cap_bar_milli,
    efficiency_floor_bp as efficiency_floor_bp,
    platform_totals as platform_totals,
    present_platform as present_platform,
    get_platform as get_platform,
)

list_platforms = entity.presenting_lister(
    "list_platforms",
    _SELECT,
    _SPEC,
    "ohp_platforms.field_ref, ohp_platforms.platform_ref, ohp_platforms.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "platform_kind",
            "ohp_platforms.platform_kind",
            validate.choice_filter(PLATFORM_KINDS, "platform_kind"),
        ),
        (
            "power_source",
            "ohp_platforms.power_source",
            validate.choice_filter(POWER_SOURCES, "power_source"),
        ),
        (
            "status",
            "ohp_platforms.status",
            validate.choice_filter(PLATFORM_STATUSES, "status"),
        ),
        ("field_ref", "ohp_platforms.field_ref", validate.optional_code),
    ),
    get_platform,
)


def require_open_platform(store: Store, code: str) -> Row:
    """Platform row for child records; retired platforms take none."""
    row = platform_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"offshore hydrogen platform {code} is {row['status']}",
            code="ohp_platform_retired",
        )
    return row


def require_active_platform(store: Store, code: str) -> Row:
    """Platform row for a run; only active platforms produce."""
    row = require_open_platform(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"offshore hydrogen platform {code} is {row['status']};"
            " a production run needs an active platform",
            code="ohp_platform_not_active",
        )
    return row


def add_platform(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    field_ref: str,
    platform_ref: str,
    platform_kind: str,
    power_source: str,
    commissioned_on: str,
    water_depth_m_milli: int,
    deck_power_mw_milli: int,
    max_h2_rate_kg_day_milli: int,
    max_export_pressure_bar_milli: int,
    min_efficiency_bp: int,
    min_purity_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    platform_kind = validate.require_choice(platform_kind, PLATFORM_KINDS, "platform_kind")
    power_source = validate.require_choice(power_source, POWER_SOURCES, "power_source")
    field_ref = validate.require_code(field_ref, "field_ref")
    platform_ref = validate.require_code(platform_ref, "platform_ref")
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    require_range("water_depth_m_milli", water_depth_m_milli, 1_000, 3_000_000)
    require_range("deck_power_mw_milli", deck_power_mw_milli, 1_000, 2_000_000)
    require_range("max_h2_rate_kg_day_milli", max_h2_rate_kg_day_milli, 1_000, 10**9)
    require_range("max_export_pressure_bar_milli", max_export_pressure_bar_milli, 1_000, 500_000)
    require_range("min_efficiency_bp", min_efficiency_bp, 1_000, 10_000)
    require_range("min_purity_bp", min_purity_bp, 9_000, 10_000)
    depth_cap = MAX_DEPTH_M_MILLI[platform_kind]
    if water_depth_m_milli > depth_cap:
        raise errors.ValidationError(
            f"water_depth_m_milli {water_depth_m_milli} exceeds the"
            f" {platform_kind} cap {depth_cap}",
            code="ohp_depth_above_kind",
        )
    deck_cap = MAX_DECK_POWER_MW_MILLI[platform_kind]
    if deck_power_mw_milli > deck_cap:
        raise errors.ValidationError(
            f"deck_power_mw_milli {deck_power_mw_milli} exceeds the"
            f" {platform_kind} cap {deck_cap}",
            code="ohp_deck_power_above_kind",
        )
    pressure_cap = MAX_EXPORT_PRESSURE_BAR_MILLI[platform_kind]
    if max_export_pressure_bar_milli > pressure_cap:
        raise errors.ValidationError(
            f"max_export_pressure_bar_milli {max_export_pressure_bar_milli}"
            f" exceeds the {platform_kind} cap {pressure_cap}",
            code="ohp_export_pressure_above_kind",
        )
    # Even at perfect LHV efficiency the deck could not make the
    # promised rate: 33.33 kWh of hydrogen per kilogram.
    if max_h2_rate_kg_day_milli * 3_333 > deck_power_mw_milli * 2_400_000:
        raise errors.ValidationError(
            f"max_h2_rate_kg_day_milli {max_h2_rate_kg_day_milli} is beyond"
            f" what {deck_power_mw_milli} milli-MW of deck power could make"
            " in a day at perfect efficiency",
            code="ohp_rate_above_deck_power",
        )
    floor = MIN_EFFICIENCY_FLOOR_BP[power_source]
    if min_efficiency_bp < floor:
        raise errors.ValidationError(
            f"min_efficiency_bp {min_efficiency_bp} is below the" f" {power_source} floor {floor}",
            code="ohp_efficiency_floor_too_low",
        )
    if min_efficiency_bp > MAX_EFFICIENCY_PROMISE_BP:
        raise errors.ValidationError(
            f"min_efficiency_bp {min_efficiency_bp} exceeds the credible"
            f" promise ceiling {MAX_EFFICIENCY_PROMISE_BP}",
            code="ohp_efficiency_promise_too_high",
        )
    if min_purity_bp < MIN_PURITY_PROMISE_BP:
        raise errors.ValidationError(
            f"min_purity_bp {min_purity_bp} is below the export-grade"
            f" promise floor {MIN_PURITY_PROMISE_BP}",
            code="ohp_purity_floor_too_low",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM ohp_platforms WHERE site_id = ?"
            " AND field_ref = ? AND platform_ref = ?"
            " AND status <> 'retired'",
            (site["id"], field_ref, platform_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live platform"
                f" {clash['code']} for {field_ref}/{platform_ref}",
                code="ohp_platform_duplicate_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="ohp_platforms",
            label="offshore hydrogen platform",
            values={
                "code": code,
                "site_id": site["id"],
                "field_ref": field_ref,
                "platform_ref": platform_ref,
                "platform_kind": platform_kind,
                "power_source": power_source,
                "status": "draft",
                "commissioned_on": commissioned,
                "water_depth_m_milli": water_depth_m_milli,
                "deck_power_mw_milli": deck_power_mw_milli,
                "max_h2_rate_kg_day_milli": max_h2_rate_kg_day_milli,
                "max_export_pressure_bar_milli": max_export_pressure_bar_milli,
                "min_efficiency_bp": min_efficiency_bp,
                "min_purity_bp": min_purity_bp,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="ohpplatform.add",
            entity="ohp_platform",
            detail=f"{site_code} {platform_kind} {field_ref}/{platform_ref}",
            present_row=lambda s, c: get_platform(s, c),
        )


def set_platform_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, PLATFORM_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = platform_row(store, code)
        entity.check_transition(
            "offshore hydrogen platform",
            code,
            str(row["status"]),
            target,
            PLATFORM_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes commissioned_on {row['commissioned_on']}",
                    code="ohp_platform_activated_before_commissioned",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row,
                    "created_by",
                    actor,
                    "offshore hydrogen platform",
                    code,
                    "registered",
                    "approve it",
                )
                extra = {"approved_by": actor, "approved_on": day}
        if target == "retired":
            entity.second_person(
                row,
                "created_by",
                actor,
                "offshore hydrogen platform",
                code,
                "registered",
                "retire it",
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes commissioned_on {row['commissioned_on']}",
                    code="ohp_platform_retired_before_commissioned",
                )
            entity.require_no_blockers(
                store,
                row,
                "offshore hydrogen platform",
                (
                    (
                        "SELECT code FROM ohp_stacks"
                        " WHERE platform_id = ? AND status = 'approved'"
                        " ORDER BY code LIMIT 1",
                        "approved electrolyser stack",
                        "ohp_platform_stacks_approved",
                    ),
                    (
                        "SELECT code FROM ohp_runs"
                        " WHERE platform_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified production run",
                        "ohp_platform_runs_unverified",
                    ),
                    (
                        "SELECT code FROM ohp_marine_checks"
                        " WHERE platform_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified marine safety check",
                        "ohp_platform_checks_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ohp_platforms",
            label="offshore hydrogen platform",
            row=row,
            target=target,
            transitions=PLATFORM_TRANSITIONS,
            audit_action="ohpplatform.status",
            entity="ohp_platform",
            extra=extra,
        )
        return get_platform(store, code)


active_share_bp = share_checker("status", "active")
