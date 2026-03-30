"""Formation channels: the cycler envelope new cells are formed in.

A formation channel is one bank of cycler channels on one line of
a battery gigafactory: the chemistry it forms, how many cells it
holds at once, the nominal capacity of those cells, and the
current, voltage and temperature envelope formation may never
exceed. The voltage ceiling agrees with the chemistry -- an LFP
cell charged to an NMC ceiling is scrap, and an LTO cell to
either is a fire -- and the current ceiling is capped at 3C of
nominal capacity, beyond which formation damages the SEI it is
meant to grow. One live channel reference per line per site, so
the same bank cannot be registered twice and its batches
double-counted. Approval and retirement are second-person, and
retirement needs no unverified grade or safety check left open.
Batch, grade and safety figures are derived from child rows,
never typed; the C-rate ceiling is derived from current and
nominal capacity.

Distinct from PV manufacturing lines (``pvm_lines``: module
production lines and their batches) and from second-life test
rigs (``secondlife_tests``: capacity and resistance tests on
packs that have already lived a first life): this channel forms
new cells between assembly and pack build.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

CHEMISTRIES = ("lfp", "nmc", "nca", "lto")
CHANNEL_STATUSES = ("draft", "active", "suspended", "retired")
CHANNEL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Highest formation voltage each chemistry tolerates, milli-volts.
MAX_VOLTAGE_MILLI_V = {"lfp": 4_000, "nmc": 4_500, "nca": 4_500, "lto": 3_200}
# Formation above 3C damages the SEI it is meant to grow.
MAX_C_RATE_BP = 30_000

_SELECT = (
    "SELECT giga_channels.*, sites.code AS site_code"
    " FROM giga_channels"
    " JOIN sites ON sites.id = giga_channels.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "line_ref",
    "channel_ref",
    "chemistry",
    "status",
    "commissioned_on",
    "slot_count",
    "nominal_capacity_milli_ah",
    entity.milli_field("nominal_capacity_ah", "nominal_capacity_milli_ah"),
    "max_current_milli_a",
    entity.milli_field("max_current_a", "max_current_milli_a"),
    "max_voltage_milli_v",
    entity.milli_field("max_voltage_v", "max_voltage_milli_v"),
    "min_temp_milli_c",
    "max_temp_milli_c",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
channel_row = entity.row_lookup(
    _SELECT, "giga_channels", "formation channel", "giga_channel_not_found"
)


def require_range(label: str, value: int, low: int, high: int) -> None:
    """Shared numeric bound for the gigafactory registers."""
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"giga_{label}_out_of_range",
        )


def c_rate_bp(max_current_milli_a: int, nominal_capacity_milli_ah: int) -> int | None:
    """Current ceiling as a C-rate in basis points of nominal capacity.

    One C is the current that charges the nominal capacity in one
    hour, so milli-amps over milli-amp-hours is the rate directly.
    """
    return ratio_bp(max_current_milli_a, nominal_capacity_milli_ah)


def voltage_ceiling_milli_v(chemistry: str) -> int:
    """Highest formation voltage the chemistry tolerates."""
    return MAX_VOLTAGE_MILLI_V[validate.require_choice(chemistry, CHEMISTRIES, "chemistry")]


def channel_totals(store: Store, channel_id: object) -> Row:
    """Child-record figures derived from grade and safety rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM giga_grades"
            "   WHERE channel_id = ? AND status <> 'void') AS batches,"
            " (SELECT COUNT(*) FROM giga_grades"
            "   WHERE channel_id = ? AND status = 'verified')"
            "   AS verified_batches,"
            " (SELECT COUNT(*) FROM giga_grades"
            "   WHERE channel_id = ? AND status = 'recorded')"
            "   AS unverified_batches,"
            " (SELECT COALESCE(SUM(cells_count), 0) FROM giga_grades"
            "   WHERE channel_id = ? AND status = 'verified')"
            "   AS verified_cells,"
            " (SELECT COALESCE(SUM(cells_count), 0) FROM giga_grades"
            "   WHERE channel_id = ? AND status = 'verified'"
            "   AND grade IN ('A', 'B')) AS prime_cells,"
            " (SELECT COALESCE(SUM(cells_count), 0) FROM giga_grades"
            "   WHERE channel_id = ? AND status = 'verified'"
            "   AND grade = 'reject') AS reject_cells,"
            " (SELECT COUNT(*) FROM giga_safety_checks"
            "   WHERE channel_id = ? AND status <> 'void')"
            "   AS safety_checks,"
            " (SELECT COUNT(*) FROM giga_safety_checks"
            "   WHERE channel_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks,"
            " (SELECT COUNT(*) FROM giga_safety_checks"
            "   WHERE channel_id = ? AND status = 'recorded')"
            "   AS unverified_checks,"
            " (SELECT MAX(checked_on) FROM giga_safety_checks"
            "   WHERE channel_id = ? AND status <> 'void')"
            "   AS last_checked_on",
            (channel_id,) * 10,
        )
    )


def present_channel(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = channel_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "batches",
            "verified_batches",
            "unverified_batches",
            "verified_cells",
            "prime_cells",
            "reject_cells",
            "safety_checks",
            "failed_checks",
            "unverified_checks",
        )
    )
    presented["last_checked_on"] = totals["last_checked_on"]
    presented["c_rate_bp"] = c_rate_bp(
        int(row["max_current_milli_a"]),
        int(row["nominal_capacity_milli_ah"]),
    )
    presented["temp_window_milli_c"] = int(row["max_temp_milli_c"]) - int(row["min_temp_milli_c"])
    presented["prime_yield_bp"] = ratio_bp(
        int(totals["prime_cells"]), int(totals["verified_cells"])
    )
    presented["reject_bp"] = ratio_bp(int(totals["reject_cells"]), int(totals["verified_cells"]))
    return presented


get_channel = entity.derived_presenter(channel_row, present_channel)
list_channels = entity.presenting_lister(
    "list_channels",
    _SELECT,
    _SPEC,
    "giga_channels.line_ref, giga_channels.channel_ref, giga_channels.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "chemistry",
            "giga_channels.chemistry",
            validate.choice_filter(CHEMISTRIES, "chemistry"),
        ),
        (
            "status",
            "giga_channels.status",
            validate.choice_filter(CHANNEL_STATUSES, "status"),
        ),
        ("line_ref", "giga_channels.line_ref", validate.optional_code),
    ),
    get_channel,
)


def require_open_channel(store: Store, code: str) -> Row:
    """Channel row for child records; retired channels take none."""
    row = channel_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"formation channel {code} is {row['status']}",
            code="giga_channel_retired",
        )
    return row


def require_active_channel(store: Store, code: str) -> Row:
    """Channel row for a graded batch; only active channels form."""
    row = require_open_channel(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"formation channel {code} is {row['status']};"
            " grading needs an active channel",
            code="giga_channel_not_active",
        )
    return row


def add_channel(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    line_ref: str,
    channel_ref: str,
    chemistry: str,
    commissioned_on: str,
    slot_count: int,
    nominal_capacity_milli_ah: int,
    max_current_milli_a: int,
    max_voltage_milli_v: int,
    min_temp_milli_c: int,
    max_temp_milli_c: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    chemistry = validate.require_choice(chemistry, CHEMISTRIES, "chemistry")
    line_ref = validate.require_code(line_ref, "line_ref")
    channel_ref = validate.require_code(channel_ref, "channel_ref")
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    require_range("slot_count", slot_count, 1, 100_000)
    require_range("nominal_capacity_milli_ah", nominal_capacity_milli_ah, 100, 1_000_000)
    require_range("max_current_milli_a", max_current_milli_a, 10, 2_000_000)
    require_range("max_voltage_milli_v", max_voltage_milli_v, 1_000, 10_000)
    require_range("min_temp_milli_c", min_temp_milli_c, -20_000, 40_000)
    require_range("max_temp_milli_c", max_temp_milli_c, 0, 80_000)
    if min_temp_milli_c >= max_temp_milli_c:
        raise errors.ValidationError(
            "min_temp_milli_c must be below max_temp_milli_c",
            code="giga_temp_window_inverted",
        )
    ceiling = MAX_VOLTAGE_MILLI_V[chemistry]
    if max_voltage_milli_v > ceiling:
        raise errors.ValidationError(
            f"max_voltage_milli_v {max_voltage_milli_v} exceeds the"
            f" {chemistry} ceiling {ceiling}",
            code="giga_voltage_above_chemistry",
        )
    rate = c_rate_bp(max_current_milli_a, nominal_capacity_milli_ah)
    if rate is not None and rate > MAX_C_RATE_BP:
        raise errors.ValidationError(
            f"max_current_milli_a is {rate} bp of nominal capacity,"
            f" above the {MAX_C_RATE_BP} bp formation cap",
            code="giga_current_above_c_rate",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM giga_channels WHERE site_id = ?"
            " AND line_ref = ? AND channel_ref = ?"
            " AND status <> 'retired'",
            (site["id"], line_ref, channel_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live channel"
                f" {clash['code']} for {line_ref}/{channel_ref}",
                code="giga_channel_duplicate_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="giga_channels",
            label="formation channel",
            values={
                "code": code,
                "site_id": site["id"],
                "line_ref": line_ref,
                "channel_ref": channel_ref,
                "chemistry": chemistry,
                "status": "draft",
                "commissioned_on": commissioned,
                "slot_count": slot_count,
                "nominal_capacity_milli_ah": nominal_capacity_milli_ah,
                "max_current_milli_a": max_current_milli_a,
                "max_voltage_milli_v": max_voltage_milli_v,
                "min_temp_milli_c": min_temp_milli_c,
                "max_temp_milli_c": max_temp_milli_c,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="gigachan.add",
            entity="giga_channel",
            detail=f"{site_code} {chemistry} {line_ref}/{channel_ref}",
            present_row=lambda s, c: get_channel(s, c),
        )


def set_channel_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CHANNEL_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = channel_row(store, code)
        entity.check_transition(
            "formation channel",
            code,
            str(row["status"]),
            target,
            CHANNEL_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes commissioned_on"
                    f" {row['commissioned_on']}",
                    code="giga_channel_activated_before_commissioned",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row,
                    "created_by",
                    actor,
                    "formation channel",
                    code,
                    "registered",
                    "approve it",
                )
                extra = {"approved_by": actor, "approved_on": day}
        if target == "retired":
            entity.second_person(
                row,
                "created_by",
                actor,
                "formation channel",
                code,
                "registered",
                "retire it",
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes commissioned_on"
                    f" {row['commissioned_on']}",
                    code="giga_channel_retired_before_commissioned",
                )
            entity.require_no_blockers(
                store,
                row,
                "formation channel",
                (
                    (
                        "SELECT code FROM giga_grades"
                        " WHERE channel_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified grade",
                        "giga_channel_grades_unverified",
                    ),
                    (
                        "SELECT code FROM giga_safety_checks"
                        " WHERE channel_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified safety check",
                        "giga_channel_checks_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="giga_channels",
            label="formation channel",
            row=row,
            target=target,
            transitions=CHANNEL_TRANSITIONS,
            audit_action="gigachan.status",
            entity="giga_channel",
            extra=extra,
        )
        return get_channel(store, code)


def active_share_bp(channels: list[Payload]) -> int | None:
    """Share of listed channels currently active, in basis points."""
    active = sum(1 for row in channels if row["status"] == "active")
    return ratio_bp(active, len(channels))
