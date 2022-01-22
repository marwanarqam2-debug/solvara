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
        sys.stderr.write(f"error [{payload['error']}]: {payload['message']}\n")


def table(rows: list[Payload], columns: list[tuple[str, str]]) -> list[str]:
    """Render rows as an aligned text table; columns are (key, heading)."""
    if not rows:
        return ["(none)"]
    widths = [
        max(len(heading), *(len(str(row.get(key, ""))) for row in rows)) for key, heading in columns
    ]
    header = "  ".join(
        heading.ljust(width) for (_, heading), width in zip(columns, widths, strict=True)
    )
    lines = [header, "  ".join("-" * width for width in widths)]
    for row in rows:
        lines.append(
            "  ".join(
                str(row.get(key, "")).ljust(width)
                for (key, _), width in zip(columns, widths, strict=True)
            ).rstrip()
        )
    return lines


def kv(payload: Payload, keys: list[tuple[str, str]]) -> list[str]:
    width = max(len(label) for _, label in keys)
    return [f"{label.ljust(width)}  {payload.get(key, '')}" for key, label in keys]
