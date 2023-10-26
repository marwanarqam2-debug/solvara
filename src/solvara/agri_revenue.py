"""Landowner revenue share for dual-use plots.

Each settlement covers one period on one plot: the energy revenue
and the crop/livestock revenue are stated in exact cents, the
landowner's share is snapshotted from the plot at creation (so a
later renegotiation never rewrites a drafted period), and the due
amount is derived once with the shared half-up rule and stored with
its inputs. Confirmation is a second-person decision after the
period ends; settlement is a further second-person step — neither
the creator nor the confirmer may settle — so money owed to the
landowner always passes three hands. Periods on one plot may not
overlap unless voided.
"""

from __future__ import annotations

from solvara import agrivoltaics, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, require_non_negative

SHARE_STATUSES = ("draft", "confirmed", "settled", "void")
SHARE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": ("settled", "void"),
    "settled": (),
    "void": (),
}

_SELECT = (
    "SELECT revenue_shares.*, dual_use_plots.code AS plot_code,"
    " dual_use_plots.landowner AS landowner,"
    " land_parcels.code AS parcel_code, sites.code AS site_code"
    " FROM revenue_shares"
    " JOIN dual_use_plots ON dual_use_plots.id = revenue_shares.plot_id"
    " JOIN land_parcels ON land_parcels.id = dual_use_plots.parcel_id"
    " JOIN sites ON sites.id = land_parcels.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("plot", "plot_code"),
    ("parcel", "parcel_code"),
    ("site", "site_code"),
    "landowner",
    "period_start",
    "period_end",
    "gross_revenue_cents",
    entity.cents_field("gross_revenue", "gross_revenue_cents"),
    "crop_revenue_cents",
    entity.cents_field("crop_revenue", "crop_revenue_cents"),
    "share_bp",
    entity.bp_field("share_percent", "share_bp"),
    "landowner_due_cents",
    entity.cents_field("landowner_due", "landowner_due_cents"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    "settled_by",
    "settled_on",
    *entity.SPEC_TAIL,
)
share_row = entity.row_lookup(_SELECT, "revenue_shares", "revenue share")


def landowner_due_cents(gross_cents: int, crop_cents: int, share_bp: int) -> int:
    """The landowner's share of total revenue, half-up to whole cents."""
    return half_up_div((gross_cents + crop_cents) * share_bp, 10_000)


def present_share(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    total = int(row["gross_revenue_cents"]) + int(row["crop_revenue_cents"])
    presented["total_revenue_cents"] = total
    presented["operator_retained_cents"] = total - int(row["landowner_due_cents"])
    presented["period_days"] = (
        parse_day(str(row["period_end"])) - parse_day(str(row["period_start"]))
    ).days
    presented["outstanding_cents"] = (
        int(row["landowner_due_cents"]) if row["status"] == "confirmed" else 0
    )
    return presented


get_share = entity.derived_presenter(share_row, present_share)

list_shares = entity.presenting_lister(
    "list_shares",
    _SELECT,
    _SPEC,
    "revenue_shares.period_start, revenue_shares.code",
    (
        ("plot_code", "dual_use_plots.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "revenue_shares.status", validate.choice_filter(SHARE_STATUSES, "status")),
        ("landowner", "dual_use_plots.landowner", validate.name_filter("landowner", max_len=120)),
    ),
    get_share,
)


def add_share(
    store: Store,
    actor: str,
    *,
    code: str,
    plot_code: str,
    period_start: str,
    period_end: str,
    gross_revenue_cents: int,
    crop_revenue_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    start = parse_day(period_start, "period_start")
    end = parse_day(period_end, "period_end")
    if end <= start:
        raise errors.ValidationError(
            f"period_end {end} must be after period_start {start}", code="bad_period"
        )
    require_non_negative(gross_revenue_cents, "gross_revenue")
    require_non_negative(crop_revenue_cents, "crop_revenue")
    if gross_revenue_cents + crop_revenue_cents == 0:
        raise errors.ValidationError(
            "a revenue-share period with no revenue settles nothing",
            code="zero_revenue",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plot = agrivoltaics.require_live_plot(store, plot_code)
        clash = store.fetch_one(
            "SELECT code FROM revenue_shares WHERE plot_id = ? AND status != 'void'"
            " AND period_start < ? AND ? < period_end ORDER BY code LIMIT 1",
            (plot["id"], end.isoformat(), start.isoformat()),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"revenue period overlaps share {clash['code']} on plot {plot_code}",
                code="share_overlap",
            )
        share_bp = int(plot["revenue_share_bp"])
        due = landowner_due_cents(gross_revenue_cents, crop_revenue_cents, share_bp)
        return entity.create_row(
            store,
            actor,
            table="revenue_shares",
            label="revenue share",
            values={
                "code": code,
                "plot_id": plot["id"],
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "gross_revenue_cents": gross_revenue_cents,
                "crop_revenue_cents": crop_revenue_cents,
                "share_bp": share_bp,
                "landowner_due_cents": due,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="revshare.add",
            entity="revenue_share",
            detail=f"{start}..{end} on {plot_code} due {due} cents to {plot['landowner']}",
            present_row=lambda s, c: get_share(s, c),
        )


def set_share_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person) -> settled (third hand)."""
    target = validate.require_choice(status, SHARE_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else None
    with store.transaction():
        row = share_row(store, code)
        entity.check_transition(
            "revenue share", code, str(row["status"]), target, SHARE_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"revenue share {code} was recorded by {actor};"
                " a second person must confirm the settlement",
            )
            confirmed_on = day or str(row["period_end"])
            if confirmed_on < str(row["period_end"]):
                raise errors.ValidationError(
                    f"confirmed_on {confirmed_on} precedes period_end {row['period_end']}",
                    code="confirmed_before_period_end",
                )
            extra = {"confirmed_by": actor, "confirmed_on": confirmed_on}
        if target == "settled":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"revenue share {code} was recorded by {actor};" " a second person must settle it",
            )
            entity.require_second_person(
                row["confirmed_by"],
                actor,
                f"revenue share {code} was confirmed by {actor};" " settlement needs a third hand",
            )
            settled_on = day or str(row["confirmed_on"])
            if settled_on < str(row["confirmed_on"]):
                raise errors.ValidationError(
                    f"settled_on {settled_on} precedes confirmed_on {row['confirmed_on']}",
                    code="settled_before_confirmed",
                )
            extra = {"settled_by": actor, "settled_on": settled_on}
        entity.apply_status_change(
            store,
            actor,
            table="revenue_shares",
            label="revenue share",
            row=row,
            target=target,
            transitions=SHARE_TRANSITIONS,
            audit_action="revshare.status",
            entity="revenue_share",
            extra=extra,
        )
        return get_share(store, code)
