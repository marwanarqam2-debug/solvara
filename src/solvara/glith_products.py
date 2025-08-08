"""Product lots: recovered lithium turned into a saleable compound.

A lot draws on one verified extraction batch and states the
compound made from it -- carbonate, hydroxide, chloride or metal
-- its mass and purity. The lithium inside the lot derives from
the compound's stoichiometric factor (carbonate is the familiar
lithium-carbonate-equivalent, about 5.323 kg per kg of lithium),
and the lots drawn on a batch may never together contain more
lithium than the batch recovered, so product cannot be conjured
from brine that yielded less. Lots sit stored, ship to a named
buyer on a stated date, then deliver; a stored lot may void,
which returns its lithium to the batch's undrawn balance.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import glith_batches as batches
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import half_up_div, ratio_bp, require_positive, require_threshold_bp

COMPOUNDS = ("carbonate", "hydroxide", "chloride", "metal")
# Grams of compound per gram of contained lithium, in milliunits:
# Li2CO3 5.323, LiOH.H2O 6.046, LiCl 6.108, metal 1.000.
COMPOUND_FACTOR_MILLI = {
    "carbonate": 5323,
    "hydroxide": 6046,
    "chloride": 6108,
    "metal": 1000,
}
PRODUCT_STATUSES = ("stored", "shipped", "delivered", "void")
PRODUCT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "stored": ("shipped", "void"),
    "shipped": ("delivered",),
    "delivered": (),
    "void": (),
}

_SELECT = (
    "SELECT glith_products.*, glith_batches.code AS batch_code,"
    " glith_batches.recovered_grams AS batch_recovered_grams,"
    " glith_batches.run_on AS batch_run_on,"
    " glith_fields.code AS field_code"
    " FROM glith_products"
    " JOIN glith_batches ON glith_batches.id = glith_products.batch_id"
    " JOIN glith_fields ON glith_fields.id = glith_batches.field_id"
)
_SPEC: entity.Spec = (
    "code",
    ("batch", "batch_code"),
    ("field", "field_code"),
    "compound",
    "mass_grams",
    entity.kg_field("mass_kg", "mass_grams"),
    "purity_bp",
    entity.bp_field("purity_percent", "purity_bp"),
    "buyer",
    "shipped_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
product_row = entity.row_lookup(
    _SELECT, "glith_products", "product lot", "glith_product_not_found"
)


def lithium_grams(compound: str, mass_grams: int, purity_bp: int) -> int:
    """Lithium contained in a lot, from mass, purity and factor."""
    pure = half_up_div(mass_grams * purity_bp, 10000)
    return half_up_div(pure * 1000, COMPOUND_FACTOR_MILLI[compound])


def present_product(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    contained = lithium_grams(
        str(row["compound"]), int(row["mass_grams"]), int(row["purity_bp"])
    )
    presented["lithium_grams"] = contained
    # Lithium carbonate equivalent of the contained lithium.
    presented["lce_grams"] = half_up_div(contained * 5323, 1000)
    presented["batch_recovered_grams"] = int(row["batch_recovered_grams"])
    presented["batch_share_bp"] = ratio_bp(
        contained, int(row["batch_recovered_grams"])
    )
    return presented


get_product = entity.derived_presenter(product_row, present_product)
list_products = entity.presenting_lister(
    "list_products",
    _SELECT,
    _SPEC,
    "glith_products.code",
    (
        ("batch_code", "glith_batches.code", validate.optional_code),
        ("field_code", "glith_fields.code", validate.optional_code),
        (
            "status",
            "glith_products.status",
            validate.choice_filter(PRODUCT_STATUSES, "status"),
        ),
        (
            "compound",
            "glith_products.compound",
            validate.choice_filter(COMPOUNDS, "compound"),
        ),
    ),
    get_product,
)


def _drawn_grams(store: Store, batch_id: object) -> int:
    rows = store.fetch_all(
        "SELECT compound, mass_grams, purity_bp FROM glith_products"
        " WHERE batch_id = ? AND status <> 'void'",
        (batch_id,),
    )
    return sum(
        lithium_grams(str(r["compound"]), int(r["mass_grams"]), int(r["purity_bp"]))
        for r in rows
    )


def add_product(
    store: Store,
    actor: str,
    *,
    code: str,
    batch_code: str,
    compound: str,
    mass_grams: int,
    purity_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    compound = validate.require_choice(compound, COMPOUNDS, "compound")
    require_positive(mass_grams, "mass")
    require_threshold_bp(purity_bp, "purity")
    contained = lithium_grams(compound, mass_grams, purity_bp)
    if contained <= 0:
        raise errors.ValidationError(
            "lot contains no measurable lithium", code="glith_product_empty"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        batch = batches.require_batch(store, batch_code)
        if batch["status"] != "verified":
            raise errors.ConflictError(
                f"extraction batch {batch_code} is {batch['status']};"
                " product needs a verified batch",
                code="glith_batch_not_verified",
            )
        drawn = _drawn_grams(store, batch["id"])
        recovered = int(batch["recovered_grams"])
        if drawn + contained > recovered:
            raise errors.ValidationError(
                f"lots would contain {drawn + contained}g of lithium;"
                f" batch {batch_code} recovered {recovered}g",
                code="glith_product_above_recovery",
            )
        return entity.create_row(
            store,
            actor,
            table="glith_products",
            label="product lot",
            values={
                "code": code,
                "batch_id": batch["id"],
                "compound": compound,
                "mass_grams": mass_grams,
                "purity_bp": purity_bp,
                "buyer": None,
                "shipped_on": None,
                "status": "stored",
                "created_by": actor,
                "note": note,
            },
            audit_action="glithproduct.add",
            entity="glith_product",
            detail=f"{batch_code} {compound} {mass_grams}g",
            present_row=lambda s, c: get_product(s, c),
        )


def set_product_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    on: str | None = None,
    buyer: str | None = None,
) -> Payload:
    target = validate.require_choice(status, PRODUCT_STATUSES, "status")
    with store.transaction():
        row = product_row(store, code)
        extra: dict[str, object] = {}
        if target == "shipped":
            if not buyer:
                raise errors.ValidationError(
                    "shipping needs a named buyer", code="glith_buyer_required"
                )
            shipped = day_or_today(on, "shipped_on")
            if shipped < str(row["batch_run_on"]):
                raise errors.ValidationError(
                    "shipped_on precedes the batch run_on date",
                    code="glith_shipped_before_run",
                )
            extra = {
                "buyer": validate.require_name(buyer, "buyer"),
                "shipped_on": shipped,
            }
        entity.apply_status_change(
            store,
            actor,
            table="glith_products",
            label="product lot",
            row=row,
            target=target,
            transitions=PRODUCT_TRANSITIONS,
            audit_action="glithproduct.status",
            entity="glith_product",
            extra=extra,
        )
    return get_product(store, code)
