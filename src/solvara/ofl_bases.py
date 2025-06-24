"""Offshore O&M bases: the port promise register.

A base binds one offshore site to the port that services it. The
register fixes what later logistics records are judged against:
distance to the field in nautical miles, berths for crew-transfer
and service vessels, warehouse and laydown area for staged major
components, the quay crane's capacity in kilograms and the maximum
draft the berth accepts. Activation needs a commissioned date;
retiring is refused while a mobilisation is active or a heavy lift
is approved, so committed campaigns never outlive the base that
promised to support them. Distance in kilometres, total shore area
and crane capacity in tonnes derive from the stored integers, never
from a typed figure.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import optional_day
from solvara.units import half_up_div, ratio_bp, require_non_negative, require_positive

BASE_STATUSES = ("draft", "active", "suspended", "retired")
BASE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
# Beyond 500 nautical miles a port is not an O&M base for the field;
# it is a fabrication or marshalling port, a different register.
MAX_DISTANCE_MILLI_NM = 500_000
MAX_BERTHS = 50

_SELECT = (
    "SELECT ofl_bases.*, sites.code AS site_code FROM ofl_bases"
    " JOIN sites ON sites.id = ofl_bases.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "port_name",
    "distance_milli_nm",
    entity.milli_field("distance_nm", "distance_milli_nm"),
    "berth_count",
    "warehouse_area_m2",
    "laydown_area_m2",
    "crane_capacity_kg",
    "max_draft_mm",
    entity.milli_field("max_draft_m", "max_draft_mm"),
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
base_row = entity.row_lookup(_SELECT, "ofl_bases", "O&M base", "ofl_base_not_found")


def present_base(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    distance = int(row["distance_milli_nm"])
    warehouse = int(row["warehouse_area_m2"])
    laydown = int(row["laydown_area_m2"])
    # One nautical mile is exactly 1.852 kilometres.
    presented["distance_km_milli"] = half_up_div(distance * 1852, 1000)
    presented["total_area_m2"] = warehouse + laydown
    presented["warehouse_share_bp"] = ratio_bp(warehouse, warehouse + laydown)
    # Milli-tonnes are kilograms, so the crane figure carries over.
    presented["crane_capacity_tonnes_milli"] = int(row["crane_capacity_kg"])
    presented["area_per_berth_m2"] = half_up_div(warehouse + laydown, int(row["berth_count"]))
    return presented


get_base = entity.derived_presenter(base_row, present_base)
list_bases = entity.presenting_lister(
    "list_bases",
    _SELECT,
    _SPEC,
    "ofl_bases.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "ofl_bases.status", validate.choice_filter(BASE_STATUSES, "status")),
    ),
    get_base,
)


def require_base(store: Store, code: str, *, active: bool = False) -> Row:
    """Base row for a child record; optionally only an active one."""
    row = base_row(store, code)
    if active and row["status"] != "active":
        raise errors.ConflictError(
            f"O&M base {code} is {row['status']}, not active",
            code="ofl_base_not_active",
        )
    if row["status"] == "retired":
        raise errors.ConflictError(f"O&M base {code} is retired", code="ofl_base_retired")
    return row


def add_base(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    port_name: str,
    distance_milli_nm: int,
    berth_count: int,
    warehouse_area_m2: int,
    laydown_area_m2: int,
    crane_capacity_kg: int,
    max_draft_mm: int,
    commissioned_on: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    port_name = validate.require_name(port_name, "port_name")
    require_positive(distance_milli_nm, "distance")
    if distance_milli_nm > MAX_DISTANCE_MILLI_NM:
        raise errors.ValidationError(
            "distance to the field must be at most 500 nautical miles",
            code="ofl_distance_out_of_range",
        )
    require_positive(berth_count, "berth_count")
    if berth_count > MAX_BERTHS:
        raise errors.ValidationError(
            f"an O&M base declares at most {MAX_BERTHS} berths",
            code="ofl_berths_out_of_range",
        )
    require_non_negative(warehouse_area_m2, "warehouse_area")
    require_non_negative(laydown_area_m2, "laydown_area")
    if warehouse_area_m2 + laydown_area_m2 == 0:
        raise errors.ValidationError(
            "a base needs warehouse or laydown area to stage components",
            code="ofl_no_shore_area",
        )
    require_positive(crane_capacity_kg, "crane_capacity")
    require_positive(max_draft_mm, "max_draft")
    commissioned = optional_day(commissioned_on, "commissioned_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="ofl_bases",
            label="O&M base",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "port_name": port_name,
                "distance_milli_nm": distance_milli_nm,
                "berth_count": berth_count,
                "warehouse_area_m2": warehouse_area_m2,
                "laydown_area_m2": laydown_area_m2,
                "crane_capacity_kg": crane_capacity_kg,
                "max_draft_mm": max_draft_mm,
                "status": "draft",
                "commissioned_on": commissioned,
                "created_by": actor,
                "note": note,
            },
            audit_action="oflbase.add",
            entity="ofl_base",
            detail=f"{port_name} {distance_milli_nm} milli-nm crane {crane_capacity_kg}kg",
            present_row=lambda s, c: get_base(s, c),
        )


def set_base_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, BASE_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "active" and row["commissioned_on"] is None:
            raise errors.ConflictError(
                f"O&M base {code} has no commissioned_on date",
                code="ofl_base_not_commissioned",
            )
        if target == "retired":
            open_rows = store.fetch_one(
                "SELECT (SELECT COUNT(*) FROM ofl_mobilisations"
                " WHERE base_id = ? AND status = 'active')"
                " + (SELECT COUNT(*) FROM ofl_lifts"
                " WHERE base_id = ? AND status = 'approved') AS n",
                (row["id"], row["id"]),
            )
            if open_rows is not None and int(open_rows["n"]):
                raise errors.ConflictError(
                    f"O&M base {code} still has an active mobilisation"
                    " or an approved heavy lift",
                    code="ofl_base_commitments_open",
                )

    entity.lifecycle_status(
        store,
        actor,
        table="ofl_bases",
        label="O&M base",
        lookup=base_row,
        code=code,
        target=target,
        transitions=BASE_TRANSITIONS,
        audit_action="oflbase.status",
        entity="ofl_base",
        spec=_SPEC,
        guard=guard,
    )
    return get_base(store, code)
