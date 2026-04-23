"""DAC contactors: the sorbent beds that meet ambient air.

A contactor is one solid-sorbent bed on one train of a direct
air capture plant. It fixes the sorbent kind, the regeneration
mode the bed was built for, how much sorbent it holds, the
frontal area the air crosses and the air flow through it -- so
face velocity is derived, never typed, and capped where pressure
drop and channelling start to waste fan energy -- the nominal
daily capture, the regeneration temperature ceiling the sorbent
tolerates (an amine-functionalised silica cooked at a zeolite
temperature loses its amine; the ceiling agrees with the kind),
the product purity the bed must meet and the cycle life it was
designed for. Nominal capture is also capped against sorbent
mass: a bed cannot be registered promising more carbon dioxide
per day than its sorbent could cycle. One live contactor
reference per train per site. Approval and retirement are
second-person, and retirement needs no unverified regeneration,
purity or ageing record left open. Child figures are derived
from regeneration, purity and ageing rows, never typed.

Distinct from CCUS capture units (``ccus_capture_units``: a
point-source absorber on a concentrated flue-gas stream with a
solvent loop): this bed breathes ambient air at roughly 420 ppm
and its sorbent is regenerated in place, cyclically.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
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


def require_range(label: str, value: int, low: int, high: int) -> None:
    """Shared numeric bound for the DAC registers."""
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"dac_{label}_out_of_range",
        )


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
list_contactors = entity.presenting_lister(
    "list_contactors",
    _SELECT,
    _SPEC,
    "dac_contactors.train_ref, dac_contactors.contactor_ref," " dac_contactors.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "sorbent_kind",
            "dac_contactors.sorbent_kind",
            validate.choice_filter(SORBENT_KINDS, "sorbent_kind"),
        ),
        (
            "regen_mode",
            "dac_contactors.regen_mode",
            validate.choice_filter(REGEN_MODES, "regen_mode"),
        ),
        (
            "status",
            "dac_contactors.status",
            validate.choice_filter(CONTACTOR_STATUSES, "status"),
        ),
        ("train_ref", "dac_contactors.train_ref", validate.optional_code),
    ),
    get_contactor,
)


def require_open_contactor(store: Store, code: str) -> Row:
    """Contactor row for child records; retired beds take none."""
    row = contactor_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"DAC contactor {code} is {row['status']}",
            code="dac_contactor_retired",
        )
    return row


def require_active_contactor(store: Store, code: str) -> Row:
    """Contactor row for a cycle; only active beds capture."""
    row = require_open_contactor(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"DAC contactor {code} is {row['status']};" " regeneration needs an active contactor",
            code="dac_contactor_not_active",
        )
    return row


def add_contactor(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    train_ref: str,
    contactor_ref: str,
    sorbent_kind: str,
    regen_mode: str,
    commissioned_on: str,
    sorbent_mass_kg: int,
    frontal_area_milli_m2: int,
    air_flow_milli_m3_s: int,
    nominal_co2_kg_day: int,
    max_regen_temp_milli_c: int,
    min_purity_bp: int,
    design_cycles: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    sorbent_kind = validate.require_choice(sorbent_kind, SORBENT_KINDS, "sorbent_kind")
    regen_mode = validate.require_choice(regen_mode, REGEN_MODES, "regen_mode")
    train_ref = validate.require_code(train_ref, "train_ref")
    contactor_ref = validate.require_code(contactor_ref, "contactor_ref")
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    require_range("sorbent_mass_kg", sorbent_mass_kg, 10, 1_000_000)
    require_range("frontal_area_milli_m2", frontal_area_milli_m2, 1_000, 10_000_000)
    require_range("air_flow_milli_m3_s", air_flow_milli_m3_s, 100, 100_000_000)
    require_range("nominal_co2_kg_day", nominal_co2_kg_day, 1, 10_000_000)
    require_range("max_regen_temp_milli_c", max_regen_temp_milli_c, 20_000, 300_000)
    require_range("min_purity_bp", min_purity_bp, 9_000, 9_999)
    require_range("design_cycles", design_cycles, 100, 1_000_000)
    ceiling = MAX_REGEN_TEMP_MILLI_C[sorbent_kind]
    if max_regen_temp_milli_c > ceiling:
        raise errors.ValidationError(
            f"max_regen_temp_milli_c {max_regen_temp_milli_c} exceeds"
            f" the {sorbent_kind} ceiling {ceiling}",
            code="dac_temp_above_sorbent",
        )
    velocity = face_velocity_milli_m_s(air_flow_milli_m3_s, frontal_area_milli_m2)
    if air_flow_milli_m3_s * 1_000 > MAX_FACE_VELOCITY_MILLI_M_S * frontal_area_milli_m2:
        raise errors.ValidationError(
            f"face velocity {velocity} milli-m/s is above the"
            f" {MAX_FACE_VELOCITY_MILLI_M_S} milli-m/s cap",
            code="dac_face_velocity_high",
        )
    promised = nominal_bp(nominal_co2_kg_day, sorbent_mass_kg)
    if nominal_co2_kg_day * 10_000 > MAX_NOMINAL_BP * sorbent_mass_kg:
        raise errors.ValidationError(
            f"nominal capture is {promised} bp of sorbent mass,"
            f" above the {MAX_NOMINAL_BP} bp cap",
            code="dac_nominal_above_sorbent",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM dac_contactors WHERE site_id = ?"
            " AND train_ref = ? AND contactor_ref = ?"
            " AND status <> 'retired'",
            (site["id"], train_ref, contactor_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live contactor"
                f" {clash['code']} for {train_ref}/{contactor_ref}",
                code="dac_contactor_duplicate_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="dac_contactors",
            label="DAC contactor",
            values={
                "code": code,
                "site_id": site["id"],
                "train_ref": train_ref,
                "contactor_ref": contactor_ref,
                "sorbent_kind": sorbent_kind,
                "regen_mode": regen_mode,
                "status": "draft",
                "commissioned_on": commissioned,
                "sorbent_mass_kg": sorbent_mass_kg,
                "frontal_area_milli_m2": frontal_area_milli_m2,
                "air_flow_milli_m3_s": air_flow_milli_m3_s,
                "nominal_co2_kg_day": nominal_co2_kg_day,
                "max_regen_temp_milli_c": max_regen_temp_milli_c,
                "min_purity_bp": min_purity_bp,
                "design_cycles": design_cycles,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="daccontactor.add",
            entity="dac_contactor",
            detail=f"{site_code} {sorbent_kind} {train_ref}/{contactor_ref}",
            present_row=lambda s, c: get_contactor(s, c),
        )


def set_contactor_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CONTACTOR_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = contactor_row(store, code)
        entity.check_transition(
            "DAC contactor",
            code,
            str(row["status"]),
            target,
            CONTACTOR_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="dac_contactor_activated_before_commissioned",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row,
                    "created_by",
                    actor,
                    "DAC contactor",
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
                "DAC contactor",
                code,
                "registered",
                "retire it",
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="dac_contactor_retired_before_commissioned",
                )
            entity.require_no_blockers(
                store,
                row,
                "DAC contactor",
                (
                    (
                        "SELECT code FROM dac_regenerations"
                        " WHERE contactor_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified regeneration",
                        "dac_contactor_regenerations_unverified",
                    ),
                    (
                        "SELECT code FROM dac_purity_assays"
                        " WHERE contactor_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified purity assay",
                        "dac_contactor_purity_unverified",
                    ),
                    (
                        "SELECT code FROM dac_ageing_assays"
                        " WHERE contactor_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified ageing assay",
                        "dac_contactor_ageing_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="dac_contactors",
            label="DAC contactor",
            row=row,
            target=target,
            transitions=CONTACTOR_TRANSITIONS,
            audit_action="daccontactor.status",
            entity="dac_contactor",
            extra=extra,
        )
        return get_contactor(store, code)


def active_share_bp(contactors: list[Payload]) -> int | None:
    """Share of listed contactors currently active, in bp."""
    active = sum(1 for row in contactors if row["status"] == "active")
    return ratio_bp(active, len(contactors))
