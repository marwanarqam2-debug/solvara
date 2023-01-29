"""CLI for ancillary products, service enrollments and service events."""

from __future__ import annotations

from solvara import ancillary, ancillary_reports, enrollments, service_events
from solvara import cli_common as cc
from solvara import cli_fields as cf

_PRODUCT: cc.Columns = ["code", "kind", "region", "name", "status"]
_ENROLLMENT: cc.Columns = [
    "code",
    "site",
    "product",
    "product_kind",
    "capacity_kw",
    "availability_usd_per_kw_h",
    "utilisation_usd_per_kw_h",
    "penalty_percent",
    "starts_on",
    "ends_on",
    "status",
]
_EVENT: cc.Columns = [
    "code",
    "enrollment",
    "site",
    "product",
    "starts_at",
    "ends_at",
    "instructed_kw",
    "delivered_kw",
    "performance_percent",
    "status",
    "verified_by",
]
_F, _E, _L, _R = cf.field, cf.entity_command, cf.list_command, cf.read_command
_CODE = _F("code")
_NOTE = _F("--note", conv=cf.or_empty)
_SITE = _F("--site", kw="site_code", **cf.REQ)
_PRODUCT_REF = _F("--product", kw="product_code", **cf.REQ)


def _ancillary_group(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "ancillary",
        "ancillary grid service products and revenue",
        (
            _E(
                "add",
                "register an ancillary product",
                "ancillary_product",
                _PRODUCT,
                ancillary.add_product,
                (
                    _CODE,
                    _F("--kind", choices=ancillary.PRODUCT_KINDS, **cf.REQ),
                    _F("--region", **cf.REQ),
                    _F("--name", **cf.REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list ancillary products",
                "ancillary_products",
                _PRODUCT,
                ancillary.list_products,
                (
                    _F("--region"),
                    _F("--kind", choices=ancillary.PRODUCT_KINDS),
                    _F("--status", choices=ancillary.PRODUCT_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one ancillary product",
                "ancillary_product",
                _PRODUCT,
                ancillary.get_product,
                (_CODE,),
            ),
            cf.status_command(
                "status",
                "retire or reactivate an ancillary product",
                "ancillary_product",
                ancillary.set_product_status,
                (_CODE, _F("status", choices=ancillary.PRODUCT_STATUSES)),
            ),
            cf.report_command(
                "report",
                "monthly ancillary revenue by site and product",
                "ancillary_revenue",
                ancillary_reports.monthly_revenue,
                (
                    _F("--month", **cf.REQ),
                    _F("--site", kw="site_code"),
                    _F("--product", kw="product_code"),
                ),
                negative="partial",
            ),
        ),
    )


def _enrollment_group(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "enrollment",
        "site capacity enrolled in ancillary products",
        (
            _E(
                "add",
                "enrol site capacity in an ancillary product (draft)",
                "enrollment",
                _ENROLLMENT,
                enrollments.add_enrollment,
                (
                    _CODE,
                    _SITE,
                    _PRODUCT_REF,
                    _F("--capacity-kw", kw="capacity_w", conv=cf.power("capacity"), **cf.REQ),
                    _F(
                        "--availability-usd-per-kw-h",
                        kw="availability_price_micro_cents_per_kw_h",
                        conv=cf.price("availability_price"),
                        **cf.REQ,
                    ),
                    _F(
                        "--utilisation-usd-per-kw-h",
                        kw="utilisation_price_micro_cents_per_kw_h",
                        conv=cf.price("utilisation_price"),
                        **cf.REQ,
                    ),
                    _F(
                        "--penalty-percent",
                        kw="penalty_bp",
                        conv=cf.percent("penalty"),
                        default="0",
                    ),
                    _F("--starts-on", **cf.REQ),
                    _F("--ends-on", **cf.REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list service enrollments",
                "enrollments",
                _ENROLLMENT,
                enrollments.list_enrollments,
                (
                    _F("--site", kw="site_code"),
                    _F("--product", kw="product_code"),
                    _F("--status", choices=enrollments.ENROLLMENT_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one service enrollment",
                "enrollment",
                _ENROLLMENT,
                enrollments.get_enrollment,
                (_CODE,),
            ),
            cf.status_command(
                "status",
                "move an enrollment through its lifecycle",
                "enrollment",
                enrollments.set_enrollment_status,
                (_CODE, _F("status", choices=enrollments.ENROLLMENT_STATUSES)),
            ),
            cf.report_command(
                "expiring",
                "live enrollments ending within a horizon",
                "expiring_enrollments",
                ancillary_reports.expiring_enrollments,
                (_F("--as-of", **cf.REQ), _F("--within-days", type=int, default=30)),
                negative=lambda r: bool(r["count"]),
            ),
            cf.report_command(
                "performance",
                "verified performance and event money for one enrollment",
                "enrollment_performance",
                ancillary_reports.enrollment_performance,
                (_CODE,),
                negative=lambda r: bool(
                    r["pending_events"]
                    or (r["performance_bp"] is not None and int(r["performance_bp"]) < 10_000)  # type: ignore[arg-type]
                ),
            ),
        ),
    )


def _event_group(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "serviceevent",
        "instructed ancillary service events and verified outcomes",
        (
            _E(
                "add",
                "instruct an active enrollment for one window",
                "service_event",
                _EVENT,
                service_events.add_event,
                (
                    _CODE,
                    _F("--enrollment", kw="enrollment_code", **cf.REQ),
                    _F("--starts-at", **cf.REQ),
                    _F("--ends-at", **cf.REQ),
                    _F("--instructed-kw", kw="instructed_w", conv=cf.power("instructed"), **cf.REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list service events",
                "service_events",
                _EVENT,
                service_events.list_events,
                (
                    _F("--enrollment", kw="enrollment_code"),
                    _F("--site", kw="site_code"),
                    _F("--status", choices=service_events.EVENT_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one service event",
                "service_event",
                _EVENT,
                service_events.get_event,
                (_CODE,),
            ),
            _E(
                "deliver",
                "record delivered power against an instruction",
                "service_event",
                _EVENT,
                service_events.deliver_event,
                (
                    _CODE,
                    _F("--delivered-kw", kw="delivered_w", conv=cf.power("delivered"), **cf.REQ),
                ),
            ),
            _E(
                "fail",
                "record that an instructed event delivered nothing",
                "service_event",
                _EVENT,
                service_events.fail_event,
                (_CODE,),
            ),
            _E(
                "verify",
                "verify a recorded outcome (second person)",
                "service_event",
                _EVENT,
                service_events.verify_event,
                (_CODE,),
            ),
        ),
    )


def register(sub: cc.SubParsers) -> None:
    _ancillary_group(sub)
    _enrollment_group(sub)
    _event_group(sub)
