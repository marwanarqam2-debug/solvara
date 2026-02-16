"""WEC power take-off systems and their performance tests.

The PTO is where wave motion becomes electricity: hydraulic
cylinders pumping fluid through accumulators into a motor and
generator, a pneumatic air turbine over an oscillating water
column, a direct-drive linear generator, or a mechanical
linkage. The register fixes each system's pressure envelope --
rated pressure and the higher relief pressure at which the
safety valve lifts, never more than half as much again -- plus,
for hydraulic plant, the fluid and accumulator volume that
smooth the wave-by-wave pulses. One PTO system is active per
device at a time; activation is second-person, isolation takes
a system out of service without losing its history, and a
retired system frees the device for its replacement.

A performance test measures one active system in one stated sea
state: significant wave height and energy period, power absorbed
from the waves, electrical power delivered and the peak
hydraulic pressure reached. Electrical output can never exceed
absorbed power or the device rating, absorbed power stays
inside twice the rating, peak pressure stays inside the relief
setting, and the test sea state stays inside the device's
operating envelope -- a test in survival seas is a survival
event, not a performance measurement. Conversion efficiency and
the pass outcome (at least half the absorbed power delivered,
peak pressure inside the rated envelope plus a tenth) are
derived, never typed. Verification is second-person, and one
live test per system, day and sea state stops the same run
being booked twice. Distinct from tidal turbine drivetrains
(rotor gearbox and generator in a current) and battery
inverters (electrical conversion with no sea state).
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import wec_devices as devices
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

PTO_TYPES = ("hydraulic", "pneumatic", "direct_drive", "mechanical")
PTO_STATUSES = ("draft", "active", "isolated", "retired")
PTO_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("isolated",),
    "isolated": ("active", "retired"),
    "retired": (),
}

_SYSTEM_SELECT = (
    "SELECT wec_pto_systems.*, wec_devices.code AS device_code,"
    " wec_devices.rated_kw AS device_rated_kw"
    " FROM wec_pto_systems"
    " JOIN wec_devices ON wec_devices.id = wec_pto_systems.device_id"
)
_SYSTEM_SPEC: entity.Spec = (
    "code",
    ("device", "device_code"),
    "pto_type",
    "fluid_ref",
    "accumulator_litres",
    "rated_pressure_bar",
    "relief_pressure_bar",
    "commissioned_on",
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
pto_row = entity.row_lookup(
    _SYSTEM_SELECT, "wec_pto_systems", "WEC PTO system", "wec_pto_not_found"
)


def present_pto(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SYSTEM_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM wec_pto_tests"
            "   WHERE pto_id = ? AND status = 'verified')"
            "   AS verified_tests,"
            " (SELECT COUNT(*) FROM wec_pto_tests"
            "   WHERE pto_id = ? AND status = 'recorded')"
            "   AS unverified_tests,"
            " (SELECT MAX(tested_on) FROM wec_pto_tests"
            "   WHERE pto_id = ? AND status = 'verified')"
            "   AS latest_verified_test_on,"
            " (SELECT COALESCE(MAX(peak_pressure_bar), 0)"
            "   FROM wec_pto_tests WHERE pto_id = ?"
            "   AND status <> 'void') AS worst_peak_pressure_bar",
            (row["id"],) * 4,
        )
    )
    presented.update(
        entity.int_totals(
            totals,
            "verified_tests",
            "unverified_tests",
            "worst_peak_pressure_bar",
        )
    )
    presented["latest_verified_test_on"] = totals["latest_verified_test_on"]
    presented["relief_margin_bar"] = int(row["relief_pressure_bar"]) - int(
        row["rated_pressure_bar"]
    )
    presented["relief_margin_bp"] = ratio_bp(
        presented["relief_margin_bar"], int(row["rated_pressure_bar"])
    )
    return presented


get_pto = entity.derived_presenter(pto_row, present_pto)
list_ptos = entity.presenting_lister(
    "list_ptos",
    _SYSTEM_SELECT,
    _SYSTEM_SPEC,
    "wec_pto_systems.commissioned_on, wec_pto_systems.code",
    (
        ("device_code", "wec_devices.code", validate.optional_code),
        (
            "pto_type",
            "wec_pto_systems.pto_type",
            validate.choice_filter(PTO_TYPES, "pto_type"),
        ),
        (
            "status",
            "wec_pto_systems.status",
            validate.choice_filter(PTO_STATUSES, "status"),
        ),
    ),
    get_pto,
)


def add_pto(
    store: Store,
    actor: str,
    *,
    code: str,
    device_code: str,
    pto_type: str,
    rated_pressure_bar: int,
    relief_pressure_bar: int,
    commissioned_on: str,
    fluid_ref: str = "",
    accumulator_litres: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    pto_type = validate.require_choice(pto_type, PTO_TYPES, "pto_type")
    fluid_ref = validate.optional_text(fluid_ref, "fluid_ref", max_len=80)
    if not 0 <= accumulator_litres <= 10000:
        raise errors.ValidationError(
            "accumulator_litres must be between 0 and 10000",
            code="wec_accumulator_out_of_range",
        )
    if pto_type == "hydraulic" and (accumulator_litres == 0 or not fluid_ref):
        raise errors.ValidationError(
            "a hydraulic PTO needs a fluid and an accumulator volume",
            code="wec_hydraulic_fluid_missing",
        )
    if not 10 <= rated_pressure_bar <= 400:
        raise errors.ValidationError(
            "rated_pressure_bar must be between 10 and 400",
            code="wec_rated_pressure_out_of_range",
        )
    if not 11 <= relief_pressure_bar <= 600:
        raise errors.ValidationError(
            "relief_pressure_bar must be between 11 and 600",
            code="wec_relief_pressure_out_of_range",
        )
    if relief_pressure_bar <= rated_pressure_bar:
        raise errors.ValidationError(
            "relief pressure must exceed rated pressure; the safety"
            " valve cannot lift inside normal operation",
            code="wec_relief_not_above_rated",
        )
    if relief_pressure_bar * 2 > rated_pressure_bar * 3:
        raise errors.ValidationError(
            "relief pressure exceeds rated pressure by more than"
            " half; the envelope protects nothing",
            code="wec_relief_margin_too_wide",
        )
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        device = devices.require_open_device(store, device_code)
        if commissioned < str(device["commissioned_on"]):
            raise errors.ValidationError(
                f"commissioned_on {commissioned} precedes device"
                f" commissioned_on {device['commissioned_on']}",
                code="wec_pto_before_device",
            )
        return entity.create_row(
            store,
            actor,
            table="wec_pto_systems",
            label="WEC PTO system",
            values={
                "code": code,
                "device_id": device["id"],
                "pto_type": pto_type,
                "fluid_ref": fluid_ref,
                "accumulator_litres": accumulator_litres,
                "rated_pressure_bar": rated_pressure_bar,
                "relief_pressure_bar": relief_pressure_bar,
                "commissioned_on": commissioned,
                "status": "draft",
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "note": note,
            },
            audit_action="wecpto.add",
            entity="wec_pto_system",
            detail=f"{pto_type} PTO for {device_code}",
            present_row=lambda s, c: get_pto(s, c),
        )


def set_pto_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, PTO_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = pto_row(store, code)
        entity.check_transition(
            "WEC PTO system",
            code,
            str(row["status"]),
            target,
            PTO_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "active":
            clash = store.fetch_one(
                "SELECT code FROM wec_pto_systems WHERE device_id = ?"
                " AND status = 'active' AND code <> ?",
                (row["device_id"], code),
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"device {row['device_code']} already runs active"
                    f" PTO system {clash['code']}; isolate it first",
                    code="wec_pto_already_active",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row,
                    "created_by",
                    actor,
                    "WEC PTO system",
                    code,
                    "drafted",
                    "activate it",
                )
                if day < str(row["commissioned_on"]):
                    raise errors.ValidationError(
                        f"approved_on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                        code="wec_pto_approved_before_commissioned",
                    )
                extra = {"approved_by": actor, "approved_on": day}
        if target == "retired":
            blockers = (
                (
                    "SELECT code FROM wec_pto_tests"
                    " WHERE pto_id = ? AND status = 'recorded'"
                    " ORDER BY code LIMIT 1",
                    "unverified PTO test",
                    "wec_pto_tests_unverified",
                ),
            )
            entity.require_no_blockers(store, row, "WEC PTO system", blockers)
        entity.apply_status_change(
            store,
            actor,
            table="wec_pto_systems",
            label="WEC PTO system",
            row=row,
            target=target,
            transitions=PTO_TRANSITIONS,
            audit_action="wecpto.status",
            entity="wec_pto_system",
            extra=extra,
        )
        return get_pto(store, code)
