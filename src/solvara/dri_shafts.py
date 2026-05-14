"""Reduction shafts: the envelope burden is reduced in.

A reduction shaft is one vertical shaft furnace on one line of a
green-steel plant: iron-ore feed descends against hot reducing
gas that is mostly hydrogen, and direct-reduced iron leaves the
bottom. The shaft fixes its feed kind, daily output capacity,
the temperature ceiling that feed tolerates before it softens
and clusters -- fines stick well below the temperature pellets
take -- the pressure envelope, and the hydrogen-fraction window
of the reducing gas: below the floor reduction stalls, above
the ceiling the gas bill and the embrittlement risk climb for
no metallization gain. One live shaft reference per line per
site, so the same shaft cannot be registered twice and its lots
double-counted. Approval and retirement are second-person, and
retirement needs no unverified lot or safety check left open.
Lot, grade and safety figures are derived from child rows,
never typed; the gas window and temperature headroom are
derived from the envelope.

Distinct from hydrogen production (``hydrogen_*``: electrolysers
and storage making hydrogen as a product) and from e-fuel
synthesis (``efuels_*``): this shaft consumes hydrogen as a
reductant and its product is iron.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

FEED_KINDS = ("pellet", "lump", "fines", "blend")
SHAFT_STATUSES = ("draft", "active", "suspended", "retired")
SHAFT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Highest burden temperature each feed tolerates before softening
# and clustering, milli-degrees C.
MAX_TEMP_MILLI_C = {
    "pellet": 1_050_000,
    "lump": 1_000_000,
    "fines": 950_000,
    "blend": 1_025_000,
}
# A reducing gas below this hydrogen share cannot hold
# metallization; the window floor may not be registered under it.
MIN_H2_FRACTION_BP = 5_000

_SELECT = (
    "SELECT dri_shafts.*, sites.code AS site_code"
    " FROM dri_shafts"
    " JOIN sites ON sites.id = dri_shafts.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "line_ref",
    "shaft_ref",
    "feed_kind",
    "status",
    "commissioned_on",
    "capacity_kg_day",
    "max_temp_milli_c",
    entity.milli_field("max_temp_c", "max_temp_milli_c"),
    "max_pressure_milli_bar",
    entity.milli_field("max_pressure_bar", "max_pressure_milli_bar"),
    "min_h2_fraction_bp",
    "max_h2_fraction_bp",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
shaft_row = entity.row_lookup(_SELECT, "dri_shafts", "reduction shaft", "dri_shaft_not_found")


def require_range(label: str, value: int, low: int, high: int) -> None:
    """Shared numeric bound for the DRI registers."""
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"dri_{label}_out_of_range",
        )


def temp_ceiling_milli_c(feed_kind: str) -> int:
    """Highest burden temperature the feed kind tolerates."""
    return MAX_TEMP_MILLI_C[validate.require_choice(feed_kind, FEED_KINDS, "feed_kind")]


def h2_window_bp(min_h2_fraction_bp: int, max_h2_fraction_bp: int) -> int:
    """Width of the registered hydrogen-fraction window, in bp."""
    return max_h2_fraction_bp - min_h2_fraction_bp


def capacity_tonnes_day(capacity_kg_day: int) -> int:
    """Daily capacity in whole tonnes, for headline reporting."""
    return capacity_kg_day // 1_000


def shaft_totals(store: Store, shaft_id: object) -> Row:
    """Child-record figures derived from lot and safety rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM dri_lots"
            "   WHERE shaft_id = ? AND status <> 'void') AS lots,"
            " (SELECT COUNT(*) FROM dri_lots"
            "   WHERE shaft_id = ? AND status = 'verified')"
            "   AS verified_lots,"
            " (SELECT COUNT(*) FROM dri_lots"
            "   WHERE shaft_id = ? AND status = 'recorded')"
            "   AS unverified_lots,"
            " (SELECT COALESCE(SUM(output_kg), 0) FROM dri_lots"
            "   WHERE shaft_id = ? AND status = 'verified')"
            "   AS verified_output_kg,"
            " (SELECT COALESCE(SUM(output_kg), 0) FROM dri_lots"
            "   WHERE shaft_id = ? AND status = 'verified'"
            "   AND grade IN ('prime', 'standard')) AS prime_output_kg,"
            " (SELECT COALESCE(SUM(output_kg), 0) FROM dri_lots"
            "   WHERE shaft_id = ? AND status = 'verified'"
            "   AND grade = 'reject') AS reject_output_kg,"
            " (SELECT COALESCE(SUM(h2_consumed_nm3), 0)"
            "   FROM dri_lots"
            "   WHERE shaft_id = ? AND status = 'verified')"
            "   AS verified_h2_nm3,"
            " (SELECT COUNT(*) FROM dri_safety_checks"
            "   WHERE shaft_id = ? AND status <> 'void')"
            "   AS safety_checks,"
            " (SELECT COUNT(*) FROM dri_safety_checks"
            "   WHERE shaft_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks,"
            " (SELECT COUNT(*) FROM dri_safety_checks"
            "   WHERE shaft_id = ? AND status = 'recorded')"
            "   AS unverified_checks,"
            " (SELECT MAX(checked_on) FROM dri_safety_checks"
            "   WHERE shaft_id = ? AND status <> 'void')"
            "   AS last_checked_on",
            (shaft_id,) * 11,
        )
    )


def present_shaft(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = shaft_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "lots",
            "verified_lots",
            "unverified_lots",
            "verified_output_kg",
            "prime_output_kg",
            "reject_output_kg",
            "verified_h2_nm3",
            "safety_checks",
            "failed_checks",
            "unverified_checks",
        )
    )
    presented["last_checked_on"] = totals["last_checked_on"]
    presented["h2_window_bp"] = h2_window_bp(
        int(row["min_h2_fraction_bp"]), int(row["max_h2_fraction_bp"])
    )
    presented["temp_headroom_milli_c"] = temp_ceiling_milli_c(str(row["feed_kind"])) - int(
        row["max_temp_milli_c"]
    )
    presented["capacity_tonnes_day"] = capacity_tonnes_day(int(row["capacity_kg_day"]))
    presented["prime_share_bp"] = ratio_bp(
        int(totals["prime_output_kg"]), int(totals["verified_output_kg"])
    )
    presented["reject_bp"] = ratio_bp(
        int(totals["reject_output_kg"]), int(totals["verified_output_kg"])
    )
    output = int(totals["verified_output_kg"])
    presented["specific_h2_milli_nm3_per_kg"] = (
        int(totals["verified_h2_nm3"]) * 1_000 // output if output else None
    )
    return presented


get_shaft = entity.derived_presenter(shaft_row, present_shaft)
list_shafts = entity.presenting_lister(
    "list_shafts",
    _SELECT,
    _SPEC,
    "dri_shafts.line_ref, dri_shafts.shaft_ref, dri_shafts.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "feed_kind",
            "dri_shafts.feed_kind",
            validate.choice_filter(FEED_KINDS, "feed_kind"),
        ),
        (
            "status",
            "dri_shafts.status",
            validate.choice_filter(SHAFT_STATUSES, "status"),
        ),
        ("line_ref", "dri_shafts.line_ref", validate.optional_code),
    ),
    get_shaft,
)


def require_open_shaft(store: Store, code: str) -> Row:
    """Shaft row for child records; retired shafts take none."""
    row = shaft_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"reduction shaft {code} is {row['status']}",
            code="dri_shaft_retired",
        )
    return row


def require_active_shaft(store: Store, code: str) -> Row:
    """Shaft row for a quality lot; only active shafts produce."""
    row = require_open_shaft(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"reduction shaft {code} is {row['status']};" " a quality lot needs an active shaft",
            code="dri_shaft_not_active",
        )
    return row


def add_shaft(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    line_ref: str,
    shaft_ref: str,
    feed_kind: str,
    commissioned_on: str,
    capacity_kg_day: int,
    max_temp_milli_c: int,
    max_pressure_milli_bar: int,
    min_h2_fraction_bp: int,
    max_h2_fraction_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    feed_kind = validate.require_choice(feed_kind, FEED_KINDS, "feed_kind")
    line_ref = validate.require_code(line_ref, "line_ref")
    shaft_ref = validate.require_code(shaft_ref, "shaft_ref")
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    require_range("capacity_kg_day", capacity_kg_day, 1_000, 10_000_000)
    require_range("max_temp_milli_c", max_temp_milli_c, 700_000, 1_200_000)
    require_range("max_pressure_milli_bar", max_pressure_milli_bar, 1_000, 20_000)
    require_range("min_h2_fraction_bp", min_h2_fraction_bp, 0, 10_000)
    require_range("max_h2_fraction_bp", max_h2_fraction_bp, 0, 10_000)
    if min_h2_fraction_bp >= max_h2_fraction_bp:
        raise errors.ValidationError(
            "min_h2_fraction_bp must be below max_h2_fraction_bp",
            code="dri_h2_window_inverted",
        )
    if min_h2_fraction_bp < MIN_H2_FRACTION_BP:
        raise errors.ValidationError(
            f"min_h2_fraction_bp {min_h2_fraction_bp} is below the"
            f" {MIN_H2_FRACTION_BP} bp reduction floor",
            code="dri_h2_fraction_below_floor",
        )
    ceiling = MAX_TEMP_MILLI_C[feed_kind]
    if max_temp_milli_c > ceiling:
        raise errors.ValidationError(
            f"max_temp_milli_c {max_temp_milli_c} exceeds the" f" {feed_kind} ceiling {ceiling}",
            code="dri_temp_above_feed_ceiling",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM dri_shafts WHERE site_id = ?"
            " AND line_ref = ? AND shaft_ref = ?"
            " AND status <> 'retired'",
            (site["id"], line_ref, shaft_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live shaft"
                f" {clash['code']} for {line_ref}/{shaft_ref}",
                code="dri_shaft_duplicate_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="dri_shafts",
            label="reduction shaft",
            values={
                "code": code,
                "site_id": site["id"],
                "line_ref": line_ref,
                "shaft_ref": shaft_ref,
                "feed_kind": feed_kind,
                "status": "draft",
                "commissioned_on": commissioned,
                "capacity_kg_day": capacity_kg_day,
                "max_temp_milli_c": max_temp_milli_c,
                "max_pressure_milli_bar": max_pressure_milli_bar,
                "min_h2_fraction_bp": min_h2_fraction_bp,
                "max_h2_fraction_bp": max_h2_fraction_bp,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="drishaft.add",
            entity="dri_shaft",
            detail=f"{site_code} {feed_kind} {line_ref}/{shaft_ref}",
            present_row=lambda s, c: get_shaft(s, c),
        )


def set_shaft_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SHAFT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = shaft_row(store, code)
        entity.check_transition(
            "reduction shaft",
            code,
            str(row["status"]),
            target,
            SHAFT_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="dri_shaft_activated_before_commissioned",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row,
                    "created_by",
                    actor,
                    "reduction shaft",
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
                "reduction shaft",
                code,
                "registered",
                "retire it",
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="dri_shaft_retired_before_commissioned",
                )
            entity.require_no_blockers(
                store,
                row,
                "reduction shaft",
                (
                    (
                        "SELECT code FROM dri_lots"
                        " WHERE shaft_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified lot",
                        "dri_shaft_lots_unverified",
                    ),
                    (
                        "SELECT code FROM dri_safety_checks"
                        " WHERE shaft_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified safety check",
                        "dri_shaft_checks_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="dri_shafts",
            label="reduction shaft",
            row=row,
            target=target,
            transitions=SHAFT_TRANSITIONS,
            audit_action="drishaft.status",
            entity="dri_shaft",
            extra=extra,
        )
        return get_shaft(store, code)


def active_share_bp(shafts: list[Payload]) -> int | None:
    """Share of listed shafts currently active, in basis points."""
    active = sum(1 for row in shafts if row["status"] == "active")
    return ratio_bp(active, len(shafts))
