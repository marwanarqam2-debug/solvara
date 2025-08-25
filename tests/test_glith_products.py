"""Brine assays and product lots: chemistry and lithium balance."""

from __future__ import annotations

from tests.conftest import Runner, err, ok
from tests.test_glith_fields import add_batch, operating_field, verified_batch

ASSAY = (
    "glithassay add {code} --field {field} --sampled-on {sampled}"
    " --lithium-mg-l {lithium} --magnesium-mg-l {magnesium}"
    " --calcium-mg-l {calcium} --silica-mg-l {silica}"
    " --boron-mg-l {boron} --method {method}"
)
PRODUCT = (
    "glithproduct add {code} --batch {batch} --compound {compound}"
    " --mass-kg {mass} --purity-percent {purity}"
)


def add_assay(run: Runner, code: str = "GA-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "field": "GF-01",
        "sampled": "2026-02-01",
        "lithium": "200",
        "magnesium": "400",
        "calcium": "1000",
        "silica": "50",
        "boron": "10",
        "method": "icp_ms",
    }
    fields.update(over)
    return ok(run, ASSAY.format(**fields))["glith_assay"]


def verified_assay(run: Runner, code: str = "GA-01", **over: str) -> None:
    add_assay(run, code=code, **over)
    ok(run, f"glithassay status {code} verified --on 2026-02-02", actor="qa.lead")


def add_product(run: Runner, code: str = "GP-01", **over: str) -> dict:  # type: ignore[type-arg]
    fields = {
        "code": code,
        "batch": "GB-01",
        "compound": "carbonate",
        "mass": "800",
        "purity": "99",
    }
    fields.update(over)
    return ok(run, PRODUCT.format(**fields))["glith_product"]


def test_assay_ratios_and_grade_class(seeded: Runner) -> None:
    operating_field(seeded)
    assay = add_assay(seeded)
    assert assay["mg_li_ratio_milli"] == 2000
    assert assay["ca_li_ratio_milli"] == 5000
    assert assay["grade_class"] == "medium"
    assert assay["grade_vs_design_bp"] == 10000
    assert assay["difficult_chemistry"] is False
    hard = add_assay(seeded, code="GA-02", lithium="100", magnesium="900", method="aas")
    assert hard["mg_li_ratio_milli"] == 9000
    assert hard["grade_class"] == "low" and hard["difficult_chemistry"] is True
    rich = add_assay(seeded, code="GA-03", lithium="500", magnesium="100")
    assert rich["grade_class"] == "high"
    listed = ok(seeded, "glithassay list --field GF-01 --method icp_ms")
    assert [row["code"] for row in listed["glith_assays"]] == ["GA-01", "GA-03"]


def test_assay_state_and_second_person(seeded: Runner) -> None:
    operating_field(seeded)
    early = ASSAY.format(
        code="GA-01",
        field="GF-01",
        sampled="2025-12-31",
        lithium="200",
        magnesium="400",
        calcium="1000",
        silica="50",
        boron="10",
        method="icp_ms",
    )
    assert err(seeded, early) == "glith_sampled_before_commissioning"
    add_assay(seeded)
    assert err(seeded, "glithassay status GA-01 verified --on 2026-02-02") != ""
    verified = ok(seeded, "glithassay status GA-01 verified --on 2026-02-02", actor="qa.lead")[
        "glith_assay"
    ]
    assert verified["verified_by"] == "qa.lead"
    assert err(seeded, "glithassay status GA-01 void") != ""


def test_product_lithium_content_and_lce(seeded: Runner) -> None:
    operating_field(seeded)
    verified_batch(seeded)
    product = add_product(seeded)
    # 800 kg carbonate at 99% purity holds 792/5.323 kg of lithium.
    assert product["lithium_grams"] == 148_788
    assert product["lce_grams"] == 791_999
    assert product["batch_recovered_grams"] == 170_000
    assert product["status"] == "stored" and product["buyer"] is None
    listed = ok(seeded, "glithproduct list --batch GB-01 --compound carbonate")
    assert [row["code"] for row in listed["glith_products"]] == ["GP-01"]
    by_field = ok(seeded, "glithproduct list --field GF-01")
    assert [row["code"] for row in by_field["glith_products"]] == ["GP-01"]


def test_product_capped_by_recovered_lithium(seeded: Runner) -> None:
    operating_field(seeded)
    verified_batch(seeded)
    add_product(seeded)
    # Only ~21.2 kg of lithium remains undrawn in the batch.
    over = PRODUCT.format(
        code="GP-02",
        batch="GB-01",
        compound="carbonate",
        mass="200",
        purity="99",
    )
    assert err(seeded, over) == "glith_product_above_recovery"
    # Voiding the stored lot returns its lithium to the balance.
    ok(seeded, "glithproduct status GP-01 void")
    replacement = add_product(seeded, code="GP-02", mass="200")
    assert replacement["lithium_grams"] == 37_197


def test_product_needs_verified_batch(seeded: Runner) -> None:
    operating_field(seeded)
    add_batch(seeded)
    unverified = PRODUCT.format(
        code="GP-01",
        batch="GB-01",
        compound="carbonate",
        mass="800",
        purity="99",
    )
    assert err(seeded, unverified) == "glith_batch_not_verified"
    ok(seeded, "glithbatch status GB-01 void")
    assert err(seeded, unverified) == "glith_batch_void"


def test_product_shipping_needs_buyer_and_date(seeded: Runner) -> None:
    operating_field(seeded)
    verified_batch(seeded)
    add_product(seeded)
    assert (
        err(seeded, "glithproduct status GP-01 shipped --on 2026-02-10") == "glith_buyer_required"
    )
    assert (
        err(
            seeded,
            "glithproduct status GP-01 shipped --buyer CellCo --on 2026-01-15",
        )
        == "glith_shipped_before_run"
    )
    shipped = ok(
        seeded,
        "glithproduct status GP-01 shipped --buyer CellCo --on 2026-02-10",
    )["glith_product"]
    assert shipped["buyer"] == "CellCo" and shipped["shipped_on"] == "2026-02-10"
    # Shipped lots cannot void; they deliver.
    assert err(seeded, "glithproduct status GP-01 void") != ""
    ok(seeded, "glithproduct status GP-01 delivered")
    assert err(seeded, "glithproduct status GP-01 shipped") != ""


def test_decommission_refused_over_stored_product(seeded: Runner) -> None:
    operating_field(seeded)
    verified_batch(seeded)
    add_product(seeded)
    assert err(seeded, "glithfield status GF-01 decommissioned") == ("glith_product_stored")
    ok(seeded, "glithproduct status GP-01 void")
    ok(seeded, "glithfield status GF-01 decommissioned")
