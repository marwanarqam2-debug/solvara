"""CLI for offshore marine operations: vessels, charters, windows, transfers.

Split from ``cli_marine`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_marine``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import marine
from solvara.cli_common import Columns, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
milli, money, opt, or_empty, tenths = _cf.milli, _cf.money, _cf.opt, _cf.or_empty, _cf.tenths
lines_report_command = _cf.lines_report_command

_VESSEL: Columns = [
    "code",
    "site",
    "name",
    "vessel_kind",
    "operator",
    "pob",
    "pob_capacity",
    ("max_wave_m", "wave m"),
    ("max_wind_ms", "wind m/s"),
    "status",
    "live_charters",
    "open_incidents",
]
_CHARTER: Columns = [
    "code",
    "vessel",
    "charterer",
    "charter_kind",
    "starts_on",
    "ends_on",
    "term_days",
    ("day_rate", "day rate"),
    "offhire_days",
    ("amount_due", "due"),
    "status",
]
_WINDOW: Columns = [
    "code",
    "site",
    "vessel",
    "starts_at",
    "ends_at",
    ("forecast_wave_m", "wave m"),
    ("limit_wave_m", "limit m"),
    "within_limits",
    "status",
    "decided_by",
]
_TRANSFER: Columns = [
    "code",
    "vessel",
    "person_name",
    "person_role",
    "direction",
    "method",
    "scheduled_at",
    "status",
    "vessel_pob",
]
_VESSEL_REQ, _VESSEL_FILTER = _cf.ref_fields("vessel")


_ledger_lines = _cf.report_lines(
    "{count} charters; settled {settled_cents} cents, completed-unsettled "
    "{completed_unsettled_cents} cents ({settled_share_bp} bp settled)",
    (
        "entries",
        [
            "date",
            "code",
            "vessel",
            "charterer",
            "term_days",
            "offhire_days",
            "amount_due",
            "status",
        ],
    ),
)


_window_lines = _cf.report_lines(
    "{window_count} windows as of {as_of}: {go_count} go, {no_go_count} no-go"
    " ({go_rate_bp} bp go), {proposed_count} proposed",
    ("windows", ["code", "site", "vessel", "starts_at", "ends_at", "status", "decision_reason"]),
    extra=lambda report: (
        [f"undecided past windows: {', '.join(report['overdue_proposed'])}"]
        if report["overdue_proposed"]
        else []
    ),
)
_pob_lines = _cf.report_lines(
    "{total_pob} persons on board {vessel_count} vessels (capacity {total_capacity})",
    (
        "vessels",
        ["vessel", "site", "vessel_kind", "status", "pob", "pob_capacity", "utilisation_bp"],
    ),
    extra=lambda report: [
        f"{vessel['vessel']} muster: {', '.join(vessel['onboard'])}"
        for vessel in report["vessels"]
        if vessel["onboard"]
    ],
)


def _vessel_group(sub: SubParsers) -> None:
    unit = ("marine_vessel", _VESSEL)
    command_group(
        sub,
        "vessel",
        "offshore vessel register (CTV/SOV/jackup/guard/supply)",
        (
            _E(
                "add",
                "register a vessel with POB and sea-state limits",
                *unit,
                marine.add_vessel,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _F("--name", **REQ),
                    _F("--kind", kw="vessel_kind", choices=marine.VESSEL_KINDS, **REQ),
                    _F("--operator", **REQ),
                    _F("--pob-capacity", type=int, **REQ),
                    _F(
                        "--deck-area-m2",
                        kw="deck_area_milli_m2",
                        conv=opt(milli("deck_area_m2"), 0),
                    ),
                    _F("--crane-capacity-kg", type=int, default=0),
                    _F("--max-wave-m", kw="max_wave_milli_m", conv=milli("max_wave_m"), **REQ),
                    _F(
                        "--max-wind-ms",
                        kw="max_wind_tenths_ms",
                        conv=tenths("max_wind_ms"),
                        **REQ,
                    ),
                    _F(
                        "--min-visibility-km",
                        kw="min_visibility_milli_km",
                        conv=opt(milli("min_visibility_km"), 0),
                    ),
                    _F(
                        "--fuel-capacity-l",
                        kw="fuel_capacity_milli_l",
                        conv=milli("fuel_capacity_l"),
                        **REQ,
                    ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list vessels with POB and live-work rollups",
                "marine_vessels",
                _VESSEL,
                marine.list_vessels,
                (
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=marine.VESSEL_STATUSES),
                    _F("--kind", kw="vessel_kind", choices=marine.VESSEL_KINDS),
                    _F("--operator"),
                ),
            ),
            _R("show", "show one vessel", *unit, marine.get_vessel, _cf.CODE_ONLY_FIELDS),
            _cf.status_leaf(
                "status",
                "draft/active/maintenance/suspended/retired",
                "marine_vessel",
                marine.set_vessel_status,
                marine.VESSEL_STATUSES,
            ),
        ),
    )
