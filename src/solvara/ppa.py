"""PPA terms and settlement against market prices.

A power purchase agreement already exists as a contract of kind
``ppa``; these terms attach the trading shape to it: a region and
price kind, a floor and cap on the price, the share of metered
export the PPA covers, and whether settlement is physical (the
shared export is paid at the clamped market average) or financial
(a contract for difference: only the gap between the clamped price
and the market average settles, positive when the floor binds,
negative when the cap does). Settlement needs the complete hourly
series and exact cents; a fractional cent is refused.
"""

from __future__ import annotations

from solvara import entity, market, validate
from solvara.contracts import contract_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.units import format_bp, format_price_micro, require_bp

SETTLEMENT_KINDS = ("physical", "financial")

_SELECT = (
    "SELECT ppa_terms.*, contracts.code AS contract_code,"
    " contracts.counterparty, contracts.status AS contract_status,"
    " contracts.starts_on, contracts.ends_on, sites.code AS site_code"
    " FROM ppa_terms"
    " JOIN contracts ON contracts.id = ppa_terms.contract_id"
    " JOIN sites ON sites.id = contracts.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("contract", "contract_code"),
    ("site", "site_code"),
    "counterparty",
    "contract_status",
    "starts_on",
    "ends_on",
    "region",
    "price_kind",
    "floor_micro_cents_per_kwh",
    ("floor_usd_per_kwh", lambda r: format_price_micro(int(r["floor_micro_cents_per_kwh"]))),
    "cap_micro_cents_per_kwh",
    ("cap_usd_per_kwh", lambda r: format_price_micro(int(r["cap_micro_cents_per_kwh"]))),
    "share_bp",
    ("share", lambda r: format_bp(int(r["share_bp"]))),
    "settlement_kind",
    "created_by",
    "note",
)
terms_row = entity.row_lookup(_SELECT, "ppa_terms", "ppa terms")
get_terms = entity.presenter(terms_row, _SPEC)

list_terms = entity.lister(
    "list_terms",
    _SELECT,
    _SPEC,
    "ppa_terms.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("contract_code", "contracts.code", validate.optional_code),
        (
            "region",
            "ppa_terms.region",
            lambda text: market.require_region(text) if text is not None else None,
        ),
        (
            "settlement_kind",
            "ppa_terms.settlement_kind",
            validate.choice_filter(SETTLEMENT_KINDS, "settlement_kind"),
        ),
    ),
)


def add_terms(
    store: Store,
    actor: str,
    *,
    code: str,
    contract_code: str,
    region: str,
    price_kind: str = "day_ahead",
    floor_micro_cents_per_kwh: int,
    cap_micro_cents_per_kwh: int,
    share_bp: int = 10_000,
    settlement_kind: str = "physical",
    note: str = "",
) -> Payload:
    """Attach floor/cap/share terms to one ppa contract, once."""
    code = validate.require_code(code)
    region = market.require_region(region)
    price_kind = validate.require_choice(price_kind, market.PRICE_KINDS, "price_kind")
    settlement_kind = validate.require_choice(settlement_kind, SETTLEMENT_KINDS, "settlement_kind")
    market.require_price_micro(floor_micro_cents_per_kwh, "floor_price")
    market.require_price_micro(cap_micro_cents_per_kwh, "cap_price")
    if cap_micro_cents_per_kwh < floor_micro_cents_per_kwh:
        raise ValidationError(
            "PPA cap price must not be below the floor price", code="bad_price_band"
        )
    require_bp(share_bp, "share", code="share_out_of_range", positive=True)
    note = validate.optional_text(note, "note")
    with store.transaction():
        contract = contract_row(store, contract_code)
        if contract["kind"] != "ppa":
            raise ConflictError(
                f"contract {contract_code} is a {contract['kind']} contract, not a ppa",
                code="contract_not_ppa",
            )
        if contract["status"] in ("expired", "terminated"):
            raise ConflictError(
                f"contract {contract_code} is {contract['status']}",
                code="contract_closed",
            )
        existing = store.fetch_one(
            "SELECT code FROM ppa_terms WHERE contract_id = ?", (contract["id"],)
        )
        if existing is not None:
            raise ConflictError(
                f"contract {contract_code} already has PPA terms {existing['code']}",
                code="ppa_terms_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="ppa_terms",
            label="ppa terms",
            values={
                "code": code,
                "contract_id": contract["id"],
                "region": region,
                "price_kind": price_kind,
                "floor_micro_cents_per_kwh": floor_micro_cents_per_kwh,
                "cap_micro_cents_per_kwh": cap_micro_cents_per_kwh,
                "share_bp": share_bp,
                "settlement_kind": settlement_kind,
                "created_by": actor,
                "note": note,
            },
            audit_action="ppa.add",
            entity="ppa_terms",
            detail=f"{contract_code} {region} {settlement_kind}",
            lookup=terms_row,
            spec=_SPEC,
        )
