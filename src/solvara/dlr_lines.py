"""Transmission lines under dynamic line rating (DLR).

A static rating assumes worst-case weather all year; a dynamically
rated line instead carries what the conductor can actually bear
today. The line register fixes the envelope that dynamic ratings
may move inside: the static (nameplate) rating, the emergency
rating no assessment may exceed, and the conductor temperature
limit. A line activates only once commissioned, and retiring one
is refused while capacity bookings are still confirmed against it,
so sold transmission capacity never outlives its corridor.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import optional_day
from solvara.units import require_positive

CONDUCTORS = ("acsr", "accc", "htls", "aaac", "copper")
LINE_STATUSES = ("draft", "active", "suspended", "retired")
LINE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}

_SELECT = (
    "SELECT dlr_lines.*, sites.code AS site_code FROM dlr_lines"
    " JOIN sites ON sites.id = dlr_lines.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "from_node",
    "to_node",
    "voltage_kv",
    "conductor",
    "length_m",
    "static_rating_w",
    entity.kw_field("static_rating_kw", "static_rating_w"),
    "emergency_rating_w",
    entity.kw_field("emergency_rating_kw", "emergency_rating_w"),
    "max_conductor_temp_tenths",
    entity.tenths_field("max_conductor_temp_c", "max_conductor_temp_tenths"),
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
line_row = entity.row_lookup(_SELECT, "dlr_lines", "transmission line", "dlr_line_not_found")
get_line = entity.presenter(line_row, _SPEC)
list_lines = entity.lister(
    "list_lines",
    _SELECT,
    _SPEC,
    "dlr_lines.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "dlr_lines.status", validate.choice_filter(LINE_STATUSES, "status")),
        ("conductor", "dlr_lines.conductor", validate.choice_filter(CONDUCTORS, "conductor")),
    ),
)


def require_line(store: Store, code: str, *, active: bool = False) -> Row:
    """Line row for a child record; optionally only an active line."""
    row = line_row(store, code)
    if active and row["status"] != "active":
        raise errors.ConflictError(
            f"transmission line {code} is {row['status']}, not active",
            code="dlr_line_not_active",
        )
    if row["status"] == "retired":
        raise errors.ConflictError(
            f"transmission line {code} is retired", code="dlr_line_retired"
        )
    return row


def add_line(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    from_node: str,
    to_node: str,
    voltage_kv: int,
    conductor: str,
    length_m: int,
    static_rating_w: int,
    emergency_rating_w: int,
    max_conductor_temp_tenths: int,
    commissioned_on: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    from_node = validate.require_name(from_node, "from_node")
    to_node = validate.require_name(to_node, "to_node")
    if from_node == to_node:
        raise errors.ValidationError(
            "from_node and to_node must differ", code="dlr_line_endpoints_invalid"
        )
    if not 1 <= voltage_kv <= 1500:
        raise errors.ValidationError(
            "voltage_kv must be between 1 and 1500", code="dlr_voltage_out_of_range"
        )
    conductor = validate.require_choice(conductor, CONDUCTORS, "conductor")
    require_positive(length_m, "length")
    require_positive(static_rating_w, "static_rating")
    require_positive(emergency_rating_w, "emergency_rating")
    if emergency_rating_w < static_rating_w:
        raise errors.ValidationError(
            "emergency rating must not fall below the static rating",
            code="dlr_emergency_below_static",
        )
    if not 500 <= max_conductor_temp_tenths <= 2500:
        raise errors.ValidationError(
            "max conductor temperature must be between 50.0C and 250.0C",
            code="dlr_conductor_temp_out_of_range",
        )
    commissioned = optional_day(commissioned_on, "commissioned_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="dlr_lines",
            label="transmission line",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "from_node": from_node,
                "to_node": to_node,
                "voltage_kv": voltage_kv,
                "conductor": conductor,
                "length_m": length_m,
                "static_rating_w": static_rating_w,
                "emergency_rating_w": emergency_rating_w,
                "max_conductor_temp_tenths": max_conductor_temp_tenths,
                "status": "draft",
                "commissioned_on": commissioned,
                "created_by": actor,
                "note": note,
            },
            audit_action="dlrline.add",
            entity="dlr_line",
            detail=f"{from_node}->{to_node} {voltage_kv}kV static {static_rating_w}W",
            lookup=line_row,
            spec=_SPEC,
        )


def set_line_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, LINE_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "active" and row["commissioned_on"] is None:
            raise errors.ConflictError(
                f"transmission line {code} has no commissioned_on date",
                code="dlr_line_not_commissioned",
            )
        if target == "retired":
            open_bookings = store.fetch_one(
                "SELECT COUNT(*) AS n FROM dlr_bookings"
                " WHERE line_id = ? AND status = 'confirmed'",
                (row["id"],),
            )
            if open_bookings is not None and int(open_bookings["n"]):
                raise errors.ConflictError(
                    f"transmission line {code} still has confirmed"
                    " capacity bookings",
                    code="dlr_line_bookings_open",
                )

    return entity.lifecycle_status(
        store,
        actor,
        table="dlr_lines",
        label="transmission line",
        lookup=line_row,
        code=code,
        target=target,
        transitions=LINE_TRANSITIONS,
        audit_action="dlrline.status",
        entity="dlr_line",
        spec=_SPEC,
        guard=guard,
    )
