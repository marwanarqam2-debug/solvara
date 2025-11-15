"""Solar thermal collector fields feeding a district plant.

Each row is one collector array -- flat plate, evacuated tube,
parabolic trough or linear Fresnel -- stated by aperture area,
rated thermal power, tilt, azimuth and peak efficiency.
Specific power (rated watts per square metre of aperture) is
derived and sanity-banded: a field claiming under 100 or over
900 W/m2 has confused its units, and the register refuses it
rather than storing a fantasy field. The live field rating may
not exceed twice the plant peak demand; beyond that the scheme
is dumping heat it cannot store or sell. Collectors move
planned -> installed -> operating, with maintenance, retirement
and void; commissioning into operating is second-person and
dated, and a collector with an unverified check against it may
not retire until the check is decided.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import sdt_plants as plants
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import ratio_bp, require_positive

COLLECTOR_KINDS = ("flat_plate", "evacuated_tube", "parabolic_trough", "linear_fresnel")
COLLECTOR_STATUSES = ("planned", "installed", "operating", "maintenance", "retired", "void")
COLLECTOR_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("installed", "void"),
    "installed": ("operating", "retired", "void"),
    "operating": ("maintenance", "retired"),
    "maintenance": ("operating", "retired"),
    "retired": (),
    "void": (),
}
MIN_SPECIFIC_W_M2 = 100
MAX_SPECIFIC_W_M2 = 900
MAX_FIELD_COVER_BP = 20_000

_SELECT = (
    "SELECT sdt_collectors.*, sdt_plants.code AS plant_code,"
    " sdt_plants.status AS plant_status,"
    " sdt_plants.peak_demand_w AS plant_peak_demand_w,"
    " sites.code AS site_code FROM sdt_collectors"
    " JOIN sdt_plants ON sdt_plants.id = sdt_collectors.plant_id"
    " JOIN sites ON sites.id = sdt_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "kind",
    "aperture_milli_m2",
    entity.milli_field("aperture_m2", "aperture_milli_m2"),
    "rated_w",
    entity.kw_field("rated_kw", "rated_w"),
    "tilt_milli_deg",
    entity.milli_field("tilt_deg", "tilt_milli_deg"),
    "azimuth_milli_deg",
    entity.milli_field("azimuth_deg", "azimuth_milli_deg"),
    "efficiency_bp",
    entity.bp_field("efficiency_percent", "efficiency_bp"),
    "status",
    "created_by",
    "commissioned_by",
    "commissioned_on",
    *entity.SPEC_TAIL,
)
collector_row = entity.row_lookup(
    _SELECT, "sdt_collectors", "solar thermal collector", "sdt_collector_not_found"
)


def specific_power_w_m2(rated_w: int, aperture_milli_m2: int) -> int:
    """Rated thermal watts per square metre of aperture, floored."""
    return rated_w * 1000 // aperture_milli_m2


def present_collector(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM sdt_checks WHERE collector_id = ?"
            "   AND status = 'recorded') AS unverified_checks,"
            " (SELECT COUNT(*) FROM sdt_checks WHERE collector_id = ?"
            "   AND status = 'verified' AND result = 'fail')"
            "   AS failed_checks",
            (row["id"],) * 2,
        )
    )
    presented["specific_power_w_m2"] = specific_power_w_m2(
        int(row["rated_w"]), int(row["aperture_milli_m2"])
    )
    presented["peak_cover_bp"] = ratio_bp(int(row["rated_w"]), int(row["plant_peak_demand_w"]))
    presented["plant_status"] = row["plant_status"]
    presented.update(entity.int_totals(counts, "unverified_checks", "failed_checks"))
    return presented


get_collector = entity.derived_presenter(collector_row, present_collector)
list_collectors = entity.presenting_lister(
    "list_collectors",
    _SELECT,
    _SPEC,
    "sdt_collectors.code",
    (
        ("plant_code", "sdt_plants.code", validate.optional_code),
        ("kind", "sdt_collectors.kind", validate.choice_filter(COLLECTOR_KINDS, "kind")),
        (
            "status",
            "sdt_collectors.status",
            validate.choice_filter(COLLECTOR_STATUSES, "status"),
        ),
    ),
    get_collector,
)


def add_collector(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    kind: str,
    aperture_milli_m2: int,
    rated_w: int,
    tilt_milli_deg: int,
    azimuth_milli_deg: int,
    efficiency_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, COLLECTOR_KINDS, "kind")
    require_positive(aperture_milli_m2, "aperture")
    require_positive(rated_w, "rated")
    if not 0 <= tilt_milli_deg <= 90_000:
        raise errors.ValidationError(
            "tilt must be between 0 and 90 degrees", code="sdt_tilt_out_of_range"
        )
    if not 0 <= azimuth_milli_deg <= 360_000:
        raise errors.ValidationError(
            "azimuth must be between 0 and 360 degrees", code="sdt_azimuth_out_of_range"
        )
    if not 1 <= efficiency_bp <= 8500:
        raise errors.ValidationError(
            "efficiency must be between 0% and 85%", code="sdt_efficiency_out_of_range"
        )
    specific = specific_power_w_m2(rated_w, aperture_milli_m2)
    if not MIN_SPECIFIC_W_M2 <= specific <= MAX_SPECIFIC_W_M2:
        raise errors.ValidationError(
            f"specific power {specific} W/m2 sits outside the"
            f" {MIN_SPECIFIC_W_M2}-{MAX_SPECIFIC_W_M2} W/m2 band a"
            " thermal collector can claim",
            code="sdt_specific_power_out_of_band",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = plants.require_open_plant(store, plant_code)
        field = plants.field_totals(store, plant["id"])
        cover_bp = ratio_bp(
            int(field["collector_rated_w"]) + rated_w, int(plant["peak_demand_w"])
        )
        if cover_bp is not None and cover_bp > MAX_FIELD_COVER_BP:
            raise errors.ConflictError(
                f"collector field would rate {cover_bp}bp of peak"
                f" demand at {plant_code}; twice peak is the cap",
                code="sdt_field_above_peak_cap",
            )
        return entity.create_row(
            store,
            actor,
            table="sdt_collectors",
            label="solar thermal collector",
            values={
                "code": code,
                "plant_id": plant["id"],
                "kind": kind,
                "aperture_milli_m2": aperture_milli_m2,
                "rated_w": rated_w,
                "tilt_milli_deg": tilt_milli_deg,
                "azimuth_milli_deg": azimuth_milli_deg,
                "efficiency_bp": efficiency_bp,
                "status": "planned",
                "commissioned_by": None,
                "commissioned_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="sdtcoll.add",
            entity="sdt_collector",
            detail=f"{kind} {rated_w}W at {plant_code}",
            present_row=lambda s, c: get_collector(s, c),
        )


def set_collector_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, COLLECTOR_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = collector_row(store, code)
        entity.check_transition(
            "solar thermal collector", code, str(row["status"]), target, COLLECTOR_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "operating" and row["status"] == "installed":
            entity.second_person(
                row,
                "created_by",
                actor,
                "solar thermal collector",
                code,
                "recorded",
                "commission it",
            )
            if row["plant_status"] == "retired":
                raise errors.ConflictError(
                    f"solar thermal district plant {row['plant_code']} is retired",
                    code="sdt_plant_closed",
                )
            extra = {"commissioned_by": actor, "commissioned_on": day}
        if target == "retired":
            found = store.fetch_one(
                "SELECT code FROM sdt_checks WHERE collector_id = ?"
                " AND status = 'recorded' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"solar thermal collector {code} still has"
                    f" unverified check {found['code']}",
                    code="sdt_checks_unverified",
                )
        entity.apply_status_change(
            store,
            actor,
            table="sdt_collectors",
            label="solar thermal collector",
            row=row,
            target=target,
            transitions=COLLECTOR_TRANSITIONS,
            audit_action="sdtcoll.status",
            entity="sdt_collector",
            extra=extra,
        )
        return get_collector(store, code)
