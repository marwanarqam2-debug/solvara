"""Forecast accuracy scores: error statistics that must cohere.

A score closes one published (or superseded) forecast run with
the error statistics measured against the station's calibrated
observations over the run window: sample count, MAE and RMSE in
milli-W/m2, signed bias, MAPE and skill against persistence in
basis points, and the coverage of the window actually observed.
The statistics are checked against each other, not just ranged:
RMSE never below MAE, bias never larger in magnitude than MAE,
samples never more than the run has steps, and coverage never
claiming more of the window than the samples span -- a score
cannot flatter a model by quietly dropping the cloudy steps.
Scoring is dated no earlier than the window it judges, one live
score per run, and verification is second-person. The letter
grade is derived from MAPE and skill, never typed, so the same
numbers always earn the same grade.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import solcast_runs as runs
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day, parse_instant
from solvara.units import ratio_bp

SCORE_STATUSES = ("recorded", "verified", "void")
SCORE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": ("void",),
    "void": (),
}

_SELECT = (
    "SELECT solcast_scores.*, solcast_runs.code AS run_code,"
    " solcast_runs.model_ref AS model_ref,"
    " solcast_stations.code AS station_code"
    " FROM solcast_scores"
    " JOIN solcast_runs ON solcast_runs.id = solcast_scores.run_id"
    " JOIN solcast_stations"
    " ON solcast_stations.id = solcast_runs.station_id"
)
_SPEC: entity.Spec = (
    "code",
    ("run", "run_code"),
    ("station", "station_code"),
    "model_ref",
    "scored_on",
    "sample_count",
    "mae_milli",
    "rmse_milli",
    "bias_milli",
    "mape_bp",
    "skill_bp",
    "coverage_bp",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
score_row = entity.row_lookup(
    _SELECT, "solcast_scores", "forecast accuracy score", "solcast_score_not_found"
)


def grade_for(mape_bp: int, skill_bp: int) -> str:
    """Letter grade derived from MAPE and persistence skill."""
    if mape_bp <= 1000 and skill_bp >= 3000:
        return "A"
    if mape_bp <= 2000 and skill_bp >= 1500:
        return "B"
    if mape_bp <= 3500 and skill_bp >= 0:
        return "C"
    return "D"


def present_score(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["grade"] = grade_for(int(row["mape_bp"]), int(row["skill_bp"]))
    presented["beats_persistence"] = int(row["skill_bp"]) > 0
    return presented


get_score = entity.derived_presenter(score_row, present_score)
list_scores = entity.presenting_lister(
    "list_scores",
    _SELECT,
    _SPEC,
    "solcast_scores.scored_on, solcast_scores.code",
    (
        ("run_code", "solcast_runs.code", validate.optional_code),
        ("station_code", "solcast_stations.code", validate.optional_code),
        (
            "status",
            "solcast_scores.status",
            validate.choice_filter(SCORE_STATUSES, "status"),
        ),
    ),
    get_score,
)


def add_score(
    store: Store,
    actor: str,
    *,
    code: str,
    run_code: str,
    scored_on: str,
    sample_count: int,
    mae_milli: int,
    rmse_milli: int,
    bias_milli: int,
    mape_bp: int,
    skill_bp: int,
    coverage_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    scored = parse_day(scored_on, "scored_on")
    if sample_count <= 0:
        raise errors.ValidationError(
            "sample_count must be positive", code="solcast_sample_count_invalid"
        )
    for label, value, low, high in (
        ("mae_milli", mae_milli, 0, 1_500_000),
        ("rmse_milli", rmse_milli, 0, 1_500_000),
        ("bias_milli", bias_milli, -1_500_000, 1_500_000),
        ("mape_bp", mape_bp, 0, 20000),
        ("skill_bp", skill_bp, -10000, 10000),
        ("coverage_bp", coverage_bp, 0, 10000),
    ):
        if not low <= value <= high:
            raise errors.ValidationError(
                f"{label} must be between {low} and {high}",
                code=f"solcast_{label}_out_of_range",
            )
    if rmse_milli < mae_milli:
        raise errors.ValidationError(
            "rmse_milli cannot be below mae_milli",
            code="solcast_rmse_below_mae",
        )
    if abs(bias_milli) > mae_milli:
        raise errors.ValidationError(
            "bias_milli cannot exceed mae_milli in magnitude",
            code="solcast_bias_above_mae",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        run = runs.require_scorable_run(store, run_code)
        window_end = parse_instant(str(run["valid_to"]), "valid_to").date()
        if scored < window_end:
            raise errors.ValidationError(
                f"scored_on {scored} precedes the run window end"
                f" {window_end}; the window has not been observed yet",
                code="solcast_scored_before_window_end",
            )
        steps = runs.window_minutes(run) // int(run["step_minutes"])
        if sample_count > steps:
            raise errors.ValidationError(
                f"sample_count {sample_count} exceeds the run's" f" {steps} steps",
                code="solcast_samples_above_steps",
            )
        sampled_bp = ratio_bp(sample_count, steps) or 0
        if coverage_bp > sampled_bp:
            raise errors.ValidationError(
                f"coverage_bp {coverage_bp} claims more of the window"
                f" than {sample_count} of {steps} steps span"
                f" ({sampled_bp}bp)",
                code="solcast_coverage_above_samples",
            )
        clash = store.fetch_one(
            "SELECT code FROM solcast_scores WHERE run_id = ?" " AND status <> 'void'",
            (run["id"],),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"run {run_code} already has live score {clash['code']}",
                code="solcast_score_duplicate_run",
            )
        return entity.create_row(
            store,
            actor,
            table="solcast_scores",
            label="forecast accuracy score",
            values={
                "code": code,
                "run_id": run["id"],
                "scored_on": scored.isoformat(),
                "sample_count": sample_count,
                "mae_milli": mae_milli,
                "rmse_milli": rmse_milli,
                "bias_milli": bias_milli,
                "mape_bp": mape_bp,
                "skill_bp": skill_bp,
                "coverage_bp": coverage_bp,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="solscore.add",
            entity="solcast_score",
            detail=f"{run_code} mape {mape_bp}bp skill {skill_bp}bp",
            present_row=lambda s, c: get_score(s, c),
        )


def set_score_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SCORE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = score_row(store, code)
        entity.check_transition(
            "forecast accuracy score",
            code,
            str(row["status"]),
            target,
            SCORE_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "forecast accuracy score",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["scored_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes scored_on" f" {row['scored_on']}",
                    code="solcast_score_verified_before_scored",
                )
            extra = {"verified_by": actor, "verified_on": day}
        if target == "void" and row["status"] == "verified":
            entity.second_person(
                row,
                "verified_by",
                actor,
                "forecast accuracy score",
                code,
                "verified",
                "void it",
            )
            extra = {"verified_by": None, "verified_on": None}
        entity.apply_status_change(
            store,
            actor,
            table="solcast_scores",
            label="forecast accuracy score",
            row=row,
            target=target,
            transitions=SCORE_TRANSITIONS,
            audit_action="solscore.status",
            entity="solcast_score",
            extra=extra,
        )
        return get_score(store, code)
