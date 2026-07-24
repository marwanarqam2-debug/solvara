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

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

PLATFORM_KINDS = ("fixed_jacket", "semi_submersible", "spar", "tension_leg")
FLOATING_KINDS = ("semi_submersible", "spar", "tension_leg")
POWER_SOURCES = ("offshore_wind", "wind_wave", "grid_cable")
PLATFORM_STATUSES = ("draft", "active", "suspended", "retired")
PLATFORM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Deepest water each kind credibly stands or floats in, milli-m:
# a jacket is a shallow-water structure, a tension-leg platform
# is moored in deep water.
MAX_DEPTH_M_MILLI = {
    "fixed_jacket": 60_000,
    "semi_submersible": 1_000_000,
    "spar": 1_500_000,
    "tension_leg": 2_000_000,
}
# Largest deck electrical load each kind credibly carries,
# milli-MW (numerically kW): deck weight and stability, not
# ambition, set the electrolyser hall size.
MAX_DECK_POWER_MW_MILLI = {
    "fixed_jacket": 500_000,
    "semi_submersible": 200_000,
    "spar": 100_000,
    "tension_leg": 300_000,
}
# Highest export pressure each kind credibly holds, milli-bar:
# only a fixed platform feeds a high-pressure pipeline directly;
# floaters load a shuttle or a flexible riser.
MAX_EXPORT_PRESSURE_BAR_MILLI = {
    "fixed_jacket": 200_000,
    "semi_submersible": 100_000,
    "spar": 100_000,
    "tension_leg": 150_000,
}
# Efficiency floor a platform must promise per power source, bp
# LHV: curtailed wind may run a tired stack, grid power may not.
MIN_EFFICIENCY_FLOOR_BP = {
    "offshore_wind": 6_000,
    "wind_wave": 5_800,
    "grid_cable": 6_500,
}
# Credible promise bounds: efficiency above 85% LHV is not
# electrolysis, and export hydrogen below 99% purity is not
# export grade.
MAX_EFFICIENCY_PROMISE_BP = 8_500
MIN_PURITY_PROMISE_BP = 9_900

require_range = validate.range_checker("ohp")

_SELECT = (
    "SELECT ohp_platforms.*, sites.code AS site_code"
    " FROM ohp_platforms"
    " JOIN sites ON sites.id = ohp_platforms.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "field_ref",
    "platform_ref",
    "platform_kind",
    "power_source",
    "status",
    "commissioned_on",
    "water_depth_m_milli",
    "deck_power_mw_milli",
    "max_h2_rate_kg_day_milli",
    "max_export_pressure_bar_milli",
    "min_efficiency_bp",
    "min_purity_bp",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
platform_row = entity.row_lookup(
    _SELECT, "ohp_platforms", "offshore hydrogen platform", "ohp_platform_not_found"
)


def depth_cap_m_milli(platform_kind: str) -> int:
    """Deepest water the platform kind credibly works in."""
    return MAX_DEPTH_M_MILLI[
        validate.require_choice(platform_kind, PLATFORM_KINDS, "platform_kind")
    ]


def deck_power_cap_mw_milli(platform_kind: str) -> int:
    """Largest deck electrical load the platform kind carries."""
    return MAX_DECK_POWER_MW_MILLI[
        validate.require_choice(platform_kind, PLATFORM_KINDS, "platform_kind")
    ]


def export_pressure_cap_bar_milli(platform_kind: str) -> int:
    """Highest export pressure the platform kind credibly holds."""
    return MAX_EXPORT_PRESSURE_BAR_MILLI[
        validate.require_choice(platform_kind, PLATFORM_KINDS, "platform_kind")
    ]


def efficiency_floor_bp(power_source: str) -> int:
    """Efficiency promise floor for the platform's power source."""
    return MIN_EFFICIENCY_FLOOR_BP[
        validate.require_choice(power_source, POWER_SOURCES, "power_source")
    ]


def platform_totals(store: Store, platform_id: object) -> Row:
    """Child-record figures derived from stack, run, check rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ohp_stacks"
            "   WHERE platform_id = ? AND status = 'approved')"
            "   AS approved_stacks,"
            " (SELECT COUNT(*) FROM ohp_stacks"
            "   WHERE platform_id = ? AND status <> 'rejected')"
            "   AS stacks,"
            " (SELECT COUNT(*) FROM ohp_runs"
            "   WHERE platform_id = ? AND status <> 'void')"
            "   AS runs,"
            " (SELECT COUNT(*) FROM ohp_runs"
            "   WHERE platform_id = ? AND status = 'verified')"
            "   AS verified_runs,"
            " (SELECT COUNT(*) FROM ohp_runs"
            "   WHERE platform_id = ? AND status = 'recorded')"
            "   AS unverified_runs,"
            " (SELECT COALESCE(SUM(h2_produced_kg_milli), 0)"
            "   FROM ohp_runs"
            "   WHERE platform_id = ? AND status = 'verified')"
            "   AS verified_h2_kg_milli,"
            " (SELECT COALESCE(SUM(h2_exported_kg_milli), 0)"
            "   FROM ohp_runs"
            "   WHERE platform_id = ? AND status = 'verified')"
            "   AS verified_exported_kg_milli,"
            " (SELECT COUNT(*) FROM ohp_runs"
            "   WHERE platform_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_runs,"
            " (SELECT MAX(produced_on) FROM ohp_runs"
            "   WHERE platform_id = ? AND status <> 'void')"
            "   AS last_run_on,"
            " (SELECT COUNT(*) FROM ohp_marine_checks"
            "   WHERE platform_id = ? AND status <> 'void')"
            "   AS marine_checks,"
            " (SELECT COUNT(*) FROM ohp_marine_checks"
            "   WHERE platform_id = ? AND status = 'recorded')"
            "   AS unverified_checks,"
            " (SELECT COUNT(*) FROM ohp_marine_checks"
            "   WHERE platform_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks",
            (platform_id,) * 12,
        )
    )


def present_platform(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = platform_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "approved_stacks",
            "stacks",
            "runs",
            "verified_runs",
            "unverified_runs",
            "verified_h2_kg_milli",
            "verified_exported_kg_milli",
            "failed_runs",
            "marine_checks",
            "unverified_checks",
            "failed_checks",
        )
    )
    presented["last_run_on"] = totals["last_run_on"]
    presented["unverified_count"] = int(totals["unverified_runs"]) + int(
        totals["unverified_checks"]
    )
    return presented


get_platform = entity.derived_presenter(platform_row, present_platform)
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


def active_share_bp(platforms: list[Payload]) -> int | None:
    """Share of listed platforms currently active, in bp."""
    active = sum(1 for row in platforms if row["status"] == "active")
    return ratio_bp(active, len(platforms))
