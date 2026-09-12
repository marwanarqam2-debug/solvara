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

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.report_rows import share_checker
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day

from solvara.dri_shafts_records import (
    FEED_KINDS as FEED_KINDS,
    SHAFT_STATUSES as SHAFT_STATUSES,
    SHAFT_TRANSITIONS as SHAFT_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    MAX_TEMP_MILLI_C as MAX_TEMP_MILLI_C,
    MIN_H2_FRACTION_BP as MIN_H2_FRACTION_BP,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    shaft_row as shaft_row,
    require_range as require_range,
    temp_ceiling_milli_c as temp_ceiling_milli_c,
    h2_window_bp as h2_window_bp,
    capacity_tonnes_day as capacity_tonnes_day,
    shaft_totals as shaft_totals,
    present_shaft as present_shaft,
)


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


require_open_shaft = entity.status_guard(
    shaft_row, "reduction shaft", forbidden={"retired": ("dri_shaft_retired", "is retired")}
)
require_active_shaft = entity.status_guard(
    shaft_row,
    "reduction shaft",
    forbidden={"retired": ("dri_shaft_retired", "is retired")},
    required=("active", "dri_shaft_not_active", "; a quality lot needs an active shaft"),
)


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


active_share_bp = share_checker("status", "active")
