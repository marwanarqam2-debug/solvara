"""Charging-session admission: price, pair, connector, reservation.

Split from ``ev_charging`` at the admission seam: everything that
must be true before a session row exists, so ``start_session`` reads
as resolve, check headroom, snapshot, create. Prices snapshot at
start; a connector must be available and inlet-matched; a
reservation must book this vehicle inside its window.
"""

from __future__ import annotations

from solvara.errors import ConflictError, ValidationError
from solvara.ev_connectors import connector_row
from solvara.ev_fleet import live_blocker
from solvara.ev_reservations import reservation_row
from solvara.store import Row, Store
from solvara.units import half_up_div, require_non_negative
from solvara.validate import require_code


def energy_value_milli_cents(wh: int, micro_cents_per_kwh: int) -> int:
    """Exact milli-cents for ``wh`` at a micro-cent price, half-up."""
    return half_up_div(wh * micro_cents_per_kwh, 1_000_000)


def resolve_price(
    store: Store,
    charger: Row,
    starts_stamp: str,
    tariff_code: str | None,
    price_micro: int | None,
) -> tuple[int | None, str, int]:
    """Tariff snapshot or explicit price; exactly one source."""
    if tariff_code and price_micro is not None:
        raise ValidationError(
            "give either a tariff reference or an explicit price, not both",
            code="price_ambiguous",
        )
    if tariff_code:
        tariff = store.fetch_one(
            "SELECT tariffs.*, sites.code AS site_code FROM tariffs"
            " JOIN sites ON sites.id = tariffs.site_id WHERE tariffs.code = ?",
            (require_code(tariff_code, "tariff"),),
        )
        if tariff is None:
            raise ValidationError(f"tariff {tariff_code} not found", code="tariff_not_found")
        if tariff["kind"] != "import":
            raise ValidationError(
                f"tariff {tariff_code} is an {tariff['kind']} tariff; charging buys import",
                code="tariff_wrong_kind",
            )
        if int(tariff["site_id"]) != int(charger["site_id"]):
            raise ValidationError(
                f"tariff {tariff_code} belongs to {tariff['site_code']},"
                f" not the charger site {charger['site_code']}",
                code="tariff_wrong_site",
            )
        if starts_stamp < str(tariff["valid_from"]) or (
            tariff["valid_to"] and starts_stamp >= str(tariff["valid_to"])
        ):
            raise ValidationError(
                f"tariff {tariff_code} is not valid at {starts_stamp}",
                code="tariff_not_valid",
            )
        return int(tariff["id"]), tariff_code, int(tariff["price_micro_cents_per_kwh"])
    if price_micro is None:
        raise ValidationError(
            "a charging price is required (--tariff or --price-usd-per-kwh)",
            code="price_required",
        )
    require_non_negative(price_micro, "price")
    return None, "", price_micro


def require_pair_ready(store: Store, charger: Row, vehicle: Row) -> None:
    if charger["status"] != "available":
        raise ConflictError(
            f"ev charger {charger['code']} is {charger['status']};"
            " only available chargers start sessions",
            code="charger_not_available",
        )
    if vehicle["status"] != "active":
        raise ConflictError(
            f"ev vehicle {vehicle['code']} is {vehicle['status']};" " only active vehicles charge",
            code="vehicle_not_active",
        )
    for column, row, label in (
        ("charger_id", charger, "ev charger"),
        ("vehicle_id", vehicle, "ev vehicle"),
    ):
        blocker = live_blocker(store, column, row["id"])
        if blocker is not None:
            raise ConflictError(
                f"{label} {row['code']} already has live commitment {blocker}",
                code="already_committed",
            )


def resolve_connector(
    store: Store,
    charger: Row,
    vehicle: Row,
    connector_code: str | None,
    reservation: Row | None,
) -> Row | None:
    """Connector for the session: named, or the reservation's."""
    if reservation is not None:
        booked = str(reservation["connector_code"])
        if connector_code is not None and connector_code != booked:
            raise ValidationError(
                f"reservation {reservation['code']} books connector {booked},"
                f" not {connector_code}",
                code="reservation_connector_mismatch",
            )
        connector_code = booked
    if connector_code is None:
        return None
    connector = connector_row(store, connector_code)
    if int(connector["charger_id"]) != int(charger["id"]):
        raise ValidationError(
            f"ev connector {connector_code} is on charger"
            f" {connector['charger_code']}, not {charger['code']}",
            code="connector_wrong_charger",
        )
    if connector["status"] != "available":
        raise ConflictError(
            f"ev connector {connector_code} is {connector['status']};"
            " only available connectors start sessions",
            code="connector_not_available",
        )
    inlet = vehicle["connector_type"]
    if inlet and inlet != connector["connector_type"]:
        raise ValidationError(
            f"ev vehicle {vehicle['code']} inlet is {inlet},"
            f" connector {connector_code} is {connector['connector_type']}",
            code="connector_type_mismatch",
        )
    live = store.fetch_one(
        "SELECT code FROM charging_sessions WHERE connector_id = ?"
        " AND status = 'active' ORDER BY code LIMIT 1",
        (connector["id"],),
    )
    if live is not None:
        raise ConflictError(
            f"ev connector {connector_code} already has live session {live['code']}",
            code="already_committed",
        )
    return connector


def resolve_reservation(
    store: Store,
    vehicle: Row,
    reservation_code: str | None,
    starts: str,
) -> Row | None:
    if reservation_code is None:
        return None
    reservation = reservation_row(store, reservation_code)
    if reservation["status"] not in ("reserved", "checked_in"):
        raise ConflictError(
            f"ev reservation {reservation_code} is {reservation['status']}",
            code="reservation_not_live",
        )
    if int(reservation["vehicle_id"]) != int(vehicle["id"]):
        raise ValidationError(
            f"ev reservation {reservation_code} is for vehicle"
            f" {reservation['vehicle_code']}, not {vehicle['code']}",
            code="reservation_vehicle_mismatch",
        )
    if not str(reservation["starts_at"]) <= starts < str(reservation["ends_at"]):
        raise ValidationError(
            f"session start {starts} is outside reservation"
            f" {reservation_code} window"
            f" {reservation['starts_at']}..{reservation['ends_at']}",
            code="outside_reservation_window",
        )
    return reservation
