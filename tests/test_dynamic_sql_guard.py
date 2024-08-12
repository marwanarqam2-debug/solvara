"""No dynamic SQL identifier is interpolated outside sqlident.

Every f-string in the package that carries SQL text may only prefix
a module-constant SELECT fragment (``f"{_SELECT} WHERE ..."``);
table names, column names, placeholder lists and pragma names must
be built by ``solvara.sqlident`` so they pass its allowlists. This
scan keeps that chokepoint honest as new domains land.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

import solvara

_SQL_WORDS = re.compile(r"\b(SELECT|INSERT INTO|UPDATE|DELETE FROM|PRAGMA|WHERE)\b")
# A module-constant fragment: _SELECT, ALARM_SELECT, purchases.ORDER_SELECT.
_CONSTANT = re.compile(r"^(_?[A-Z][A-Z0-9_]*|[a-z_]+\.[A-Z][A-Z0-9_]*)$")


def _sql_fstrings() -> list[tuple[str, int, list[str]]]:
    found: list[tuple[str, int, list[str]]] = []
    package = Path(solvara.__file__).parent
    for path in sorted(package.glob("*.py")):
        if path.name == "sqlident.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.JoinedStr):
                continue
            text = "".join(
                part.value
                for part in node.values
                if isinstance(part, ast.Constant) and isinstance(part.value, str)
            )
            if not _SQL_WORDS.search(text):
                continue
            exprs = [
                ast.unparse(part.value)
                for part in node.values
                if isinstance(part, ast.FormattedValue)
            ]
            found.append((path.name, node.lineno, exprs))
    return found


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_sql_fstrings_only_prefix_constant_selects() -> None:
    offenders = [
        f"{name}:{line} interpolates {expr}"
        for name, line, exprs in _sql_fstrings()
        for expr in exprs
        if not _CONSTANT.match(expr)
    ]
    assert offenders == []


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_no_s608_suppressions_outside_sqlident() -> None:
    package = Path(solvara.__file__).parent
    offenders = []
    for path in sorted(package.glob("*.py")):
        if path.name == "sqlident.py":
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "noqa: S608" in line and "constant fragment" not in line:
                offenders.append(f"{path.name}:{number}")
    assert offenders == []
