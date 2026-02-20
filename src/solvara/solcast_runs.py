"""Solar forecast runs: one model issue over one valid window.

A run is one issue of one named model (with its version) for one
active station: when it was issued, the window it is valid for,
its step, and the irradiance summary it predicts -- peak and mean
global horizontal irradiance in milli-W/m2 and the clear-sky index
in basis points. The summary must be physically coherent: mean
never above peak, neither above the 1500 W/m2 envelope a broken
feed would breach, the window a whole number of steps and at most
seven days, and the issue instant inside the two days before the
window closes (a day-ahead issue or an intra-window nowcast, never
a back-filled forecast pretending to have been issued). Publishing
is second-person and refuses to overlap another published run of
the same model for the same station, so downstream consumers never
face two live issues claiming the same window; superseding is how
a fresher issue replaces one. Step count, horizon and score state
are derived, never typed.

Distinct from generation forecasting (plant output in watts) and
from weather observations (what was measured): a run is what the
model said the irradiance would be, kept so accuracy scoring can
judge it against what the calibrated station then measured.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import solcast_stations as stations
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, format_instant, parse_instant

RUN_STATUSES = ("draft", "published", "superseded", "void")
RUN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("published", "void"),
    "published": ("superseded", "void"),
    "superseded": (),
    "void": (),
}
STEP_MINUTES = (5, 15, 30, 60, 180, 360, 1440)
MAX_WINDOW_MINUTES = 7 * 24 * 60
MAX_GHI_MILLI = 1_500_000

_SELECT = (
    "SELECT solcast_runs.*, solcast_stations.code AS station_code"
    " FROM solcast_runs"
    " JOIN solcast_stations"
    " ON solcast_stations.id = solcast_runs.station_id"
)
_SPEC: entity.Spec = (
    "code",
    ("station", "station_code"),
    "model_ref",
    "model_version",
    "issued_at",
    "valid_from",
    "valid_to",
    "step_minutes",
    "peak_ghi_milli",
    "mean_ghi_milli",
    "clear_sky_index_bp",
    "status",
    "created_by",
    "published_by",
    "published_on",
    *entity.SPEC_TAIL,
)
run_row = entity.row_lookup(_SELECT, "solcast_runs", "solar forecast run", "solcast_run_not_found")


def window_minutes(row: Row) -> int:
    start = parse_instant(str(row["valid_from"]), "valid_from")
    end = parse_instant(str(row["valid_to"]), "valid_to")
    return int((end - start).total_seconds()) // 60


def present_run(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    minutes = window_minutes(row)
    presented["window_minutes"] = minutes
    presented["steps"] = minutes // int(row["step_minutes"])
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM solcast_scores"
            "   WHERE run_id = ? AND status <> 'void') AS scores,"
            " (SELECT COUNT(*) FROM solcast_scores"
            "   WHERE run_id = ? AND status = 'verified')"
            "   AS verified_scores,"
            " (SELECT mape_bp FROM solcast_scores"
            "   WHERE run_id = ? AND status = 'verified')"
            "   AS verified_mape_bp",
            (row["id"],) * 3,
        )
    )
    presented.update(entity.int_totals(totals, "scores", "verified_scores"))
    presented["verified_mape_bp"] = totals["verified_mape_bp"]
    return presented


get_run = entity.derived_presenter(run_row, present_run)
list_runs = entity.presenting_lister(
    "list_runs",
    _SELECT,
    _SPEC,
    "solcast_runs.valid_from, solcast_runs.code",
    (
        ("station_code", "solcast_stations.code", validate.optional_code),
        ("model_ref", "solcast_runs.model_ref", validate.name_filter("model_ref")),
        (
            "status",
            "solcast_runs.status",
            validate.choice_filter(RUN_STATUSES, "status"),
        ),
    ),
    get_run,
)


def require_scorable_run(store: Store, code: str) -> Row:
    """Run row for an accuracy score; drafts were never issued."""
    row = run_row(store, code)
    if row["status"] not in ("published", "superseded"):
        raise errors.ConflictError(
            f"solar forecast run {code} is {row['status']};"
            " only a published or superseded run can be scored",
            code="solcast_run_not_scorable",
        )
    return row


def add_run(
    store: Store,
    actor: str,
    *,
    code: str,
    station_code: str,
    model_ref: str,
    model_version: str,
    issued_at: str,
    valid_from: str,
    valid_to: str,
    step_minutes: int,
    peak_ghi_milli: int,
    mean_ghi_milli: int,
    clear_sky_index_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    model_ref = validate.require_name(model_ref, "model_ref", max_len=80)
    model_version = validate.require_name(model_version, "model_version", max_len=40)
    issued = parse_instant(issued_at, "issued_at")
    start = parse_instant(valid_from, "valid_from")
    end = parse_instant(valid_to, "valid_to")
    if end <= start:
        raise errors.ValidationError(
            "valid_to must follow valid_from", code="solcast_run_window_inverted"
        )
    minutes = int((end - start).total_seconds()) // 60
    if minutes > MAX_WINDOW_MINUTES:
        raise errors.ValidationError(
            "a forecast run window is at most seven days",
            code="solcast_run_window_too_long",
        )
    if step_minutes not in STEP_MINUTES:
        raise errors.ValidationError(
            f"step_minutes must be one of {STEP_MINUTES}",
            code="solcast_step_minutes_unsupported",
        )
    if minutes % step_minutes:
        raise errors.ValidationError(
            f"window of {minutes} minutes is not a whole number of" f" {step_minutes}-minute steps",
            code="solcast_run_window_not_stepped",
        )
    if issued >= end:
        raise errors.ValidationError(
            "issued_at must precede valid_to; a forecast issued after"
            " its window closes is a back-fill",
            code="solcast_run_issued_after_window",
        )
    if (start - issued).total_seconds() > 48 * 3600:
        raise errors.ValidationError(
            "issued_at is more than 48 hours before valid_from;"
            " that is a stale issue, not a forecast",
            code="solcast_run_issued_too_early",
        )
    for label, value in (
        ("peak_ghi_milli", peak_ghi_milli),
        ("mean_ghi_milli", mean_ghi_milli),
    ):
        if not 0 <= value <= MAX_GHI_MILLI:
            raise errors.ValidationError(
                f"{label} must be between 0 and {MAX_GHI_MILLI}",
                code=f"solcast_{label}_out_of_range",
            )
    if mean_ghi_milli > peak_ghi_milli:
        raise errors.ValidationError(
            "mean_ghi_milli cannot exceed peak_ghi_milli",
            code="solcast_mean_above_peak",
        )
    if not 0 <= clear_sky_index_bp <= 12000:
        raise errors.ValidationError(
            "clear_sky_index_bp must be between 0 and 12000",
            code="solcast_clear_sky_index_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        station = stations.require_active_station(store, station_code)
        return entity.create_row(
            store,
            actor,
            table="solcast_runs",
            label="solar forecast run",
            values={
                "code": code,
                "station_id": station["id"],
                "model_ref": model_ref,
                "model_version": model_version,
                "issued_at": format_instant(issued),
                "valid_from": format_instant(start),
                "valid_to": format_instant(end),
                "step_minutes": step_minutes,
                "peak_ghi_milli": peak_ghi_milli,
                "mean_ghi_milli": mean_ghi_milli,
                "clear_sky_index_bp": clear_sky_index_bp,
                "status": "draft",
                "created_by": actor,
                "published_by": None,
                "published_on": None,
                "note": note,
            },
            audit_action="solrun.add",
            entity="solcast_run",
            detail=f"{station_code} {model_ref} {model_version}",
            present_row=lambda s, c: get_run(s, c),
        )


def set_run_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, RUN_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = run_row(store, code)
        entity.check_transition(
            "solar forecast run", code, str(row["status"]), target, RUN_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "published":
            entity.second_person(
                row,
                "created_by",
                actor,
                "solar forecast run",
                code,
                "drafted",
                "publish it",
            )
            clash = store.fetch_one(
                "SELECT code FROM solcast_runs WHERE station_id = ?"
                " AND model_ref = ? AND status = 'published'"
                " AND valid_from < ? AND valid_to > ?"
                " ORDER BY code LIMIT 1",
                (
                    row["station_id"],
                    row["model_ref"],
                    row["valid_to"],
                    row["valid_from"],
                ),
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"published run {clash['code']} already covers this"
                    f" window for model {row['model_ref']}; supersede"
                    " it before publishing a replacement",
                    code="solcast_run_published_overlap",
                )
            extra = {"published_by": actor, "published_on": day}
        if target == "void":
            entity.require_no_blockers(
                store,
                row,
                "solar forecast run",
                (
                    (
                        "SELECT code FROM solcast_scores"
                        " WHERE run_id = ? AND status <> 'void'"
                        " ORDER BY code LIMIT 1",
                        "live accuracy score",
                        "solcast_scores_live",
                    ),
                ),
            )
            if row["status"] == "published":
                extra = {"published_by": None, "published_on": None}
        entity.apply_status_change(
            store,
            actor,
            table="solcast_runs",
            label="solar forecast run",
            row=row,
            target=target,
            transitions=RUN_TRANSITIONS,
            audit_action="solrun.status",
            entity="solcast_run",
            extra=extra,
        )
        return get_run(store, code)
