"""DAC contactors: the sorbent beds that meet ambient air.

Split from ``dac_contactors`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``dac_contactors``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import half_up_div, ratio_bp

SORBENT_KINDS = ("amine_silica", "zeolite", "mof", "carbonate")
REGEN_MODES = ("tvsa", "tsa", "vsa", "steam")
CONTACTOR_STATUSES = ("draft", "active", "suspended", "retired")
CONTACTOR_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Highest regeneration temperature each sorbent tolerates, milli-C.
MAX_REGEN_TEMP_MILLI_C = {
    "amine_silica": 130_000,
    "zeolite": 300_000,
    "mof": 200_000,
    "carbonate": 250_000,
}
# Face velocity above 3 m/s wastes fan energy to pressure drop
# and invites channelling through the bed.
MAX_FACE_VELOCITY_MILLI_M_S = 3_000
# Nominal capture cap: 2 kg of CO2 per kg of sorbent per day is
# already a fast cycle for ambient air; beyond it the register
# is promising capture the bed cannot cycle.
MAX_NOMINAL_BP = 20_000

_SELECT = (
    "SELECT dac_contactors.*, sites.code AS site_code"
    " FROM dac_contactors"
    " JOIN sites ON sites.id = dac_contactors.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "train_ref",
    "contactor_ref",
    "sorbent_kind",
    "regen_mode",
    "status",
    "commissioned_on",
    "sorbent_mass_kg",
    "frontal_area_milli_m2",
    entity.milli_field("frontal_area_m2", "frontal_area_milli_m2"),
    "air_flow_milli_m3_s",
    entity.milli_field("air_flow_m3_s", "air_flow_milli_m3_s"),
    "nominal_co2_kg_day",
    "max_regen_temp_milli_c",
    entity.milli_field("max_regen_temp_c", "max_regen_temp_milli_c"),
    "min_purity_bp",
    entity.bp_field("min_purity_percent", "min_purity_bp"),
    "design_cycles",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
contactor_row = entity.row_lookup(
    _SELECT, "dac_contactors", "DAC contactor", "dac_contactor_not_found"
)


require_range = validate.range_checker("dac")


def face_velocity_milli_m_s(air_flow_milli_m3_s: int, frontal_area_milli_m2: int) -> int:
    """Air flow over frontal area, milli-metres per second."""
    return half_up_div(air_flow_milli_m3_s * 1_000, frontal_area_milli_m2)


def temp_ceiling_milli_c(sorbent_kind: str) -> int:
    """Highest regeneration temperature the sorbent tolerates."""
    return MAX_REGEN_TEMP_MILLI_C[
        validate.require_choice(sorbent_kind, SORBENT_KINDS, "sorbent_kind")
    ]


def nominal_bp(nominal_co2_kg_day: int, sorbent_mass_kg: int) -> int | None:
    """Nominal daily capture as bp of sorbent mass."""
    return ratio_bp(nominal_co2_kg_day, sorbent_mass_kg)


def contactor_totals(store: Store, contactor_id: object) -> Row:
    """Child-record figures derived from cycle and assay rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM dac_regenerations"
            "   WHERE contactor_id = ? AND status <> 'void')"
            "   AS regenerations,"
            " (SELECT COUNT(*) FROM dac_regenerations"
            "   WHERE contactor_id = ? AND status = 'verified')"
            "   AS verified_regenerations,"
            " (SELECT COUNT(*) FROM dac_regenerations"
            "   WHERE contactor_id = ? AND status = 'recorded')"
            "   AS unverified_regenerations,"
            " (SELECT COALESCE(SUM(released_co2_kg_milli), 0)"
            "   FROM dac_regenerations"
            "   WHERE contactor_id = ? AND status = 'verified')"
            "   AS verified_co2_kg_milli,"
            " (SELECT COUNT(*) FROM dac_regenerations"
            "   WHERE contactor_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_regenerations,"
            " (SELECT MAX(regenerated_on) FROM dac_regenerations"
            "   WHERE contactor_id = ? AND status <> 'void')"
            "   AS last_regenerated_on,"
            " (SELECT COUNT(*) FROM dac_purity_assays"
            "   WHERE contactor_id = ? AND status <> 'void')"
            "   AS purity_assays,"
            " (SELECT COUNT(*) FROM dac_purity_assays"
            "   WHERE contactor_id = ? AND status = 'recorded')"
            "   AS unverified_purity,"
            " (SELECT COUNT(*) FROM dac_purity_assays"
            "   WHERE contactor_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_purity,"
            " (SELECT COUNT(*) FROM dac_ageing_assays"
            "   WHERE contactor_id = ? AND status <> 'void')"
            "   AS ageing_assays,"
            " (SELECT COUNT(*) FROM dac_ageing_assays"
            "   WHERE contactor_id = ? AND status = 'recorded')"
            "   AS unverified_ageing",
            (contactor_id,) * 11,
        )
    )


def present_contactor(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = contactor_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "regenerations",
            "verified_regenerations",
            "unverified_regenerations",
            "verified_co2_kg_milli",
            "failed_regenerations",
            "purity_assays",
            "unverified_purity",
            "failed_purity",
            "ageing_assays",
            "unverified_ageing",
        )
    )
    presented["last_regenerated_on"] = totals["last_regenerated_on"]
    presented["face_velocity_milli_m_s"] = face_velocity_milli_m_s(
        int(row["air_flow_milli_m3_s"]), int(row["frontal_area_milli_m2"])
    )
    presented["nominal_bp"] = nominal_bp(
        int(row["nominal_co2_kg_day"]), int(row["sorbent_mass_kg"])
    )
    presented["unverified_count"] = (
        int(totals["unverified_regenerations"])
        + int(totals["unverified_purity"])
        + int(totals["unverified_ageing"])
    )
    return presented


get_contactor = entity.derived_presenter(contactor_row, present_contactor)
