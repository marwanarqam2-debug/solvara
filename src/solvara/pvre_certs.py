"""Offtake certificates for recovered PV materials.

One row certifies one consignment of one recovered material
-- glass, silicon, silver or copper -- to one buyer. Live
certificates (issued plus confirmed) for a material may never
exceed what verified recovery runs at the plant actually
recovered of that material, so the same glass cannot be sold
twice and silver cannot be certified out of thin air.
Confirmation is second-person, dated no earlier than issue.
Verified recovery, live certified mass and remaining headroom
for the material are derived from run and certificate rows,
never typed.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import pvre_plants as plants
from solvara import pvre_runs as runs
from solvara.entity_decisions import dated_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_positive

CERT_STATUSES = ("issued", "confirmed", "void")
CERT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "issued": ("confirmed", "void"),
    "confirmed": (),
    "void": (),
}

_SELECT = (
    "SELECT pvre_certs.*, pvre_plants.code AS plant_code,"
    " pvre_plants.status AS plant_status,"
    " sites.code AS site_code FROM pvre_certs"
    " JOIN pvre_plants ON pvre_plants.id = pvre_certs.plant_id"
    " JOIN sites ON sites.id = pvre_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "material",
    "buyer_ref",
    "issued_on",
    "mass_g",
    entity.kg_field("mass_kg", "mass_g"),
    entity.tonnes_field("mass_tonnes", "mass_g"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
cert_row = entity.row_lookup(_SELECT, "pvre_certs", "offtake certificate", "pvre_cert_not_found")


def material_totals(store: Store, plant_id: object, material: str) -> Row:
    """Verified recovered and live certified mass for one material."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COALESCE(SUM(CASE ?"
            "     WHEN 'glass' THEN r.glass_g"
            "     WHEN 'silicon' THEN r.silicon_g"
            "     WHEN 'silver' THEN r.silver_g"
            "     ELSE r.copper_g END), 0) FROM pvre_runs r"
            "   JOIN pvre_batches b ON b.id = r.batch_id"
            "   WHERE b.plant_id = ? AND r.status = 'verified')"
            "   AS verified_recovered_g,"
            " (SELECT COALESCE(SUM(mass_g), 0) FROM pvre_certs"
            "   WHERE plant_id = ? AND material = ? AND status <> 'void')"
            "   AS certified_live_g,"
            " (SELECT COALESCE(SUM(mass_g), 0) FROM pvre_certs"
            "   WHERE plant_id = ? AND material = ?"
            "   AND status = 'confirmed') AS certified_confirmed_g",
            (material, plant_id, plant_id, material, plant_id, material),
        )
    )


def present_cert(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = material_totals(store, row["plant_id"], str(row["material"]))
    presented.update(
        entity.int_totals(
            totals, "verified_recovered_g", "certified_live_g", "certified_confirmed_g"
        )
    )
    presented["headroom_g"] = int(totals["verified_recovered_g"]) - int(totals["certified_live_g"])
    presented["certified_bp_of_recovered"] = ratio_bp(
        int(totals["certified_live_g"]), int(totals["verified_recovered_g"])
    )
    presented["plant_status"] = row["plant_status"]
    return presented


get_cert = entity.derived_presenter(cert_row, present_cert)
list_certs = entity.presenting_lister(
    "list_certs",
    _SELECT,
    _SPEC,
    "pvre_certs.issued_on, pvre_certs.code",
    (
        ("plant_code", "pvre_plants.code", validate.optional_code),
        ("material", "pvre_certs.material", validate.choice_filter(runs.MATERIALS, "material")),
        ("status", "pvre_certs.status", validate.choice_filter(CERT_STATUSES, "status")),
    ),
    get_cert,
)


def add_cert(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    material: str,
    buyer_ref: str,
    issued_on: str,
    mass_g: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    material = validate.require_choice(material, runs.MATERIALS, "material")
    buyer_ref = validate.require_name(buyer_ref, "buyer_ref", max_len=80)
    require_positive(mass_g, "mass")
    issued = parse_day(issued_on, "issued_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = plants.require_open_plant(store, plant_code)
        if plant["status"] not in ("operating", "suspended"):
            raise errors.ConflictError(
                f"PV recycling plant {plant_code} is {plant['status']};"
                " certificates need an operating or suspended plant",
                code="pvre_plant_not_operating",
            )
        if issued < str(plant["starts_on"]):
            raise errors.ValidationError(
                f"issued_on {issued} precedes plant starts_on {plant['starts_on']}",
                code="pvre_cert_before_plant_start",
            )
        totals = material_totals(store, plant["id"], material)
        if int(totals["certified_live_g"]) + mass_g > int(totals["verified_recovered_g"]):
            raise errors.ConflictError(
                f"certified {material} would exceed verified recovered"
                f" {material} at {plant_code}",
                code="pvre_cert_above_recovered",
            )
        return entity.create_row(
            store,
            actor,
            table="pvre_certs",
            label="offtake certificate",
            values={
                "code": code,
                "plant_id": plant["id"],
                "material": material,
                "buyer_ref": buyer_ref,
                "issued_on": issued,
                "mass_g": mass_g,
                "status": "issued",
                "confirmed_by": None,
                "confirmed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="pvrecert.add",
            entity="pvre_cert",
            detail=f"{material} {mass_g}g to {buyer_ref} at {plant_code}",
            present_row=lambda s, c: get_cert(s, c),
        )


_CERT_DECISION = entity.DatedDecision(
    anchor_column="issued_on",
    audit_action="pvrecert.status",
    before_code="pvre_cert_confirmed_before_issued",
    by_column="confirmed_by",
    date_label="confirmed_on",
    decisive="confirmed",
    entity="pvre_cert",
    label="offtake certificate",
    message="offtake certificate {code} was recorded by {actor};"
    " a second person must confirm it",
    on_column="confirmed_on",
    table="pvre_certs",
    transitions=CERT_TRANSITIONS,
)
set_cert_status = dated_status_setter(
    CERT_STATUSES, lookup=cert_row, get_one=get_cert, decision=_CERT_DECISION
)
