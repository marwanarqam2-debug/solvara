"""Solar thermal district plants: the scheme envelope itself.

A plant fixes what every collector, day record and check is
judged against: the site and the district network it feeds, the
design supply/return temperature regime (supply at least 10 C
above return, so the loop can actually move heat), peak and
annual heat demand, the target solar fraction, the seasonal
storage medium and capacity, and the backup boiler capacity.
Annual demand may not promise more heat than the peak could
carry in a full year. Approval is second-person and needs a
network reference, a live collector field whose nameplate plus
backup covers peak demand, and storage holding at least a
twentieth of the targeted annual solar heat -- a pit or tank
smaller than that is a buffer, not seasonal storage. Going
operating needs an operating collector; retiring needs every
collector stood down and no unverified day or check left open.
Field totals and the achieved solar fraction are derived from
collector and verified day rows, never typed. Distinct from
the generic district-heat register, which models the network
and its customers but not the solar field feeding it.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative, require_positive

PLANT_STATUSES = ("draft", "approved", "operating", "suspended", "retired")
PLANT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "retired"),
    "approved": ("operating", "retired"),
    "operating": ("suspended", "retired"),
    "suspended": ("operating", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "approved", "operating", "suspended")
STORAGE_MEDIA = ("pit", "tank", "borehole", "phase_change")
HOURS_PER_YEAR = 8760
MIN_SUPPLY_DELTA_TENTHS = 100
MAX_TARGET_SOLAR_BP = 9500

_SELECT = (
    "SELECT sdt_plants.*, sites.code AS site_code,"
    " sites.status AS site_status FROM sdt_plants"
    " JOIN sites ON sites.id = sdt_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "status",
    "network_ref",
    "design_supply_tenths_c",
    entity.tenths_field("design_supply_c", "design_supply_tenths_c"),
    "design_return_tenths_c",
    entity.tenths_field("design_return_c", "design_return_tenths_c"),
    "peak_demand_w",
    entity.kw_field("peak_demand_kw", "peak_demand_w"),
    "annual_demand_wh",
    entity.kwh_field("annual_demand_kwh", "annual_demand_wh"),
    "target_solar_fraction_bp",
    entity.bp_field("target_solar_fraction_percent", "target_solar_fraction_bp"),
    "storage_medium",
    "storage_capacity_wh",
    entity.kwh_field("storage_capacity_kwh", "storage_capacity_wh"),
    "backup_capacity_w",
    entity.kw_field("backup_capacity_kw", "backup_capacity_w"),
    "starts_on",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
plant_row = entity.row_lookup(
    _SELECT, "sdt_plants", "solar thermal district plant", "sdt_plant_not_found"
)


def field_totals(store: Store, plant_id: object) -> Row:
    """Collector counts, aperture and rating from live rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " COALESCE(SUM(status <> 'void'), 0) AS collectors,"
            " COALESCE(SUM(status = 'operating'), 0)"
            "   AS operating_collectors,"
            " COALESCE(SUM(status = 'maintenance'), 0)"
            "   AS maintenance_collectors,"
            " COALESCE(SUM(CASE WHEN status NOT IN ('void','retired')"
            "   THEN aperture_milli_m2 END), 0) AS aperture_milli_m2,"
            " COALESCE(SUM(CASE WHEN status NOT IN ('void','retired')"
            "   THEN rated_w END), 0) AS collector_rated_w,"
            " COALESCE(SUM(CASE WHEN status = 'operating'"
            "   THEN rated_w END), 0) AS operating_rated_w"
            " FROM sdt_collectors WHERE plant_id = ?",
            (plant_id,),
        )
    )


def present_plant(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    field = field_totals(store, row["id"])
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM sdt_days WHERE plant_id = ?"
            "   AND status = 'verified') AS verified_days,"
            " (SELECT COUNT(*) FROM sdt_days WHERE plant_id = ?"
            "   AND status = 'recorded') AS unverified_days,"
            " (SELECT COALESCE(SUM(solar_heat_wh), 0) FROM sdt_days"
            "   WHERE plant_id = ? AND status = 'verified')"
            "   AS verified_solar_wh,"
            " (SELECT COALESCE(SUM(backup_heat_wh), 0) FROM sdt_days"
            "   WHERE plant_id = ? AND status = 'verified')"
            "   AS verified_backup_wh,"
            " (SELECT COALESCE(SUM(delivered_wh), 0) FROM sdt_days"
            "   WHERE plant_id = ? AND status = 'verified')"
            "   AS verified_delivered_wh,"
            " (SELECT COUNT(*) FROM sdt_checks WHERE plant_id = ?"
            "   AND status = 'recorded') AS unverified_checks,"
            " (SELECT COUNT(*) FROM sdt_checks WHERE plant_id = ?"
            "   AND status = 'verified' AND result = 'fail')"
            "   AS failed_checks",
            (row["id"],) * 7,
        )
    )
    presented.update(
        entity.int_totals(
            field,
            "collectors",
            "operating_collectors",
            "maintenance_collectors",
            "aperture_milli_m2",
            "collector_rated_w",
            "operating_rated_w",
        )
    )
    presented.update(
        entity.int_totals(
            counts,
            "verified_days",
            "unverified_days",
            "verified_solar_wh",
            "verified_backup_wh",
            "verified_delivered_wh",
            "unverified_checks",
            "failed_checks",
        )
    )
    peak_w = int(row["peak_demand_w"])
    annual_wh = int(row["annual_demand_wh"])
    target_bp = int(row["target_solar_fraction_bp"])
    solar_wh = int(counts["verified_solar_wh"])
    backup_wh = int(counts["verified_backup_wh"])
    presented["design_delta_tenths_c"] = int(row["design_supply_tenths_c"]) - int(
        row["design_return_tenths_c"]
    )
    presented["target_solar_wh"] = half_up_div(annual_wh * target_bp, 10_000)
    presented["load_factor_bp"] = ratio_bp(annual_wh, peak_w * HOURS_PER_YEAR)
    presented["collector_cover_bp"] = ratio_bp(int(field["collector_rated_w"]), peak_w)
    presented["backup_cover_bp"] = ratio_bp(int(row["backup_capacity_w"]), peak_w)
    presented["storage_hours_at_peak"] = int(row["storage_capacity_wh"]) // peak_w
    presented["achieved_solar_fraction_bp"] = ratio_bp(solar_wh, solar_wh + backup_wh)
    presented["solar_fraction_gap_bp"] = (
        None
        if solar_wh + backup_wh == 0
        else int(presented["achieved_solar_fraction_bp"]) - target_bp
    )
    return presented


get_plant = entity.derived_presenter(plant_row, present_plant)
list_plants = entity.presenting_lister(
    "list_plants",
    _SELECT,
    _SPEC,
    "sdt_plants.starts_on, sdt_plants.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "sdt_plants.status", validate.choice_filter(PLANT_STATUSES, "status")),
        (
            "storage_medium",
            "sdt_plants.storage_medium",
            validate.choice_filter(STORAGE_MEDIA, "storage_medium"),
        ),
    ),
    get_plant,
)


def require_open_plant(store: Store, code: str) -> Row:
    """Plant row for a child record; retired plants take none."""
    row = plant_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"solar thermal district plant {code} is {row['status']}",
            code="sdt_plant_closed",
        )
    return row


def add_plant(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    design_supply_tenths_c: int,
    design_return_tenths_c: int,
    peak_demand_w: int,
    annual_demand_wh: int,
    target_solar_fraction_bp: int,
    storage_medium: str,
    storage_capacity_wh: int,
    backup_capacity_w: int,
    starts_on: str,
    network_ref: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    storage_medium = validate.require_choice(storage_medium, STORAGE_MEDIA, "storage_medium")
    if not 300 <= design_supply_tenths_c <= 1200:
        raise errors.ValidationError(
            "design supply temperature must be between 30 and 120 C",
            code="sdt_supply_temp_out_of_range",
        )
    if not 0 <= design_return_tenths_c <= 900:
        raise errors.ValidationError(
            "design return temperature must be between 0 and 90 C",
            code="sdt_return_temp_out_of_range",
        )
    if design_supply_tenths_c < design_return_tenths_c + MIN_SUPPLY_DELTA_TENTHS:
        raise errors.ValidationError(
            "design supply must sit at least 10 C above design return",
            code="sdt_supply_delta_too_small",
        )
    require_positive(peak_demand_w, "peak_demand")
    require_positive(annual_demand_wh, "annual_demand")
    if annual_demand_wh > peak_demand_w * HOURS_PER_YEAR:
        raise errors.ValidationError(
            "annual demand exceeds what peak demand could carry in a full year",
            code="sdt_annual_above_peak",
        )
    if not 1 <= target_solar_fraction_bp <= MAX_TARGET_SOLAR_BP:
        raise errors.ValidationError(
            "target solar fraction must be between 0% and 95%",
            code="sdt_target_fraction_out_of_range",
        )
    require_positive(storage_capacity_wh, "storage_capacity")
    require_non_negative(backup_capacity_w, "backup_capacity")
    starts = parse_day(starts_on, "starts_on").isoformat()
    network_ref = validate.optional_text(network_ref, "network_ref", max_len=80)
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="sdt_plants",
            label="solar thermal district plant",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "status": "draft",
                "network_ref": network_ref,
                "design_supply_tenths_c": design_supply_tenths_c,
                "design_return_tenths_c": design_return_tenths_c,
                "peak_demand_w": peak_demand_w,
                "annual_demand_wh": annual_demand_wh,
                "target_solar_fraction_bp": target_solar_fraction_bp,
                "storage_medium": storage_medium,
                "storage_capacity_wh": storage_capacity_wh,
                "backup_capacity_w": backup_capacity_w,
                "starts_on": starts,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="sdtplant.add",
            entity="sdt_plant",
            detail=f"{site_code} peak {peak_demand_w}W target {target_solar_fraction_bp}bp",
            present_row=lambda s, c: get_plant(s, c),
        )


def _approval_guard(store: Store, row: Row) -> None:
    if not str(row["network_ref"]).strip():
        raise errors.ConflictError(
            f"solar thermal district plant {row['code']} has no network_ref",
            code="sdt_network_ref_missing",
        )
    field = field_totals(store, row["id"])
    if not int(field["collectors"]) or not int(field["aperture_milli_m2"]):
        raise errors.ConflictError(
            f"solar thermal district plant {row['code']} needs a live"
            " collector field before approval",
            code="sdt_field_incomplete",
        )
    firm_w = int(field["collector_rated_w"]) + int(row["backup_capacity_w"])
    if firm_w < int(row["peak_demand_w"]):
        raise errors.ConflictError(
            f"collector rating plus backup {firm_w}W does not cover"
            f" peak demand {row['peak_demand_w']}W",
            code="sdt_peak_not_covered",
        )
    target_solar_wh = half_up_div(
        int(row["annual_demand_wh"]) * int(row["target_solar_fraction_bp"]), 10_000
    )
    if int(row["storage_capacity_wh"]) * 20 < target_solar_wh:
        raise errors.ConflictError(
            "seasonal storage holds less than a twentieth of the"
            " targeted annual solar heat",
            code="sdt_storage_too_small",
        )


def _retire_guard(store: Store, row: Row) -> None:
    blockers = (
        (
            "SELECT code FROM sdt_collectors WHERE plant_id = ?"
            " AND status IN ('operating','maintenance')"
            " ORDER BY code LIMIT 1",
            "collector still operating",
            "sdt_collectors_operating",
        ),
        (
            "SELECT code FROM sdt_days WHERE plant_id = ?"
            " AND status = 'recorded' ORDER BY code LIMIT 1",
            "unverified day record",
            "sdt_days_unverified",
        ),
        (
            "SELECT code FROM sdt_checks WHERE plant_id = ?"
            " AND status = 'recorded' ORDER BY code LIMIT 1",
            "unverified check",
            "sdt_checks_unverified",
        ),
    )
    for sql, label, error_code in blockers:
        found = store.fetch_one(sql, (row["id"],))
        if found is not None:
            raise errors.ConflictError(
                f"solar thermal district plant {row['code']} still has"
                f" {label} {found['code']}",
                code=error_code,
            )


def set_plant_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, PLANT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = plant_row(store, code)
        entity.check_transition(
            "solar thermal district plant", code, str(row["status"]), target, PLANT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.second_person(
                row,
                "created_by",
                actor,
                "solar thermal district plant",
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
            if not int(field_totals(store, row["id"])["operating_collectors"]):
                raise errors.ConflictError(
                    f"solar thermal district plant {code} has no operating collector",
                    code="sdt_no_operating_collector",
                )
        if target == "retired":
            entity.second_person(
                row,
                "created_by",
                actor,
                "solar thermal district plant",
                code,
                "drafted",
                "retire it",
            )
            if day < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes starts_on {row['starts_on']}",
                    code="sdt_retired_before_start",
                )
            _retire_guard(store, row)
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="sdt_plants",
            label="solar thermal district plant",
            row=row,
            target=target,
            transitions=PLANT_TRANSITIONS,
            audit_action="sdtplant.status",
            entity="sdt_plant",
            extra=extra,
        )
        return get_plant(store, code)
