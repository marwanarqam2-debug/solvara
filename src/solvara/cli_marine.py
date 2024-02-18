"""CLI for offshore marine operations: vessels, charters, windows, transfers."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import marine, marine_charters, marine_reports, marine_transfers, marine_weather
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
milli, money, opt, or_empty, tenths = _cf.milli, _cf.money, _cf.opt, _cf.or_empty, _cf.tenths
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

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
_VESSEL_REQ = _F("--vessel", kw="vessel_code", **REQ)
_VESSEL_FILTER = _F("--vessel", kw="vessel_code")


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


def _window_lines(report: Payload) -> list[str]:
    lines = headline_lines(
        f"{report['window_count']} windows as of {report['as_of']}:"
        f" {report['go_count']} go, {report['no_go_count']} no-go"
        f" ({report['go_rate_bp']} bp go), {report['proposed_count']} proposed",
        (
            list(report["windows"]),
            ["code", "site", "vessel", "starts_at", "ends_at", "status", "decision_reason"],
        ),
    )
    if report["overdue_proposed"]:
        lines.append(f"undecided past windows: {', '.join(report['overdue_proposed'])}")
    return lines


def _pob_lines(report: Payload) -> list[str]:
    lines = headline_lines(
        f"{report['total_pob']} persons on board {report['vessel_count']} vessels"
        f" (capacity {report['total_capacity']})",
        (
            list(report["vessels"]),
            ["vessel", "site", "vessel_kind", "status", "pob", "pob_capacity", "utilisation_bp"],
        ),
    )
    for vessel in report["vessels"]:
        if vessel["onboard"]:
            lines.append(f"{vessel['vessel']} muster: {', '.join(vessel['onboard'])}")
    return lines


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


def _charter_group(sub: SubParsers) -> None:
    unit = ("marine_charter", _CHARTER)
    command_group(
        sub,
        "charter",
        "vessel charters, off-hire and settlement",
        (
            _E(
                "add",
                "draft a vessel charter at a day rate",
                *unit,
                marine_charters.add_charter,
                (
                    _F("code"),
                    _VESSEL_REQ,
                    _F("--charterer", **REQ),
                    _F("--kind", kw="charter_kind", choices=marine_charters.CHARTER_KINDS, **REQ),
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _F("--day-rate", kw="day_rate_cents", conv=money("day_rate"), **REQ),
                    _F(
                        "--offhire-rate",
                        kw="offhire_rate_cents",
                        conv=opt(money("offhire_rate"), 0),
                    ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list charters with derived hire",
                "marine_charters",
                _CHARTER,
                marine_charters.list_charters,
                (
                    _VESSEL_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=marine_charters.CHARTER_STATUSES),
                    _F("--kind", kw="charter_kind", choices=marine_charters.CHARTER_KINDS),
                    _F("--charterer"),
                ),
            ),
            _R(
                "show", "show one charter", *unit, marine_charters.get_charter, _cf.CODE_ONLY_FIELDS
            ),
            _cf.status_leaf(
                "status",
                "draft/active (second person)/suspended/completed"
                "/settled (third hand)/terminated",
                "marine_charter",
                marine_charters.set_charter_status,
                marine_charters.CHARTER_STATUSES,
                (_cf.ON_FIELD, _F("--offhire-days", type=int)),
            ),
            lines_report_command(
                "ledger",
                "charter ledger with settled and outstanding hire",
                "charter_ledger",
                marine_reports.charter_ledger,
                (
                    _cf.SITE_FILTER_FIELD,
                    _VESSEL_FILTER,
                    _F("--status", choices=marine_charters.CHARTER_STATUSES),
                ),
                _ledger_lines,
                negative="has_outstanding",
            ),
        ),
    )


def _window_group(sub: SubParsers) -> None:
    unit = ("marine_weather_window", _WINDOW)
    command_group(
        sub,
        "wxwindow",
        "weather-window go/no-go decisions",
        (
            _E(
                "add",
                "propose a weather window from a forecast",
                *unit,
                marine_weather.add_window,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _VESSEL_FILTER,
                    _F("--starts-at", **REQ),
                    _F("--ends-at", **REQ),
                    _F(
                        "--forecast-wave-m",
                        kw="forecast_wave_milli_m",
                        conv=milli("forecast_wave_m"),
                        **REQ,
                    ),
                    _F(
                        "--forecast-wind-ms",
                        kw="forecast_wind_tenths_ms",
                        conv=tenths("forecast_wind_ms"),
                        **REQ,
                    ),
                    _F(
                        "--forecast-visibility-km",
                        kw="forecast_visibility_milli_km",
                        conv=milli("forecast_visibility_km"),
                        **REQ,
                    ),
                    _F(
                        "--limit-wave-m",
                        kw="limit_wave_milli_m",
                        conv=opt(milli("limit_wave_m"), None),
                    ),
                    _F(
                        "--limit-wind-ms",
                        kw="limit_wind_tenths_ms",
                        conv=opt(tenths("limit_wind_ms"), None),
                    ),
                    _F(
                        "--limit-visibility-km",
                        kw="limit_visibility_milli_km",
                        conv=opt(milli("limit_visibility_km"), None),
                    ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list weather windows with limit margins",
                "marine_weather_windows",
                _WINDOW,
                marine_weather.list_windows,
                (
                    _cf.SITE_FILTER_FIELD,
                    _VESSEL_FILTER,
                    _F("--status", choices=marine_weather.WINDOW_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one weather window",
                *unit,
                marine_weather.get_window,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "proposed/go (second person)/no_go (second person, reason)/cancelled",
                "marine_weather_window",
                marine_weather.set_window_status,
                marine_weather.WINDOW_STATUSES,
                (_cf.ON_FIELD, _F("--reason", conv=or_empty)),
            ),
            lines_report_command(
                "report",
                "go/no-go record, margins and undecided windows",
                "weather_window_report",
                marine_reports.window_report,
                (_F("--as-of", **REQ), _cf.SITE_FILTER_FIELD, _VESSEL_FILTER),
                _window_lines,
                negative="has_overdue_proposed",
            ),
        ),
    )


def _transfer_group(sub: SubParsers) -> None:
    unit = ("marine_transfer", _TRANSFER)
    command_group(
        sub,
        "marinetransfer",
        "personnel transfers and persons-on-board tracking",
        (
            _E(
                "add",
                "plan one person's embark/disembark transfer",
                *unit,
                marine_transfers.add_transfer,
                (
                    _F("code"),
                    _VESSEL_REQ,
                    _F("--person", kw="person_name", **REQ),
                    _F("--role", kw="person_role", choices=marine_transfers.PERSON_ROLES, **REQ),
                    _F("--direction", choices=marine_transfers.DIRECTIONS, **REQ),
                    _F("--method", choices=marine_transfers.METHODS, **REQ),
                    _F("--scheduled-at", **REQ),
                    _F("--asset", kw="asset_code"),
                    _F("--window", kw="window_code"),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list personnel transfers with vessel POB",
                "marine_transfers",
                _TRANSFER,
                marine_transfers.list_transfers,
                (
                    _VESSEL_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--asset", kw="asset_code"),
                    _F("--status", choices=marine_transfers.TRANSFER_STATUSES),
                    _F("--direction", choices=marine_transfers.DIRECTIONS),
                    _F("--person", kw="person_name"),
                ),
            ),
            _R(
                "show",
                "show one transfer",
                *unit,
                marine_transfers.get_transfer,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "planned/boarded/completed/cancelled/aborted",
                "marine_transfer",
                marine_transfers.set_transfer_status,
                marine_transfers.TRANSFER_STATUSES,
                (_F("--at"),),
            ),
            lines_report_command(
                "pob",
                "persons on board per vessel with the muster",
                "pob_report",
                marine_reports.pob_report,
                (_cf.SITE_FILTER_FIELD, _VESSEL_FILTER),
                _pob_lines,
                negative="has_over_capacity",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    from solvara import cli_marine_ops

    _vessel_group(sub)
    _charter_group(sub)
    _window_group(sub)
    _transfer_group(sub)
    cli_marine_ops.register(sub)
