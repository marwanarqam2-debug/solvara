"""Brine fields: the reservoir and plant lithium is drawn from.

A field fixes what every batch, assay and product lot is judged
against: the reservoir, the extraction technology, the design
brine flow, the expected feed grade and the recovery target.
Direct lithium extraction (adsorption, ion exchange, membrane)
returns most brine to the reservoir; evaporation and precipitation
lose more of it, which the batch reinjection ratio later exposes.
A field moves planned -> commissioning -> operating, may suspend
and resume, and decommissions only once no batch or assay is left
unverified, so the record of what was taken out of the reservoir
is never closed over an unproven figure. Nameplate lithium output
derives from design flow, feed grade and recovery target, never
from a typed production claim.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import optional_day
from solvara.units import half_up_div, require_positive, require_threshold_bp

TECHNOLOGIES = (
    "dle_adsorption",
    "dle_ion_exchange",
    "dle_membrane",
    "evaporation",
    "precipitation",
)
DLE_TECHNOLOGIES = ("dle_adsorption", "dle_ion_exchange", "dle_membrane")
FIELD_STATUSES = (
    "planned",
    "commissioning",
    "operating",
    "suspended",
    "decommissioned",
)
FIELD_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("commissioning", "decommissioned"),
    "commissioning": ("operating", "suspended", "decommissioned"),
    "operating": ("suspended", "decommissioned"),
    "suspended": ("operating", "decommissioned"),
    "decommissioned": (),
}

_SELECT = (
    "SELECT glith_fields.*, sites.code AS site_code FROM glith_fields"
    " JOIN sites ON sites.id = glith_fields.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "reservoir",
    "technology",
    "design_flow_litres_day",
    "feed_grade_mg_l",
    "recovery_target_bp",
    entity.bp_field("recovery_target_percent", "recovery_target_bp"),
    "commissioned_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
field_row = entity.row_lookup(
    _SELECT, "glith_fields", "brine field", "glith_field_not_found"
)


def present_field(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    # Litres/day x mg/L is mg/day of lithium in the feed; the
    # recovery target takes its share, expressed in grams/day.
    feed_mg_day = int(row["design_flow_litres_day"]) * int(row["feed_grade_mg_l"])
    presented["feed_lithium_grams_day"] = half_up_div(feed_mg_day, 1000)
    presented["nameplate_grams_day"] = half_up_div(
        feed_mg_day * int(row["recovery_target_bp"]), 1000 * 10000
    )
    presented["direct_extraction"] = row["technology"] in DLE_TECHNOLOGIES
    return presented


get_field = entity.derived_presenter(field_row, present_field)
list_fields = entity.presenting_lister(
    "list_fields",
    _SELECT,
    _SPEC,
    "glith_fields.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "glith_fields.status",
            validate.choice_filter(FIELD_STATUSES, "status"),
        ),
        (
            "technology",
            "glith_fields.technology",
            validate.choice_filter(TECHNOLOGIES, "technology"),
        ),
    ),
    get_field,
)


def require_field(store: Store, code: str) -> Row:
    """Field row for a child record; decommissioned fields take none."""
    row = field_row(store, code)
    if row["status"] == "decommissioned":
        raise errors.ConflictError(
            f"brine field {code} is decommissioned", code="glith_field_decommissioned"
        )
    return row


def add_field(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    reservoir: str,
    technology: str,
    design_flow_litres_day: int,
    feed_grade_mg_l: int,
    recovery_target_bp: int,
    commissioned_on: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    reservoir = validate.require_name(reservoir, "reservoir")
    technology = validate.require_choice(technology, TECHNOLOGIES, "technology")
    require_positive(design_flow_litres_day, "design_flow")
    require_positive(feed_grade_mg_l, "feed_grade")
    require_threshold_bp(recovery_target_bp, "recovery_target")
    commissioned = optional_day(commissioned_on, "commissioned_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="glith_fields",
            label="brine field",
            values={
                "code": code,
                "site_id": site["id"],
                "reservoir": reservoir,
                "technology": technology,
                "design_flow_litres_day": design_flow_litres_day,
                "feed_grade_mg_l": feed_grade_mg_l,
                "recovery_target_bp": recovery_target_bp,
                "commissioned_on": commissioned,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="glithfield.add",
            entity="glith_field",
            detail=f"{technology} {reservoir} {feed_grade_mg_l}mg/L",
            present_row=lambda s, c: get_field(s, c),
        )


def _unverified_counts(store: Store, field_id: object) -> Row:
    row = store.fetch_one(
        "SELECT"
        " (SELECT COUNT(*) FROM glith_batches"
        "   WHERE field_id = ? AND status = 'recorded') AS open_batches,"
        " (SELECT COUNT(*) FROM glith_assays"
        "   WHERE field_id = ? AND status = 'recorded') AS open_assays,"
        " (SELECT COUNT(*) FROM glith_products"
        "   JOIN glith_batches ON glith_batches.id = glith_products.batch_id"
        "   WHERE glith_batches.field_id = ?"
        "   AND glith_products.status = 'stored') AS stored_products",
        (field_id, field_id, field_id),
    )
    return entity.require_written(row)  # aggregate always returns one row


def set_field_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, FIELD_STATUSES, "status")

    def guard(row: Row) -> None:
        if target in ("operating", "suspended") and row["commissioned_on"] is None:
            raise errors.ConflictError(
                f"brine field {code} has no commissioned_on date",
                code="glith_field_not_commissioned",
            )
        if target == "decommissioned":
            counts = _unverified_counts(store, row["id"])
            if int(counts["open_batches"]) or int(counts["open_assays"]):
                raise errors.ConflictError(
                    f"brine field {code} still has unverified batches or assays",
                    code="glith_records_unverified",
                )
            if int(counts["stored_products"]):
                raise errors.ConflictError(
                    f"brine field {code} still holds stored product lots",
                    code="glith_product_stored",
                )

    entity.lifecycle_status(
        store,
        actor,
        table="glith_fields",
        label="brine field",
        lookup=field_row,
        code=code,
        target=target,
        transitions=FIELD_TRANSITIONS,
        audit_action="glithfield.status",
        entity="glith_field",
        spec=_SPEC,
        guard=guard,
    )
    return get_field(store, code)
