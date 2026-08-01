"""Bulk CSV import with per-row typed failures.

Field data arrives in spreadsheets, not one command at a time. A
bulk import runs in one transaction with a savepoint per row: good
rows land, bad rows roll back to their savepoint and are reported
with their line number and the domain error code, and the answer is
partial (exit 1 at the CLI) whenever any row failed. Nothing is
silently skipped and a bad row never poisons its neighbours.
Supported kinds: meter readings, telemetry samples and weather
observations (the high-volume feeds), plus the land-lease,
site-permit and insurance policy registers, which arrive as
spreadsheet extracts when a site changes hands.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Callable
from pathlib import Path

from solvara import insurance, leases, site_permits, weather
from solvara.errors import SolvaraError, ValidationError
from solvara.metering import add_reading
from solvara.render import Payload
from solvara.store import Store
from solvara.telemetry import record_sample
from solvara.units import (
    parse_energy_wh,
    parse_milliunits,
    parse_money_cents,
    parse_optional_money_cents,
    parse_percent_bp,
)

BULK_KINDS = ("readings", "samples", "weather", "leases", "sitepermits", "policies")
_COLUMNS: dict[str, tuple[str, ...]] = {
    "readings": ("meter", "at", "cumulative_kwh"),
    "samples": ("channel", "at", "value"),
    "weather": ("code", "station", "at"),
    "leases": (
        "code",
        "site",
        "landlord",
        "parcel",
        "area_m2",
        "starts_on",
        "ends_on",
        "annual_rent_usd",
    ),
    "sitepermits": ("code", "site", "kind", "authority", "reference"),
    "policies": (
        "code",
        "insurer",
        "kind",
        "starts_on",
        "ends_on",
        "premium_usd",
        "cover_limit_usd",
    ),
}
_MAX_ROWS = 10_000


def _import_reading(store: Store, actor: str, row: dict[str, str]) -> None:
    add_reading(
        store,
        actor,
        meter_code=row["meter"],
        at=row["at"],
        cumulative_wh=parse_energy_wh(row["cumulative_kwh"], "cumulative_kwh"),
        quality=row.get("quality") or "actual",
        is_reset=_bool_field(row, "is_reset"),
        note=row.get("note") or "",
    )


def _import_sample(store: Store, actor: str, row: dict[str, str]) -> None:
    record_sample(
        store,
        actor,
        channel_code=row["channel"],
        at=row["at"],
        value_milli=parse_milliunits(row["value"], "value"),
        quality=row.get("quality") or "good",
        source=row.get("source") or "",
    )


def _import_weather(store: Store, actor: str, row: dict[str, str]) -> None:
    metrics: dict[str, int | None] = {}
    for field, column in weather.METRIC_FIELDS.items():
        text = row.get(field) or ""
        if not text:
            metrics[column] = None
        elif column == "wind_dir_deg":
            metrics[column] = _int_field(row, field, 0)
        else:
            metrics[column] = parse_milliunits(text, field)
    weather.record_observation(
        store,
        actor,
        code=row["code"],
        station_code=row["station"],
        at=row["at"],
        quality=row.get("quality") or "actual",
        source=row.get("source") or "",
        note=row.get("note") or "",
        **metrics,
    )


_INT_RE = re.compile(r"^-?[0-9]+$")


def _int_field(row: dict[str, str], field: str, default: int) -> int:
    text = row.get(field) or ""
    if not text:
        return default
    # int() alone would read "1_000" and non-ASCII digits as a
    # number; a spreadsheet cell is plain decimal or it is refused.
    if not _INT_RE.match(text):
        raise ValidationError(f"{field} is not an integer: {text!r}", code="not_a_number")
    return int(text)


_TRUE_TEXT = ("1", "true", "yes")
_FALSE_TEXT = ("", "0", "false", "no")


def _bool_field(row: dict[str, str], field: str) -> bool:
    """Boolean cell, refused when it is neither spelling.

    Anything outside the true set used to read as False, so a
    mistyped ``treu`` silently imported a lease with no renewal
    option (or a reading that was not a reset) instead of failing
    its row like every other bad cell.
    """
    text = (row.get(field) or "").lower()
    if text in _TRUE_TEXT:
        return True
    if text in _FALSE_TEXT:
        return False
    raise ValidationError(
        f"{field} is not a boolean (1/true/yes or 0/false/no): {text!r}",
        code="bad_boolean",
    )


def _import_lease(store: Store, actor: str, row: dict[str, str]) -> None:
    leases.add_lease(
        store,
        actor,
        code=row["code"],
        site_code=row["site"],
        landlord=row["landlord"],
        parcel_ref=row["parcel"],
        area_m2=_int_field(row, "area_m2", 0),
        starts_on=row["starts_on"],
        ends_on=row["ends_on"],
        annual_rent_cents=parse_money_cents(row["annual_rent_usd"], "annual_rent_usd"),
        rent_escalation_bp=parse_percent_bp(row.get("escalation_percent") or "0", "escalation"),
        payment_frequency=row.get("frequency") or "monthly",
        notice_period_days=_int_field(row, "notice_days", 90),
        renewal_option=_bool_field(row, "renewal_option"),
        note=row.get("note") or "",
    )


def _import_site_permit(store: Store, actor: str, row: dict[str, str]) -> None:
    site_permits.add_permit(
        store,
        actor,
        code=row["code"],
        site_code=row["site"],
        kind=row["kind"],
        authority=row["authority"],
        reference=row["reference"],
        conditions=row.get("conditions") or "",
        issued_on=row.get("issued_on") or None,
        expires_on=row.get("expires_on") or None,
    )


def _import_policy(store: Store, actor: str, row: dict[str, str]) -> None:
    insurance.add_policy(
        store,
        actor,
        code=row["code"],
        site_code=row.get("site") or None,
        asset_code=row.get("asset") or None,
        insurer=row["insurer"],
        kind=row["kind"],
        starts_on=row["starts_on"],
        ends_on=row["ends_on"],
        premium_cents=parse_money_cents(row["premium_usd"], "premium_usd"),
        deductible_cents=parse_optional_money_cents(row.get("deductible_usd"), "deductible") or 0,
        cover_limit_cents=parse_money_cents(row["cover_limit_usd"], "cover_limit_usd"),
    )


_IMPORTERS: dict[str, Callable[[Store, str, dict[str, str]], None]] = {
    "readings": _import_reading,
    "samples": _import_sample,
    "weather": _import_weather,
    "leases": _import_lease,
    "sitepermits": _import_site_permit,
    "policies": _import_policy,
}


def parse_csv(text: str, kind: str) -> list[tuple[int, dict[str, str]]]:
    """Parse CSV text into (line_number, row) pairs, header checked."""
    if kind not in BULK_KINDS:
        raise ValidationError(f"unknown bulk kind {kind!r}", code="bad_kind")
    # Spreadsheet exports often carry a UTF-8 byte-order mark;
    # left in place it glues itself to the first header name and
    # the file reads as missing that column.
    if "\x00" in text:
        raise ValidationError("bulk file contains NUL bytes", code="bad_csv")
    reader = csv.DictReader(io.StringIO(text.removeprefix("\ufeff")))
    try:
        fieldnames = reader.fieldnames
    except csv.Error as exc:
        raise ValidationError(f"bulk file is not readable CSV: {exc}", code="bad_csv") from exc
    if fieldnames is None:
        raise ValidationError("bulk file has no header row", code="bad_csv")
    header = [name.strip() for name in fieldnames]
    named = [name for name in header if name]
    duplicates = sorted({name for name in named if named.count(name) > 1})
    if duplicates:
        # DictReader would keep only the last duplicate column and
        # silently drop the earlier values, so refuse the file.
        raise ValidationError(
            f"bulk {kind} file repeats columns: {', '.join(duplicates)}",
            code="bad_csv",
        )
    missing = [column for column in _COLUMNS[kind] if column not in header]
    if missing:
        raise ValidationError(
            f"bulk {kind} file is missing columns: {', '.join(missing)}",
            code="bad_csv",
        )
    rows: list[tuple[int, dict[str, str]]] = []
    try:
        for raw in reader:
            # Physical line the row starts on: blank lines and
            # quoted newlines move it past a plain row count, and
            # failure reports must point at the real spreadsheet row.
            # reader.line_num is the row's last physical line; the
            # newlines embedded in quoted values span the rest.
            embedded = sum(
                (value or "").count("\n") for value in raw.values() if isinstance(value, str)
            ) + sum(value.count("\n") for value in raw.get(None) or [])
            line_number = reader.line_num - embedded
            extra = [value.strip() for value in raw.get(None) or []]
            if any(extra):
                raise ValidationError(
                    f"bulk {kind} line {line_number} has more fields than the header",
                    code="bad_csv",
                )
            row = {
                (key or "").strip(): (value or "").strip()
                for key, value in raw.items()
                if key is not None
            }
            if not any(row.values()):
                continue
            rows.append((line_number, row))
    except csv.Error as exc:
        # Oversize fields and other csv module refusals are bad
        # input (exit 2), not an internal error.
        raise ValidationError(f"bulk file is not readable CSV: {exc}", code="bad_csv") from exc
    if len(rows) > _MAX_ROWS:
        raise ValidationError(
            f"bulk file has {len(rows)} rows; the limit is {_MAX_ROWS}",
            code="too_many_rows",
        )
    return rows


def import_rows(
    store: Store, actor: str, *, kind: str, rows: list[tuple[int, dict[str, str]]]
) -> Payload:
    """Import parsed rows, one savepoint each, failures itemised."""
    if kind not in BULK_KINDS:
        raise ValidationError(f"unknown bulk kind {kind!r}", code="bad_kind")
    importer = _IMPORTERS[kind]
    imported = 0
    failures: list[Payload] = []
    with store.transaction():
        for line_number, row in rows:
            store.execute("SAVEPOINT bulk_row")
            try:
                importer(store, actor, row)
            except SolvaraError as exc:
                store.execute("ROLLBACK TO bulk_row")
                store.execute("RELEASE bulk_row")
                failures.append({"line": line_number, "error": exc.code, "message": str(exc)})
            else:
                store.execute("RELEASE bulk_row")
                imported += 1
        store.audit(
            actor,
            "bulk.import",
            "bulk",
            kind,
            f"imported={imported} failed={len(failures)}",
        )
    return {
        "kind": kind,
        "rows": len(rows),
        "imported": imported,
        "failed": len(failures),
        "failures": failures,
        "partial": bool(failures),
    }


def import_file(store: Store, actor: str, *, kind: str, path: str) -> Payload:
    file_path = Path(path)
    if not file_path.is_file():
        raise ValidationError(f"bulk file {path} does not exist", code="not_found")
    try:
        text = file_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValidationError(f"cannot read bulk file {path}: {exc}", code="bad_csv") from exc
    rows = parse_csv(text, kind)
    result = import_rows(store, actor, kind=kind, rows=rows)
    result["path"] = path
    return result
