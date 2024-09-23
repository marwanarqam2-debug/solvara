"""CLI for BESS fire-safety operations."""

from __future__ import annotations

from solvara import bessfire_detection as detection
from solvara import bessfire_enclosures as enclosures
from solvara import bessfire_reports as reports
from solvara import bessfire_response as response
from solvara import cli_fields as _cf
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
energy, mass, milli, money = _cf.energy, _cf.mass, _cf.milli, _cf.money
percent, tenths = _cf.percent, _cf.tenths
lines_report_command = _cf.lines_report_command

_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_SITE_FILTER = _cf.SITE_FILTER_FIELD
_ASSET_REQ, _ASSET_FILTER = _cf.ref_fields("asset")
_ENCLOSURE_REQ, _ENCLOSURE_FILTER = _cf.ref_fields("enclosure")

_enclosure_lines = _cf.report_lines(
    "{enclosure_count} enclosures as of {as_of}: {active_count} active, "
    "{unprotected_count} unprotected, {open_incidents} open incidents, "
    "{insurance_overdue_count} insurance overdue, "
    "{drill_overdue_count} drill overdue",
    (
        "enclosures",
        [
            "enclosure",
            "asset",
            "chemistry",
            "status",
            "active_suppression",
            "open_incidents",
            "insurance_due_on",
            "latest_drill_on",
        ],
    ),
)
_incident_lines = _cf.report_lines(
    "{incident_count} incidents as of {as_of}: {open_count} open, "
    "{critical_open_count} critical open, {stale_open_count} stale, "
    "damage {damage_cents} cents",
    (
        "incidents",
        ["incident", "enclosure", "occurred_on", "cause", "severity", "status", "open_days"],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "bfenclosure",
        "BESS enclosure",
        "bf_enclosure",
        ["code", "asset", "site", "chemistry", "capacity_kwh", "active_suppression", "status"],
        add=(
            enclosures.add_enclosure,
            (
                _F("code"),
                _ASSET_REQ,
                _F("--name", **REQ),
                _F("--chemistry", choices=enclosures.CHEMISTRIES, **REQ),
                _F("--rack-count", type=int, **REQ),
                _F("--capacity-kwh", kw="capacity_wh", conv=energy("capacity"), **REQ),
                _F("--separation-m", kw="separation_milli_m", conv=milli("separation"), **REQ),
                _F("--fire-rating-minutes", type=int, **REQ),
                _F("--commissioned-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _ASSET_FILTER,
            _SITE_FILTER,
            _F("--chemistry", choices=enclosures.CHEMISTRIES),
            _F("--status", choices=enclosures.ENCLOSURE_STATUSES),
        ),
        get_one=enclosures.get_enclosure,
        list_fn=enclosures.list_enclosures,
        status=(enclosures.set_enclosure_status, enclosures.ENCLOSURE_STATUSES, ()),
        extra=(
            lines_report_command(
                "report",
                "protection, insurance and drill position",
                "bf_enclosure_report",
                reports.enclosure_report,
                (_SITE_FILTER, _F("--as-of")),
                _enclosure_lines,
                negative="has_enclosure_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "bfsuppression",
        "suppression system",
        "bf_suppression",
        ["code", "enclosure", "kind", "coverage_percent", "next_test_on", "status"],
        add=(
            enclosures.add_suppression,
            (
                _F("code"),
                _ENCLOSURE_REQ,
                _F("--kind", choices=enclosures.SUPPRESSION_KINDS, **REQ),
                _F("--agent-kg", kw="agent_grams", conv=mass("agent"), **REQ),
                _F("--coverage-percent", kw="coverage_bp", conv=percent("coverage"), **REQ),
                _F("--discharge-seconds", type=int, **REQ),
                _F("--installed-on", **REQ),
                _F("--last-test-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _ENCLOSURE_FILTER,
            _F("--kind", choices=enclosures.SUPPRESSION_KINDS),
            _F("--status", choices=enclosures.SUPPRESSION_STATUSES),
        ),
        get_one=enclosures.get_suppression,
        list_fn=enclosures.list_suppression,
        status=(enclosures.set_suppression_status, enclosures.SUPPRESSION_STATUSES, ()),
    )
    _cf.register_group(
        sub,
        "bfthermal",
        "thermal event",
        "bf_thermal_event",
        ["code", "enclosure", "source", "detected_on", "peak_temp_c", "classification", "status"],
        add=(
            detection.add_thermal,
            (
                _F("code"),
                _ENCLOSURE_REQ,
                _F("--source", choices=detection.THERMAL_SOURCES, **REQ),
                _F("--detected-on", **REQ),
                _F("--rack-ref", **REQ),
                _F("--peak-temp-c", kw="peak_temp_tenths_c", conv=tenths("peak_temp"), **REQ),
                _F("--rise-c-min", kw="rise_tenths_c_min", conv=tenths("rise"), **REQ),
                _F("--severity", choices=detection.SEVERITIES, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _ENCLOSURE_FILTER,
            _F("--source", choices=detection.THERMAL_SOURCES),
            _F("--severity", choices=detection.SEVERITIES),
            _F("--status", choices=detection.RECORD_STATUSES),
        ),
        get_one=detection.get_thermal,
        list_fn=detection.list_thermal,
        status=(detection.set_thermal_status, detection.RECORD_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "bfgas",
        "gas reading",
        "bf_gas_reading",
        [
            "code",
            "enclosure",
            "gas",
            "sampled_on",
            "concentration_ppm",
            "exceeds_threshold",
            "status",
        ],
        add=(
            detection.add_gas,
            (
                _F("code"),
                _ENCLOSURE_REQ,
                _F("--gas", choices=detection.GASES, **REQ),
                _F("--sensor", **REQ),
                _F("--sampled-on", **REQ),
                _F("--concentration-ppm", type=int, **REQ),
                _F("--threshold-ppm", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _ENCLOSURE_FILTER,
            _F("--gas", choices=detection.GASES),
            _F("--status", choices=detection.RECORD_STATUSES),
        ),
        get_one=detection.get_gas,
        list_fn=detection.list_gas,
        status=(detection.set_gas_status, detection.RECORD_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "bfdrill",
        "fire drill",
        "bf_drill",
        ["code", "enclosure", "kind", "scheduled_on", "participants", "outcome", "status"],
        add=(
            response.add_drill,
            (
                _F("code"),
                _ENCLOSURE_REQ,
                _F("--kind", choices=response.DRILL_KINDS, **REQ),
                _F("--scheduled-on", **REQ),
                _F("--participants", type=int, **REQ),
                _F("--duration-minutes", type=int, **REQ),
                _F("--evacuation-seconds", type=int, **REQ),
                _F("--outcome", choices=response.DRILL_OUTCOMES, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _ENCLOSURE_FILTER,
            _F("--kind", choices=response.DRILL_KINDS),
            _F("--status", choices=response.DRILL_STATUSES),
        ),
        get_one=response.get_drill,
        list_fn=response.list_drills,
        status=(response.set_drill_status, response.DRILL_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "bfincident",
        "incident investigation",
        "bf_incident",
        ["code", "enclosure", "occurred_on", "cause", "severity", "damage_cents", "status"],
        add=(
            response.add_incident,
            (
                _F("code"),
                _ENCLOSURE_REQ,
                _F("--thermal-event", kw="thermal_code"),
                _F("--occurred-on", **REQ),
                _F("--cause", choices=response.INCIDENT_CAUSES, **REQ),
                _F("--severity", choices=detection.SEVERITIES, **REQ),
                _F("--damage-usd", kw="damage_cents", conv=money("damage"), **REQ),
                _F("--downtime-h", kw="downtime_tenths_h", conv=tenths("downtime"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _ENCLOSURE_FILTER,
            _F("--cause", choices=response.INCIDENT_CAUSES),
            _F("--severity", choices=detection.SEVERITIES),
            _F("--status", choices=response.INCIDENT_STATUSES),
        ),
        get_one=response.get_incident,
        list_fn=response.list_incidents,
        status=(response.set_incident_status, response.INCIDENT_STATUSES, (_ON,)),
        extra=(
            lines_report_command(
                "report",
                "open, stale and critical incident position",
                "bf_incident_report",
                reports.incident_report,
                (_F("--as-of"),),
                _incident_lines,
                negative="has_incident_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "bfinsurance",
        "insurance inspection",
        "bf_insurance_inspection",
        ["code", "enclosure", "insurer", "inspected_on", "score_percent", "next_due_on", "status"],
        add=(
            response.add_insurance,
            (
                _F("code"),
                _ENCLOSURE_REQ,
                _F("--insurer", **REQ),
                _F("--inspected-on", **REQ),
                _F("--score-percent", kw="score_bp", conv=percent("score"), **REQ),
                _F("--findings-count", type=int, **REQ),
                _F("--critical-count", type=int, **REQ),
                _F("--premium-usd", kw="premium_cents", conv=money("premium"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _ENCLOSURE_FILTER,
            _F("--status", choices=detection.RECORD_STATUSES),
        ),
        get_one=response.get_insurance,
        list_fn=response.list_insurance,
        status=(response.set_insurance_status, detection.RECORD_STATUSES, (_ON,)),
    )
