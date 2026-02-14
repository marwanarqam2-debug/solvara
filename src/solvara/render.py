"""Output rendering: formatters only, no derivation lives here."""

from __future__ import annotations

import json
import sys
from typing import Any

Payload = dict[str, Any]


def emit(payload: Payload, lines: list[str], *, as_json: bool) -> None:
    if as_json:
        sys.stdout.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    else:
        for line in lines:
            sys.stdout.write(line + "\n")


def emit_error(payload: Payload, *, as_json: bool) -> None:
    if as_json:
        sys.stderr.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    else:
        line = f"error [{payload['error']}]: {payload['message']}"
        if payload.get("request_id"):
            # Same correlation id as the structured log line, so a
            # human reading terminal output can find the invocation
            # in a merged log stream without re-running with --json.
            line += f" (request_id {payload['request_id']})"
        if payload.get("error_report"):
            line += f" [report {payload['error_report']}]"
        sys.stderr.write(line + "\n")


# A column is either a bare key (heading equals the key) or a
# (key, heading) pair.
Column = str | tuple[str, str]


def _normalise(columns: list[Column]) -> list[tuple[str, str]]:
    return [(c, c) if isinstance(c, str) else c for c in columns]


def table(rows: list[Payload], columns: list[Column]) -> list[str]:
    """Render rows as an aligned text table; columns are (key, heading)."""
    pairs = _normalise(columns)
    if not rows or not pairs:
        return ["(none)"]
    widths = [
        max(len(heading), *(len(str(row.get(key, ""))) for row in rows)) for key, heading in pairs
    ]
    header = "  ".join(
        heading.ljust(width) for (_, heading), width in zip(pairs, widths, strict=True)
    )
    lines = [header, "  ".join("-" * width for width in widths)]
    for row in rows:
        lines.append(
            "  ".join(
                str(row.get(key, "")).ljust(width)
                for (key, _), width in zip(pairs, widths, strict=True)
            ).rstrip()
        )
    return lines


def kv(payload: Payload, keys: list[Column]) -> list[str]:
    pairs = _normalise(keys)
    if not pairs:
        return []
    width = max(len(label) for _, label in pairs)
    return [f"{label.ljust(width)}  {payload.get(key, '')}" for key, label in pairs]
