"""Brine report: every field's yield, chemistry and product.

One batched scan over fields with their verified batches, latest
verified assay and live product lots. A field is a concern (exit
1 through the CLI) when it is operating with no verified batch in
the last ninety days, its verified recovery sits below the field
target, a direct-extraction field returns under ninety percent of
its brine, its latest verified assay is over ninety days old or
shows difficult magnesium chemistry, or product sits stored from
a batch run over ninety days ago. Only verified batches and
assays feed the figures, so unverified claims never flatter a
field. Planned and decommissioned fields report without concerns.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, sites
from solvara.glith_assays import MG_LI_DIFFICULT_MILLI
from solvara.glith_batches import theoretical_grams
from solvara.glith_fields import DLE_TECHNOLOGIES
from solvara.glith_products import lithium_grams
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import half_up_div, ratio_bp

STALE_DAYS = 90
DLE_REINJECTION_FLOOR_BP = 9000


def brine_report(
    store: Store, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    stale_before = (day - timedelta(days=STALE_DAYS)).isoformat()
    rows = store.fetch_all(
        "SELECT glith_fields.id, glith_fields.code,"
        " glith_fields.reservoir, glith_fields.technology,"
        " glith_fields.status, glith_fields.recovery_target_bp,"
        " sites.code AS site_code"
        " FROM glith_fields"
        " JOIN sites ON sites.id = glith_fields.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY glith_fields.code",
        (site_code, site_code),
    )
    field_rows: list[Payload] = []
    for row in rows:
        field_id = row["id"]
        batches = store.fetch_all(
            "SELECT brine_litres, feed_grade_mg_l, recovered_grams,"
            " spent_litres, run_on FROM glith_batches"
            " WHERE field_id = ? AND status = 'verified'",
            (field_id,),
        )
        brine = sum(int(b["brine_litres"]) for b in batches)
        spent = sum(int(b["spent_litres"]) for b in batches)
        theoretical = sum(
            theoretical_grams(int(b["brine_litres"]), int(b["feed_grade_mg_l"]))
            for b in batches
        )
        recovered = sum(int(b["recovered_grams"]) for b in batches)
        latest_batch = max((str(b["run_on"]) for b in batches), default=None)
        assay = store.fetch_one(
            "SELECT sampled_on, lithium_mg_l, magnesium_mg_l"
            " FROM glith_assays"
            " WHERE field_id = ? AND status = 'verified'"
            " ORDER BY sampled_on DESC, id DESC LIMIT 1",
            (field_id,),
        )
        products = store.fetch_all(
            "SELECT glith_products.compound, glith_products.mass_grams,"
            " glith_products.purity_bp, glith_products.status,"
            " glith_batches.run_on AS batch_run_on"
            " FROM glith_products"
            " JOIN glith_batches"
            "   ON glith_batches.id = glith_products.batch_id"
            " WHERE glith_batches.field_id = ?"
            " AND glith_products.status <> 'void'",
            (field_id,),
        )
        product_lithium = sum(
            lithium_grams(str(p["compound"]), int(p["mass_grams"]), int(p["purity_bp"]))
            for p in products
        )
        stored_old = any(
            p["status"] == "stored" and str(p["batch_run_on"]) < stale_before
            for p in products
        )
        status = str(row["status"])
        live = status in ("operating", "suspended")
        recovery_bp = ratio_bp(recovered, theoretical)
        reinjection_bp = ratio_bp(spent, brine)
        mg_li_milli = (
            half_up_div(int(assay["magnesium_mg_l"]) * 1000, int(assay["lithium_mg_l"]))
            if assay is not None
            else None
        )
        no_recent_batch = live and (
            latest_batch is None or latest_batch < stale_before
        )
        below_target = bool(
            live
            and recovery_bp is not None
            and recovery_bp < int(row["recovery_target_bp"])
        )
        poor_reinjection = bool(
            live
            and row["technology"] in DLE_TECHNOLOGIES
            and reinjection_bp is not None
            and reinjection_bp < DLE_REINJECTION_FLOOR_BP
        )
        stale_assay = live and (
            assay is None or str(assay["sampled_on"]) < stale_before
        )
        difficult = bool(
            live and mg_li_milli is not None and mg_li_milli > MG_LI_DIFFICULT_MILLI
        )
        concern = bool(
            no_recent_batch
            or below_target
            or poor_reinjection
            or stale_assay
            or difficult
            or stored_old
        )
        field_rows.append(
            {
                "field": row["code"],
                "site": row["site_code"],
                "reservoir": row["reservoir"],
                "technology": row["technology"],
                "status": status,
                "verified_batches": len(batches),
                "latest_batch_on": latest_batch,
                "brine_litres": brine,
                "spent_litres": spent,
                "reinjection_bp": reinjection_bp,
                "theoretical_grams": theoretical,
                "recovered_grams": recovered,
                "recovery_bp": recovery_bp,
                "recovery_target_bp": int(row["recovery_target_bp"]),
                "latest_assay_on": assay["sampled_on"] if assay else None,
                "latest_grade_mg_l": (
                    int(assay["lithium_mg_l"]) if assay else None
                ),
                "mg_li_ratio_milli": mg_li_milli,
                "product_lots": len(products),
                "product_lithium_grams": product_lithium,
                "undrawn_grams": recovered - product_lithium,
                "no_recent_batch": no_recent_batch,
                "below_target": below_target,
                "poor_reinjection": poor_reinjection,
                "stale_assay": stale_assay,
                "difficult_chemistry": difficult,
                "stored_product_old": stored_old,
                "concern": concern,
            }
        )
    theoretical_total = entity.total_of(field_rows, "theoretical_grams")
    recovered_total = entity.total_of(field_rows, "recovered_grams")
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "field_count": len(field_rows),
        "operating_count": entity.count_where(field_rows, "status", "operating"),
        "concern_count": entity.count_flag(field_rows, "concern"),
        "brine_litres": entity.total_of(field_rows, "brine_litres"),
        "theoretical_grams": theoretical_total,
        "recovered_grams": recovered_total,
        "recovery_bp": ratio_bp(recovered_total, theoretical_total),
        "product_lithium_grams": entity.total_of(
            field_rows, "product_lithium_grams"
        ),
        "has_glith_concern": any(bool(r["concern"]) for r in field_rows),
        "fields": field_rows,
    }
