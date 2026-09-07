"""Thin CLI: parse, call a domain function, format. Exit codes 0/1/2."""

from __future__ import annotations

import argparse
import logging
import os
import sqlite3
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from solvara import (
    __version__,
    cli_agri,
    cli_alarms,
    cli_ancillary,
    cli_asset_life,
    cli_assets,
    cli_avnx,
    cli_battery,
    cli_bessfire,
    cli_blackstart,
    cli_brec,
    cli_bswap,
    cli_budget,
    cli_carbon,
    cli_ccon,
    cli_ccus,
    cli_community_solar,
    cli_complaints,
    cli_contractors,
    cli_contracts,
    cli_core,
    cli_costing,
    cli_cppa,
    cli_crew,
    cli_csp,
    cli_cspt,
    cli_cyber,
    cli_dac,
    cli_dcw,
    cli_decom,
    cli_decommissioning,
    cli_desal,
    cli_district_heat,
    cli_dlr,
    cli_documents,
    cli_dra,
    cli_dri,
    cli_efuels,
    cli_egs,
    cli_ev,
    cli_ev_network,
    cli_flexibility,
    cli_flicker,
    cli_forecasting,
    cli_fpv,
    cli_fwm,
    cli_gcb,
    cli_gck,
    cli_geoheat,
    cli_geothermal,
    cli_giga,
    cli_glith,
    cli_go,
    cli_grid,
    cli_gridforming,
    cli_gtes,
    cli_guarantee,
    cli_h2net,
    cli_hxt,
    cli_hybrid,
    cli_hydrogen,
    cli_ihp,
    cli_indexation,
    cli_insurance,
    cli_interconnect,
    cli_land,
    cli_ldes,
    cli_ldts,
    cli_lease,
    cli_maintenance,
    cli_marine,
    cli_market,
    cli_metering,
    cli_nh3,
    cli_noise,
    cli_ofl,
    cli_ofs,
    cli_ohp,
    cli_oss,
    cli_p2p,
    cli_parts,
    cli_performance,
    cli_phc,
    cli_planning,
    cli_portfolio,
    cli_procurement,
    cli_ptan,
    cli_pvm,
    cli_pvre,
    cli_recycling,
    cli_recycling_ops,
    cli_reporting,
    cli_resilience,
    cli_restoration,
    cli_retrofit,
    cli_saf,
    cli_safety_access,
    cli_scp,
    cli_sdt,
    cli_secondlife,
    cli_settlements,
    cli_site_permits,
    cli_sites,
    cli_smr,
    cli_soiling,
    cli_solcast,
    cli_telemetry,
    cli_tidal,
    cli_tlag,
    cli_topology,
    cli_training,
    cli_v2gagg,
    cli_vpp,
    cli_warranty_env,
    cli_weather,
    cli_wec,
    cli_windrec,
    cli_wrp,
)
from solvara.access import authorize
from solvara.cli_mutating import ADMIN_ONLY, MUTATING
from solvara.error_reports import write_error_report
from solvara.error_tracking import capture_error, configure_error_tracking
from solvara.errors import SolvaraError
from solvara.observability import (
    configure_logging,
    log_command,
    log_command_started,
    log_event,
    reset_request_id,
    resolve_request_id,
    set_request_id,
)
from solvara.render import Payload, emit, emit_error
from solvara.store import Store

Handler = Callable[[argparse.Namespace, Store], tuple[Payload, list[str], int]]
Registrar = Callable[[Any], None]

REGISTRARS: tuple[Registrar, ...] = (
    cli_core.register,
    cli_contracts.register,
    cli_sites.register,
    cli_assets.register,
    cli_battery.register,
    cli_metering.register,
    cli_settlements.register,
    cli_maintenance.register,
    cli_crew.register,
    cli_parts.register,
    cli_decommissioning.register,
    cli_forecasting.register,
    cli_grid.register,
    cli_reporting.register,
    cli_telemetry.register,
    cli_indexation.register,
    cli_planning.register,
    cli_safety_access.register,
    cli_warranty_env.register,
    cli_alarms.register,
    cli_lease.register,
    cli_site_permits.register,
    cli_insurance.register,
    cli_costing.register,
    cli_contractors.register,
    cli_budget.register,
    cli_topology.register,
    cli_guarantee.register,
    cli_procurement.register,
    cli_documents.register,
    cli_training.register,
    cli_portfolio.register,
    cli_weather.register,
    cli_performance.register,
    cli_market.register,
    cli_ancillary.register,
    cli_asset_life.register,
    cli_carbon.register,
    cli_cyber.register,
    cli_hydrogen.register,
    cli_land.register,
    cli_ev.register,
    cli_ev_network.register,
    cli_recycling.register,
    cli_recycling_ops.register,
    cli_noise.register,
    cli_flicker.register,
    cli_complaints.register,
    cli_blackstart.register,
    cli_resilience.register,
    cli_restoration.register,
    cli_flexibility.register,
    cli_ldes.register,
    cli_agri.register,
    cli_marine.register,
    cli_geothermal.register,
    cli_soiling.register,
    cli_tidal.register,
    cli_csp.register,
    cli_community_solar.register,
    cli_district_heat.register,
    cli_pvm.register,
    cli_efuels.register,
    cli_retrofit.register,
    cli_ccus.register,
    cli_secondlife.register,
    cli_smr.register,
    cli_h2net.register,
    cli_vpp.register,
    cli_p2p.register,
    cli_fpv.register,
    cli_desal.register,
    cli_geoheat.register,
    cli_windrec.register,
    cli_bessfire.register,
    cli_interconnect.register,
    cli_cppa.register,
    cli_hybrid.register,
    cli_gridforming.register,
    cli_decom.register,
    cli_dlr.register,
    cli_dra.register,
    cli_ldts.register,
    cli_v2gagg.register,
    cli_avnx.register,
    cli_ofl.register,
    cli_brec.register,
    cli_glith.register,
    cli_phc.register,
    cli_scp.register,
    cli_wrp.register,
    cli_tlag.register,
    cli_sdt.register,
    cli_hxt.register,
    cli_fwm.register,
    cli_oss.register,
    cli_pvre.register,
    cli_gtes.register,
    cli_go.register,
    cli_wec.register,
    cli_solcast.register,
    cli_cspt.register,
    cli_egs.register,
    cli_ofs.register,
    cli_giga.register,
    cli_dri.register,
    cli_dac.register,
    cli_saf.register,
    cli_ihp.register,
    cli_gck.register,
    cli_gcb.register,
    cli_dcw.register,
    cli_ccon.register,
    cli_ohp.register,
    cli_bswap.register,
    cli_ptan.register,
    cli_nh3.register,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="solvara",
        description="Operations CLI for renewable-energy generation fleets.",
    )
    parser.add_argument("--db", default=os.environ.get("SOLVARA_DB", "solvara.db"))
    parser.add_argument("--actor", default=os.environ.get("SOLVARA_ACTOR", ""))
    parser.add_argument("--json", action="store_true", help="emit JSON instead of text")
    parser.add_argument(
        "--request-id",
        default="",
        help="correlation id for structured logs and error payloads"
        " (or SOLVARA_REQUEST_ID; minted per invocation when omitted)",
    )
    parser.add_argument(
        "--error-report-dir",
        default="",
        help="directory for structured error reports"
        " (or SOLVARA_ERROR_REPORT_DIR; default <db>.errors beside the database)",
    )
    parser.add_argument("--version", action="version", version=f"solvara {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    for register in REGISTRARS:
        register(sub)
    return parser


_PARSER: argparse.ArgumentParser | None = None


def _cached_parser() -> argparse.ArgumentParser:
    """The process-wide parser, built once.

    Registering 400+ leaves costs far more than running one command,
    and the declaration never changes within a process, so ``main``
    reuses one parser instead of rebuilding it per invocation. The
    ``--db``/``--actor`` environment defaults are read on first use.
    """
    global _PARSER
    if _PARSER is None:
        _PARSER = build_parser()
    return _PARSER


def leaf_commands(parser: argparse.ArgumentParser) -> list[str]:
    """All leaf command paths, e.g. ``site add``; used by docs guard tests."""
    found: list[str] = []

    def walk(current: argparse.ArgumentParser, prefix: str) -> None:
        for action in current._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, child in action.choices.items():
                    walk(child, f"{prefix} {name}".strip())
        if prefix and current.get_default("handler") is not None:
            found.append(prefix)

    walk(parser, "")
    return sorted(found)


def command_path(args: argparse.Namespace) -> str:
    action = getattr(args, f"{args.command}_action", None)
    return f"{args.command} {action}" if action else str(args.command)


def _silence_broken_pipe() -> None:
    """Point stdout/stderr at devnull after a broken pipe.

    The reader closed the pipe (``solvara ... | head``); the
    command itself already answered, so its status stands. The
    redirect keeps the interpreter's shutdown flush from raising
    a second BrokenPipeError over the first.
    """
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        os.dup2(devnull, sys.stderr.fileno())
    except (OSError, ValueError):
        pass


def _fail(
    args: argparse.Namespace,
    started: float,
    *,
    code: str,
    message: str,
    status: int,
    request_id: str = "",
    exc: BaseException | None = None,
) -> int:
    """Close a failed command: lifecycle log, error report, payload.

    One funnel for typed errors, database errors, refused request
    ids and unexpected crashes, so every failure is logged and
    tracked the same way. The report write is best-effort; when it
    lands, its path joins the payload as ``error_report``.
    """
    actor = str(args.actor or "")
    report = write_error_report(
        command=command_path(args),
        actor=actor,
        request_id=request_id,
        error_code=code,
        message=message,
        exit_status=status,
        started=started,
        db_path=Path(args.db),
        explicit_dir=str(getattr(args, "error_report_dir", "") or ""),
        exc=exc,
    )
    log_command(command_path(args), actor, status, started, error_code=code)
    # Hosted error tracking sees only bug/environment failures
    # (internal_error, database_error); typed domain answers are
    # not defects and stay local. Inactive without a DSN + extra.
    tracking_id = capture_error(
        exc,
        code=code,
        command=command_path(args),
        request_id=request_id,
        exit_status=status,
    )
    payload: dict[str, str] = {"error": code, "message": message}
    if tracking_id is not None:
        payload["error_tracking_id"] = tracking_id
    if request_id:
        payload["request_id"] = request_id
    if report is not None:
        payload["error_report"] = str(report)
    try:
        emit_error(payload, as_json=bool(args.json))
    except BrokenPipeError:
        _silence_broken_pipe()
    return status


def main(argv: list[str] | None = None) -> int:
    args = _cached_parser().parse_args(argv)
    handler: Handler = args.handler
    started = time.monotonic()
    configure_logging()
    configure_error_tracking()
    try:
        request_id = resolve_request_id(str(args.request_id or ""))
    except ValueError as exc:
        # A supplied id that cannot be logged verbatim is unusable
        # input (exit 2); minting a substitute would silently break
        # the caller's correlation, so refuse before opening the db.
        return _fail(args, started, code="bad_request_id", message=str(exc), status=2)
    token = set_request_id(request_id)
    try:
        return _run(args, handler, started, request_id)
    finally:
        reset_request_id(token)


def _run(args: argparse.Namespace, handler: Handler, started: float, request_id: str) -> int:
    """Execute one parsed command under its bound request id."""
    # Opening lifecycle record before the database is even opened:
    # its absence of a matching finish marks a mid-command death.
    log_command_started(command_path(args), str(args.actor or ""))
    try:
        with Store(Path(args.db)) as store:
            store.migrate()
            path = command_path(args)
            try:
                authorize(
                    store,
                    str(args.actor or ""),
                    mutating=path in MUTATING,
                    admin_only=path in ADMIN_ONLY,
                )
            except SolvaraError as exc:
                # Denied mutations are the security-relevant subset
                # of refusals; give wrappers their own event/level
                # instead of making them re-derive it from the
                # lifecycle record's error code.
                log_event(
                    "authorization_denied",
                    level=logging.WARNING,
                    component="access",
                    command=path,
                    actor=str(args.actor or ""),
                    error=exc.code,
                )
                raise
            payload, lines, status = handler(args, store)
    except SolvaraError as exc:
        return _fail(
            args,
            started,
            code=exc.code,
            message=exc.message,
            status=exc.exit_status,
            request_id=request_id,
            exc=exc,
        )
    except sqlite3.Error as exc:
        return _fail(
            args,
            started,
            code="database_error",
            message=str(exc),
            status=2,
            request_id=request_id,
            exc=exc,
        )
    except Exception as exc:  # crash-tracking boundary, see below
        # An unexpected exception is a bug, not an answer: track it
        # as a crash report with frames, answer with the stable
        # internal_error code and exit 2 instead of a raw traceback
        # a wrapper cannot parse. KeyboardInterrupt/SystemExit are
        # BaseExceptions and still propagate untouched.
        return _fail(
            args,
            started,
            code="internal_error",
            message=f"unexpected {type(exc).__name__}: {exc}",
            status=2,
            request_id=request_id,
            exc=exc,
        )
    log_command(command_path(args), str(args.actor or ""), status, started)
    try:
        emit(payload, lines, as_json=bool(args.json))
    except BrokenPipeError:
        _silence_broken_pipe()
    return status


if __name__ == "__main__":
    sys.exit(main())
