"""Bunkering terminals: where corridor vessels take green fuel.

A terminal is one bunkering point at one port on the corridor:
a shore tank, a bunkering barge or a truck-to-ship rig serving
one fuel -- green methanol or green ammonia, never both, because
the tanks, hoses, gas detection and crew competence differ. It
fixes storage capacity, the maximum bunkering rate, the
carbon-intensity ceiling and purity floor a parcel must meet to
be bunkered there, and the deepest vessel draft it can berth.
The envelope is physical, not aspirational: a truck-to-ship rig
does not hold a shore tank's inventory or pump at its rate, an
ammonia terminal's carbon ceiling and purity floor are tighter
than methanol's because the fuel is toxic and its green claim
rests on near-pure product, and no terminal promises a carbon
ceiling below what green production credibly delivers. One live
terminal reference per port per site. Approval and retirement
are second-person, and retirement needs no unverified call or
safety check left open and no approved parcel still in tank.
Child figures are derived from parcel, call and check rows.

Distinct from offshore marine port calls (``marine_*``), the
hydrogen pipeline network (``h2net_*``) and SAF synthesis
(``saf_*``): this is the fuel point on the quay, judged on the
carbon grade of what it actually bunkers.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

FUEL_KINDS = ("methanol", "ammonia")
DELIVERY_MODES = ("shore_tank", "bunkering_barge", "truck_to_ship")
TERMINAL_STATUSES = ("draft", "active", "suspended", "retired")
TERMINAL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Largest inventory each delivery mode credibly holds, milli-kg:
# a road tanker parcel is tens of tonnes, a barge thousands, a
# shore tank farm hundreds of thousands.
MAX_STORAGE_KG_MILLI = {
    "shore_tank": 1_000_000_000_000,
    "bunkering_barge": 20_000_000_000,
    "truck_to_ship": 200_000_000,
}
# Fastest rate each mode credibly pumps, milli-kg per minute:
# truck loading arms are slow, shore loading arms are not.
MAX_RATE_KG_MIN_MILLI = {
    "shore_tank": 5_000_000,
    "bunkering_barge": 2_000_000,
    "truck_to_ship": 250_000,
}
# Tightest carbon ceiling a terminal may promise per fuel,
# milli-g CO2e per MJ: below this no green parcel exists to
# bunker, so the promise would be fiction.
MIN_CARBON_CEILING_MILLI_G_MJ = {"methanol": 5_000, "ammonia": 2_000}
# Purity floor a terminal must demand per fuel, bp: ammonia for
# marine engines is near-pure; methanol tolerates more water.
MIN_PURITY_FLOOR_BP = {"methanol": 9_500, "ammonia": 9_900}

_SELECT = (
    "SELECT gcb_terminals.*, sites.code AS site_code"
    " FROM gcb_terminals"
    " JOIN sites ON sites.id = gcb_terminals.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "port_ref",
    "terminal_ref",
    "fuel_kind",
    "delivery_mode",
    "status",
    "commissioned_on",
    "storage_capacity_kg_milli",
    "max_rate_kg_min_milli",
    "max_carbon_milli_g_mj",
    "min_purity_bp",
    "max_draft_milli_m",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
terminal_row = entity.row_lookup(
    _SELECT, "gcb_terminals", "bunkering terminal", "gcb_terminal_not_found"
)


def require_range(label: str, value: int, low: int, high: int) -> None:
    """Shared numeric bound for the bunkering registers."""
    validate.require_range("gcb", label, value, low, high)


def storage_cap_kg_milli(delivery_mode: str) -> int:
    """Largest inventory the delivery mode credibly holds."""
    return MAX_STORAGE_KG_MILLI[
        validate.require_choice(delivery_mode, DELIVERY_MODES, "delivery_mode")
    ]


def rate_cap_kg_min_milli(delivery_mode: str) -> int:
    """Fastest rate the delivery mode credibly pumps."""
    return MAX_RATE_KG_MIN_MILLI[
        validate.require_choice(delivery_mode, DELIVERY_MODES, "delivery_mode")
    ]


def terminal_totals(store: Store, terminal_id: object) -> Row:
    """Child-record figures derived from parcel, call, check rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM gcb_parcels"
            "   WHERE terminal_id = ? AND status = 'approved')"
            "   AS approved_parcels,"
            " (SELECT COUNT(*) FROM gcb_parcels"
            "   WHERE terminal_id = ? AND status <> 'rejected')"
            "   AS parcels,"
            " (SELECT COUNT(*) FROM gcb_calls"
            "   WHERE terminal_id = ? AND status <> 'void')"
            "   AS calls,"
            " (SELECT COUNT(*) FROM gcb_calls"
            "   WHERE terminal_id = ? AND status = 'verified')"
            "   AS verified_calls,"
            " (SELECT COUNT(*) FROM gcb_calls"
            "   WHERE terminal_id = ? AND status = 'recorded')"
            "   AS unverified_calls,"
            " (SELECT COALESCE(SUM(delivered_kg_milli), 0)"
            "   FROM gcb_calls"
            "   WHERE terminal_id = ? AND status = 'verified')"
            "   AS verified_delivered_kg_milli,"
            " (SELECT COALESCE(SUM(delivered_energy_mj_milli), 0)"
            "   FROM gcb_calls"
            "   WHERE terminal_id = ? AND status = 'verified')"
            "   AS verified_energy_mj_milli,"
            " (SELECT COUNT(*) FROM gcb_calls"
            "   WHERE terminal_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_calls,"
            " (SELECT MAX(called_on) FROM gcb_calls"
            "   WHERE terminal_id = ? AND status <> 'void')"
            "   AS last_call_on,"
            " (SELECT COUNT(*) FROM gcb_safety_checks"
            "   WHERE terminal_id = ? AND status <> 'void')"
            "   AS safety_checks,"
            " (SELECT COUNT(*) FROM gcb_safety_checks"
            "   WHERE terminal_id = ? AND status = 'recorded')"
            "   AS unverified_checks,"
            " (SELECT COUNT(*) FROM gcb_safety_checks"
            "   WHERE terminal_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks",
            (terminal_id,) * 12,
        )
    )


def present_terminal(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = terminal_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "approved_parcels",
            "parcels",
            "calls",
            "verified_calls",
            "unverified_calls",
            "verified_delivered_kg_milli",
            "verified_energy_mj_milli",
            "failed_calls",
            "safety_checks",
            "unverified_checks",
            "failed_checks",
        )
    )
    presented["last_call_on"] = totals["last_call_on"]
    presented["unverified_count"] = int(totals["unverified_calls"]) + int(
        totals["unverified_checks"]
    )
    return presented


get_terminal = entity.derived_presenter(terminal_row, present_terminal)
list_terminals = entity.presenting_lister(
    "list_terminals",
    _SELECT,
    _SPEC,
    "gcb_terminals.port_ref, gcb_terminals.terminal_ref, gcb_terminals.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "fuel_kind",
            "gcb_terminals.fuel_kind",
            validate.choice_filter(FUEL_KINDS, "fuel_kind"),
        ),
        (
            "delivery_mode",
            "gcb_terminals.delivery_mode",
            validate.choice_filter(DELIVERY_MODES, "delivery_mode"),
        ),
        (
            "status",
            "gcb_terminals.status",
            validate.choice_filter(TERMINAL_STATUSES, "status"),
        ),
        ("port_ref", "gcb_terminals.port_ref", validate.optional_code),
    ),
    get_terminal,
)


def require_open_terminal(store: Store, code: str) -> Row:
    """Terminal row for child records; retired terminals take none."""
    row = terminal_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"bunkering terminal {code} is {row['status']}",
            code="gcb_terminal_retired",
        )
    return row


def require_active_terminal(store: Store, code: str) -> Row:
    """Terminal row for a vessel call; only active terminals bunker."""
    row = require_open_terminal(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"bunkering terminal {code} is {row['status']};"
            " a vessel call needs an active terminal",
            code="gcb_terminal_not_active",
        )
    return row


def add_terminal(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    port_ref: str,
    terminal_ref: str,
    fuel_kind: str,
    delivery_mode: str,
    commissioned_on: str,
    storage_capacity_kg_milli: int,
    max_rate_kg_min_milli: int,
    max_carbon_milli_g_mj: int,
    min_purity_bp: int,
    max_draft_milli_m: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    fuel_kind = validate.require_choice(fuel_kind, FUEL_KINDS, "fuel_kind")
    delivery_mode = validate.require_choice(delivery_mode, DELIVERY_MODES, "delivery_mode")
    port_ref = validate.require_code(port_ref, "port_ref")
    terminal_ref = validate.require_code(terminal_ref, "terminal_ref")
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    require_range("storage_capacity_kg_milli", storage_capacity_kg_milli, 1_000_000, 10**12)
    require_range("max_rate_kg_min_milli", max_rate_kg_min_milli, 1_000, 5_000_000)
    require_range("max_carbon_milli_g_mj", max_carbon_milli_g_mj, 0, 100_000)
    require_range("min_purity_bp", min_purity_bp, 9_000, 10_000)
    require_range("max_draft_milli_m", max_draft_milli_m, 1_000, 30_000)
    cap = MAX_STORAGE_KG_MILLI[delivery_mode]
    if storage_capacity_kg_milli > cap:
        raise errors.ValidationError(
            f"storage_capacity_kg_milli {storage_capacity_kg_milli}"
            f" exceeds the {delivery_mode} cap {cap}",
            code="gcb_storage_above_mode",
        )
    rate_cap = MAX_RATE_KG_MIN_MILLI[delivery_mode]
    if max_rate_kg_min_milli > rate_cap:
        raise errors.ValidationError(
            f"max_rate_kg_min_milli {max_rate_kg_min_milli}"
            f" exceeds the {delivery_mode} cap {rate_cap}",
            code="gcb_rate_above_mode",
        )
    floor = MIN_CARBON_CEILING_MILLI_G_MJ[fuel_kind]
    if max_carbon_milli_g_mj < floor:
        raise errors.ValidationError(
            f"max_carbon_milli_g_mj {max_carbon_milli_g_mj} is below"
            f" the credible {fuel_kind} floor {floor}",
            code="gcb_carbon_ceiling_too_low",
        )
    purity_floor = MIN_PURITY_FLOOR_BP[fuel_kind]
    if min_purity_bp < purity_floor:
        raise errors.ValidationError(
            f"min_purity_bp {min_purity_bp} is below the" f" {fuel_kind} floor {purity_floor}",
            code="gcb_purity_floor_too_low",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM gcb_terminals WHERE site_id = ?"
            " AND port_ref = ? AND terminal_ref = ?"
            " AND status <> 'retired'",
            (site["id"], port_ref, terminal_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live terminal"
                f" {clash['code']} for {port_ref}/{terminal_ref}",
                code="gcb_terminal_duplicate_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="gcb_terminals",
            label="bunkering terminal",
            values={
                "code": code,
                "site_id": site["id"],
                "port_ref": port_ref,
                "terminal_ref": terminal_ref,
                "fuel_kind": fuel_kind,
                "delivery_mode": delivery_mode,
                "status": "draft",
                "commissioned_on": commissioned,
                "storage_capacity_kg_milli": storage_capacity_kg_milli,
                "max_rate_kg_min_milli": max_rate_kg_min_milli,
                "max_carbon_milli_g_mj": max_carbon_milli_g_mj,
                "min_purity_bp": min_purity_bp,
                "max_draft_milli_m": max_draft_milli_m,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="gcbterminal.add",
            entity="gcb_terminal",
            detail=f"{site_code} {fuel_kind} {port_ref}/{terminal_ref}",
            present_row=lambda s, c: get_terminal(s, c),
        )


def set_terminal_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, TERMINAL_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = terminal_row(store, code)
        entity.check_transition(
            "bunkering terminal",
            code,
            str(row["status"]),
            target,
            TERMINAL_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="gcb_terminal_activated_before_commissioned",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row,
                    "created_by",
                    actor,
                    "bunkering terminal",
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
                "bunkering terminal",
                code,
                "registered",
                "retire it",
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="gcb_terminal_retired_before_commissioned",
                )
            entity.require_no_blockers(
                store,
                row,
                "bunkering terminal",
                (
                    (
                        "SELECT code FROM gcb_parcels"
                        " WHERE terminal_id = ? AND status = 'approved'"
                        " ORDER BY code LIMIT 1",
                        "approved fuel parcel",
                        "gcb_terminal_parcels_approved",
                    ),
                    (
                        "SELECT code FROM gcb_calls"
                        " WHERE terminal_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified vessel call",
                        "gcb_terminal_calls_unverified",
                    ),
                    (
                        "SELECT code FROM gcb_safety_checks"
                        " WHERE terminal_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified safety check",
                        "gcb_terminal_checks_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="gcb_terminals",
            label="bunkering terminal",
            row=row,
            target=target,
            transitions=TERMINAL_TRANSITIONS,
            audit_action="gcbterminal.status",
            entity="gcb_terminal",
            extra=extra,
        )
        return get_terminal(store, code)


def active_share_bp(terminals: list[Payload]) -> int | None:
    """Share of listed terminals currently active, in bp."""
    active = sum(1 for row in terminals if row["status"] == "active")
    return ratio_bp(active, len(terminals))
