"""Green hydrogen export terminals: the export envelope itself.

A terminal fixes what every tank, loading and check is judged
against: the site and berth it loads at, the carrier product
(liquid hydrogen, ammonia or a liquid organic carrier), design
throughput, the annual export cap the permit allows, conversion
capacity (liquefaction or synthesis), design storage and the
daily boil-off limit. The annual cap may not promise more than
design throughput could load in a full year, conversion may not
be sized beyond twice throughput, and design storage must hold
at least a day of throughput. Approval is second-person and
needs a berth reference, a live tank farm whose usable capacity
(after heel) holds at least a week of design throughput -- less
than that cannot ride out a missed vessel -- and conversion
capacity covering at least four fifths of throughput, so the
terminal is not a berth waiting on product it cannot make.
Going operating needs an operating tank; retiring needs every
tank stood down and no unverified loading or check left open.
Usable storage, storage days and verified export against the
annual cap are derived from tank and loading rows, never typed.
Distinct from hydrogen production and the pipeline network
registers, which never load a vessel.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_positive

TERMINAL_STATUSES = ("draft", "approved", "operating", "suspended", "retired")
TERMINAL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "retired"),
    "approved": ("operating", "retired"),
    "operating": ("suspended", "retired"),
    "suspended": ("operating", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "approved", "operating", "suspended")
PRODUCTS = ("liquid_hydrogen", "ammonia", "lohc")
DAYS_PER_YEAR = 365
MIN_STORAGE_DAYS = 7
MIN_CONVERSION_COVER_BP = 8000
MAX_BOILOFF_LIMIT_BP = 500

_SELECT = (
    "SELECT hxt_terminals.*, sites.code AS site_code,"
    " sites.status AS site_status FROM hxt_terminals"
    " JOIN sites ON sites.id = hxt_terminals.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "status",
    "product",
    "berth_ref",
    "design_throughput_g_day",
    entity.tonnes_field("design_throughput_tonnes_day", "design_throughput_g_day"),
    "annual_export_cap_g",
    entity.tonnes_field("annual_export_cap_tonnes", "annual_export_cap_g"),
    "conversion_capacity_g_day",
    entity.tonnes_field("conversion_capacity_tonnes_day", "conversion_capacity_g_day"),
    "storage_capacity_g",
    entity.tonnes_field("storage_capacity_tonnes", "storage_capacity_g"),
    "boiloff_limit_bp",
    entity.bp_field("boiloff_limit_percent", "boiloff_limit_bp"),
    "starts_on",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
terminal_row = entity.row_lookup(
    _SELECT, "hxt_terminals", "hydrogen export terminal", "hxt_terminal_not_found"
)


def tank_totals(store: Store, terminal_id: object) -> Row:
    """Tank counts and usable capacity from live rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " COALESCE(SUM(status <> 'void'), 0) AS tanks,"
            " COALESCE(SUM(status = 'operating'), 0)"
            "   AS operating_tanks,"
            " COALESCE(SUM(status = 'maintenance'), 0)"
            "   AS maintenance_tanks,"
            " COALESCE(SUM(CASE WHEN status NOT IN ('void','retired')"
            "   THEN capacity_g END), 0) AS tank_capacity_g,"
            " COALESCE(SUM(CASE WHEN status NOT IN ('void','retired')"
            "   THEN capacity_g - heel_g END), 0) AS usable_g,"
            " COALESCE(SUM(CASE WHEN status = 'operating'"
            "   THEN capacity_g - heel_g END), 0) AS operating_usable_g"
            " FROM hxt_tanks WHERE terminal_id = ?",
            (terminal_id,),
        )
    )


def present_terminal(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    tanks = tank_totals(store, row["id"])
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM hxt_loadings WHERE terminal_id = ?"
            "   AND status = 'verified') AS verified_loadings,"
            " (SELECT COUNT(*) FROM hxt_loadings WHERE terminal_id = ?"
            "   AND status = 'recorded') AS unverified_loadings,"
            " (SELECT COALESCE(SUM(loaded_g), 0) FROM hxt_loadings"
            "   WHERE terminal_id = ? AND status = 'verified')"
            "   AS verified_loaded_g,"
            " (SELECT COALESCE(SUM(boiloff_g), 0) FROM hxt_loadings"
            "   WHERE terminal_id = ? AND status = 'verified')"
            "   AS verified_boiloff_g,"
            " (SELECT COUNT(*) FROM hxt_checks WHERE terminal_id = ?"
            "   AND status = 'recorded') AS unverified_checks,"
            " (SELECT COUNT(*) FROM hxt_checks WHERE terminal_id = ?"
            "   AND status = 'verified' AND result = 'fail')"
            "   AS failed_checks",
            (row["id"],) * 6,
        )
    )
    presented.update(
        entity.int_totals(
            tanks,
            "tanks",
            "operating_tanks",
            "maintenance_tanks",
            "tank_capacity_g",
            "usable_g",
            "operating_usable_g",
        )
    )
    presented.update(
        entity.int_totals(
            counts,
            "verified_loadings",
            "unverified_loadings",
            "verified_loaded_g",
            "verified_boiloff_g",
            "unverified_checks",
            "failed_checks",
        )
    )
    throughput = int(row["design_throughput_g_day"])
    usable = int(tanks["usable_g"])
    loaded = int(counts["verified_loaded_g"])
    boiloff = int(counts["verified_boiloff_g"])
    presented["storage_days_milli"] = usable * 1000 // throughput
    presented["design_storage_days_milli"] = int(row["storage_capacity_g"]) * 1000 // throughput
    presented["tank_cover_bp"] = ratio_bp(
        int(tanks["tank_capacity_g"]), int(row["storage_capacity_g"])
    )
    presented["conversion_cover_bp"] = ratio_bp(int(row["conversion_capacity_g_day"]), throughput)
    presented["cap_utilisation_bp"] = ratio_bp(loaded, int(row["annual_export_cap_g"]))
    presented["cap_headroom_g"] = int(row["annual_export_cap_g"]) - loaded
    presented["boiloff_share_bp"] = ratio_bp(boiloff, loaded + boiloff)
    return presented


get_terminal = entity.derived_presenter(terminal_row, present_terminal)
list_terminals = entity.presenting_lister(
    "list_terminals",
    _SELECT,
    _SPEC,
    "hxt_terminals.starts_on, hxt_terminals.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "hxt_terminals.status", validate.choice_filter(TERMINAL_STATUSES, "status")),
        ("product", "hxt_terminals.product", validate.choice_filter(PRODUCTS, "product")),
    ),
    get_terminal,
)


def require_open_terminal(store: Store, code: str) -> Row:
    """Terminal row for a child record; retired terminals take none."""
    row = terminal_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"hydrogen export terminal {code} is {row['status']}",
            code="hxt_terminal_closed",
        )
    return row


def add_terminal(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    product: str,
    design_throughput_g_day: int,
    annual_export_cap_g: int,
    conversion_capacity_g_day: int,
    storage_capacity_g: int,
    boiloff_limit_bp: int,
    starts_on: str,
    berth_ref: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    product = validate.require_choice(product, PRODUCTS, "product")
    require_positive(design_throughput_g_day, "design_throughput")
    require_positive(annual_export_cap_g, "annual_export_cap")
    if annual_export_cap_g > design_throughput_g_day * DAYS_PER_YEAR:
        raise errors.ValidationError(
            "annual export cap exceeds what design throughput" " could load in a full year",
            code="hxt_cap_above_throughput",
        )
    require_positive(conversion_capacity_g_day, "conversion_capacity")
    if conversion_capacity_g_day > design_throughput_g_day * 2:
        raise errors.ValidationError(
            "conversion capacity is sized beyond twice design throughput",
            code="hxt_conversion_oversized",
        )
    require_positive(storage_capacity_g, "storage_capacity")
    if storage_capacity_g < design_throughput_g_day:
        raise errors.ValidationError(
            "design storage holds less than a day of design throughput",
            code="hxt_storage_below_a_day",
        )
    if not 1 <= boiloff_limit_bp <= MAX_BOILOFF_LIMIT_BP:
        raise errors.ValidationError(
            "boil-off limit must be between 0% and 5% per day",
            code="hxt_boiloff_limit_out_of_range",
        )
    starts = parse_day(starts_on, "starts_on").isoformat()
    berth_ref = validate.optional_text(berth_ref, "berth_ref", max_len=80)
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="hxt_terminals",
            label="hydrogen export terminal",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "status": "draft",
                "product": product,
                "berth_ref": berth_ref,
                "design_throughput_g_day": design_throughput_g_day,
                "annual_export_cap_g": annual_export_cap_g,
                "conversion_capacity_g_day": conversion_capacity_g_day,
                "storage_capacity_g": storage_capacity_g,
                "boiloff_limit_bp": boiloff_limit_bp,
                "starts_on": starts,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="hxtterm.add",
            entity="hxt_terminal",
            detail=f"{site_code} {product} throughput {design_throughput_g_day}g/day",
            present_row=lambda s, c: get_terminal(s, c),
        )


def _approval_guard(store: Store, row: Row) -> None:
    if not str(row["berth_ref"]).strip():
        raise errors.ConflictError(
            f"hydrogen export terminal {row['code']} has no berth_ref",
            code="hxt_berth_ref_missing",
        )
    tanks = tank_totals(store, row["id"])
    throughput = int(row["design_throughput_g_day"])
    if not int(tanks["tanks"]) or int(tanks["usable_g"]) < throughput * MIN_STORAGE_DAYS:
        raise errors.ConflictError(
            f"hydrogen export terminal {row['code']} usable tank"
            f" capacity {tanks['usable_g']}g holds less than"
            f" {MIN_STORAGE_DAYS} days of design throughput",
            code="hxt_storage_too_small",
        )
    cover_bp = ratio_bp(int(row["conversion_capacity_g_day"]), throughput)
    if cover_bp is None or cover_bp < MIN_CONVERSION_COVER_BP:
        raise errors.ConflictError(
            "conversion capacity covers less than four fifths of"
            " design throughput; the berth would wait on product",
            code="hxt_conversion_too_small",
        )


def _retire_guard(store: Store, row: Row) -> None:
    blockers = (
        (
            "SELECT code FROM hxt_tanks WHERE terminal_id = ?"
            " AND status IN ('operating','maintenance')"
            " ORDER BY code LIMIT 1",
            "tank still operating",
            "hxt_tanks_operating",
        ),
        (
            "SELECT code FROM hxt_loadings WHERE terminal_id = ?"
            " AND status = 'recorded' ORDER BY code LIMIT 1",
            "unverified loading",
            "hxt_loadings_unverified",
        ),
        (
            "SELECT code FROM hxt_checks WHERE terminal_id = ?"
            " AND status = 'recorded' ORDER BY code LIMIT 1",
            "unverified check",
            "hxt_checks_unverified",
        ),
    )
    for sql, label, error_code in blockers:
        found = store.fetch_one(sql, (row["id"],))
        if found is not None:
            raise errors.ConflictError(
                f"hydrogen export terminal {row['code']} still has" f" {label} {found['code']}",
                code=error_code,
            )


def set_terminal_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, TERMINAL_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = terminal_row(store, code)
        entity.check_transition(
            "hydrogen export terminal", code, str(row["status"]), target, TERMINAL_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.second_person(
                row,
                "created_by",
                actor,
                "hydrogen export terminal",
                code,
                "drafted",
                "approve it",
            )
            _approval_guard(store, row)
            extra = {"approved_by": actor, "approved_on": day}
        if target == "operating":
            if row["site_status"] == "decommissioned":
                raise errors.ConflictError(
                    f"site {row['site_code']} is decommissioned", code="site_closed"
                )
            if not int(tank_totals(store, row["id"])["operating_tanks"]):
                raise errors.ConflictError(
                    f"hydrogen export terminal {code} has no operating tank",
                    code="hxt_no_operating_tank",
                )
        if target == "retired":
            entity.second_person(
                row,
                "created_by",
                actor,
                "hydrogen export terminal",
                code,
                "drafted",
                "retire it",
            )
            if day < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes starts_on {row['starts_on']}",
                    code="hxt_retired_before_start",
                )
            _retire_guard(store, row)
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="hxt_terminals",
            label="hydrogen export terminal",
            row=row,
            target=target,
            transitions=TERMINAL_TRANSITIONS,
            audit_action="hxtterm.status",
            entity="hxt_terminal",
            extra=extra,
        )
        return get_terminal(store, code)
