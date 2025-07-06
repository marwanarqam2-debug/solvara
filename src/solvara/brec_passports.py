"""Battery passports: one physical battery followed by serial.

A passport fixes what every later traceability record is judged
against: chemistry, manufacturer and model, manufacture date,
nominal energy, mass and state of health at retirement. The serial
is unique across the fleet, so the same pack cannot enter the
recycling chain twice under two codes. A passport moves registered
-> retired -> collected -> processing -> recycled -> closed, with
quarantine reachable from any live state and release back to
retired or collected. Marking recycled needs a verified processing
lot, and closing is refused while a custody transfer is still
dispatched, a lot or assay is unverified, or no verified assay
proves metal was actually recovered. Residual energy and specific
energy derive from the stored nominal energy, state of health and
mass, never from typed figures.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import optional_day, parse_day
from solvara.units import half_up_div, require_bp, require_positive

CHEMISTRIES = (
    "lfp",
    "nmc",
    "nca",
    "lmo",
    "lto",
    "lead_acid",
    "sodium_ion",
)
PASSPORT_STATUSES = (
    "registered",
    "retired",
    "collected",
    "processing",
    "recycled",
    "quarantined",
    "closed",
)
PASSPORT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "registered": ("retired", "quarantined"),
    "retired": ("collected", "quarantined"),
    "collected": ("processing", "quarantined"),
    "processing": ("recycled", "quarantined"),
    "recycled": ("closed", "quarantined"),
    "quarantined": ("retired", "collected"),
    "closed": (),
}

_SELECT = (
    "SELECT brec_passports.*, sites.code AS site_code FROM brec_passports"
    " JOIN sites ON sites.id = brec_passports.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "serial",
    "chemistry",
    "manufacturer",
    "model",
    "manufactured_on",
    "nominal_wh",
    entity.kwh_field("nominal_kwh", "nominal_wh"),
    "mass_grams",
    entity.kg_field("mass_kg", "mass_grams"),
    "soh_bp",
    entity.bp_field("soh_percent", "soh_bp"),
    "retired_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
passport_row = entity.row_lookup(
    _SELECT, "brec_passports", "battery passport", "brec_passport_not_found"
)


def present_passport(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    nominal = int(row["nominal_wh"])
    presented["residual_wh"] = half_up_div(nominal * int(row["soh_bp"]), 10000)
    presented["specific_energy_wh_per_kg_milli"] = half_up_div(
        nominal * 1_000_000, int(row["mass_grams"])
    )
    return presented


get_passport = entity.derived_presenter(passport_row, present_passport)
list_passports = entity.presenting_lister(
    "list_passports",
    _SELECT,
    _SPEC,
    "brec_passports.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "brec_passports.status", validate.choice_filter(PASSPORT_STATUSES, "status")),
        (
            "chemistry",
            "brec_passports.chemistry",
            validate.choice_filter(CHEMISTRIES, "chemistry"),
        ),
    ),
    get_passport,
)


def require_passport(store: Store, code: str) -> Row:
    """Passport row for a child record; closed passports take none."""
    row = passport_row(store, code)
    if row["status"] == "closed":
        raise errors.ConflictError(
            f"battery passport {code} is closed", code="brec_passport_closed"
        )
    return row


def add_passport(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    serial: str,
    chemistry: str,
    manufacturer: str,
    model: str,
    manufactured_on: str,
    nominal_wh: int,
    mass_grams: int,
    soh_bp: int,
    retired_on: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    serial = validate.require_name(serial, "serial")
    chemistry = validate.require_choice(chemistry, CHEMISTRIES, "chemistry")
    manufacturer = validate.require_name(manufacturer, "manufacturer")
    model = validate.require_name(model, "model")
    manufactured = parse_day(manufactured_on, "manufactured_on").isoformat()
    require_positive(nominal_wh, "nominal_energy")
    require_positive(mass_grams, "mass")
    require_bp(soh_bp, "state_of_health")
    retired = optional_day(retired_on, "retired_on")
    if retired is not None and retired < manufactured:
        raise errors.ValidationError(
            "retired_on precedes manufactured_on", code="brec_retired_before_manufacture"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM brec_passports WHERE serial = ?", (serial,)
        )
        if clash is not None:
            raise errors.ConflictError(
                f"serial {serial} already carries passport {clash['code']}",
                code="brec_serial_taken",
            )
        return entity.create_row(
            store,
            actor,
            table="brec_passports",
            label="battery passport",
            values={
                "code": code,
                "site_id": site["id"],
                "serial": serial,
                "chemistry": chemistry,
                "manufacturer": manufacturer,
                "model": model,
                "manufactured_on": manufactured,
                "nominal_wh": nominal_wh,
                "mass_grams": mass_grams,
                "soh_bp": soh_bp,
                "retired_on": retired,
                "status": "registered",
                "created_by": actor,
                "note": note,
            },
            audit_action="brecpassport.add",
            entity="brec_passport",
            detail=f"{chemistry} serial {serial} {mass_grams}g",
            present_row=lambda s, c: get_passport(s, c),
        )


def _open_counts(store: Store, passport_id: object) -> Row:
    row = store.fetch_one(
        "SELECT"
        " (SELECT COUNT(*) FROM brec_transfers"
        "   WHERE passport_id = ? AND status = 'dispatched') AS dispatched,"
        " (SELECT COUNT(*) FROM brec_lots"
        "   WHERE passport_id = ? AND status = 'recorded') AS open_lots,"
        " (SELECT COUNT(*) FROM brec_lots"
        "   WHERE passport_id = ? AND status = 'verified') AS verified_lots,"
        " (SELECT COUNT(*) FROM brec_assays"
        "   JOIN brec_lots ON brec_lots.id = brec_assays.lot_id"
        "   WHERE brec_lots.passport_id = ?"
        "   AND brec_assays.status = 'recorded') AS open_assays,"
        " (SELECT COUNT(*) FROM brec_assays"
        "   JOIN brec_lots ON brec_lots.id = brec_assays.lot_id"
        "   WHERE brec_lots.passport_id = ?"
        "   AND brec_assays.status = 'verified') AS verified_assays",
        (passport_id, passport_id, passport_id, passport_id, passport_id),
    )
    assert row is not None  # aggregate always returns one row
    return row


def set_passport_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, PASSPORT_STATUSES, "status")

    def guard(row: Row) -> None:
        if target not in ("registered", "quarantined") and row["retired_on"] is None:
            raise errors.ConflictError(
                f"battery passport {code} has no retired_on date",
                code="brec_passport_not_retired",
            )
        counts = _open_counts(store, row["id"])
        if target == "recycled" and not int(counts["verified_lots"]):
            raise errors.ConflictError(
                f"battery passport {code} has no verified processing lot",
                code="brec_no_verified_lot",
            )
        if target == "closed":
            if int(counts["dispatched"]):
                raise errors.ConflictError(
                    f"battery passport {code} still has a dispatched"
                    " custody transfer",
                    code="brec_transfer_open",
                )
            if int(counts["open_lots"]) or int(counts["open_assays"]):
                raise errors.ConflictError(
                    f"battery passport {code} still has unverified"
                    " lots or assays",
                    code="brec_records_unverified",
                )
            if not int(counts["verified_assays"]):
                raise errors.ConflictError(
                    f"battery passport {code} has no verified assay"
                    " proving recovered metal",
                    code="brec_no_verified_assay",
                )

    entity.lifecycle_status(
        store,
        actor,
        table="brec_passports",
        label="battery passport",
        lookup=passport_row,
        code=code,
        target=target,
        transitions=PASSPORT_TRANSITIONS,
        audit_action="brecpassport.status",
        entity="brec_passport",
        spec=_SPEC,
        guard=guard,
    )
    return get_passport(store, code)
