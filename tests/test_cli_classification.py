"""CLI surface classification: mutating leaves cannot drift from auth.

Authorization decides from ``cli_mutating.MUTATING`` whether a leaf
needs a writer (and ``ADMIN_ONLY`` whether it needs an admin). Each
domain suite pins its own leaves, but nothing pinned the whole
surface: a new register whose ``add``/``status`` leaf was forgotten
in ``cli_mutating`` would be treated as a read and skip the writer
check. These tests walk the real parser and hold every leaf to the
classification its verb implies, with the handful of genuinely
ambiguous verbs named explicitly so a new one is a deliberate
decision, not an accident.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict

import pytest

from solvara.cli import REGISTRARS, build_parser, leaf_commands
from solvara.cli_mutating import ADMIN_ONLY, MUTATING

PARSER = build_parser()
LEAVES = leaf_commands(PARSER)
LEAF_SET = set(LEAVES)

# Verbs that always mutate: every leaf ending in one of these must be
# classified mutating. ``status`` is the register lifecycle verb;
# the bare top-level ``status`` command is the one exception below.
MUTATING_VERBS = (
    "add",
    "approve",
    "cancel",
    "complete",
    "confirm",
    "lock",
    "reject",
    "retire",
    "settle",
    "status",
    "submit",
    "void",
    "withdraw",
)

# Verbs that never mutate: a leaf ending in one of these classified
# mutating would demand a writer for a pure read.
READ_VERBS = (
    "export",
    "history",
    "ledger",
    "list",
    "overdue",
    "report",
    "show",
    "summary",
    "trend",
)

# Leaves whose verb is ambiguous across the surface, classified by
# hand. ``incident report`` files a report (mutates); every other
# ``report`` leaf reads. The bare ``status``/``verify`` commands are
# the fleet status and database verification reads.
AMBIGUOUS_MUTATING = {
    "alarm evaluate",
    "battery plan",
    "dispute review",
    "flexevent baseline",
    "incident report",
    "lease schedule",
    "part reorder",
}
AMBIGUOUS_READS = {
    "clause evaluate",
    "clause schedule",
    "document review",
    "performance baseline",
    "purchase reorder",
    "sequence plan",
    "status",
    "valuation schedule",
    "verify",
}


def _parsers() -> list[tuple[str, argparse.ArgumentParser]]:
    found: list[tuple[str, argparse.ArgumentParser]] = []

    def walk(current: argparse.ArgumentParser, prefix: str) -> None:
        found.append((prefix, current))
        for action in current._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, child in action.choices.items():
                    walk(child, f"{prefix} {name}".strip())

    walk(PARSER, "")
    return found


PARSERS = _parsers()
LEAF_PARSERS = [(name, p) for name, p in PARSERS if p.get_default("handler") is not None]


def test_mutating_and_admin_are_real_leaves() -> None:
    assert MUTATING <= LEAF_SET, sorted(MUTATING - LEAF_SET)
    assert ADMIN_ONLY <= LEAF_SET, sorted(ADMIN_ONLY - LEAF_SET)
    assert ADMIN_ONLY <= MUTATING, sorted(ADMIN_ONLY - MUTATING)


def test_admin_only_is_the_documented_set() -> None:
    """Widening admin-only is a security decision; pin the set."""
    assert {"import", "restore", "user add", "user status"} == ADMIN_ONLY


@pytest.mark.parametrize("verb", MUTATING_VERBS)
def test_mutating_verbs_are_classified_mutating(verb: str) -> None:
    offenders = [
        leaf
        for leaf in LEAVES
        if leaf.split()[-1] == verb and leaf not in MUTATING and leaf not in AMBIGUOUS_READS
    ]
    assert offenders == [], f"{verb} leaves missing from MUTATING: {offenders}"


@pytest.mark.parametrize("verb", READ_VERBS)
def test_read_verbs_are_not_classified_mutating(verb: str) -> None:
    offenders = [
        leaf
        for leaf in LEAVES
        if leaf.split()[-1] == verb and leaf in MUTATING and leaf not in AMBIGUOUS_MUTATING
    ]
    assert offenders == [], f"{verb} leaves wrongly in MUTATING: {offenders}"


def test_ambiguous_leaves_keep_their_hand_classification() -> None:
    for leaf in AMBIGUOUS_MUTATING:
        assert leaf in LEAF_SET, leaf
        assert leaf in MUTATING, leaf
    for leaf in AMBIGUOUS_READS:
        assert leaf in LEAF_SET, leaf
        assert leaf not in MUTATING, leaf


def test_every_mixed_verb_is_named_ambiguous() -> None:
    """A verb used both ways must be decided leaf by leaf, above."""
    by_verb: dict[str, set[bool]] = defaultdict(set)
    for leaf in LEAVES:
        by_verb[leaf.split()[-1]].add(leaf in MUTATING)
    mixed = {verb for verb, kinds in by_verb.items() if kinds == {True, False}}
    named = {leaf.split()[-1] for leaf in AMBIGUOUS_MUTATING | AMBIGUOUS_READS}
    named |= set(MUTATING_VERBS) | set(READ_VERBS)
    assert mixed <= named, f"new mixed verbs need a classification decision: {mixed - named}"


def test_leaf_commands_are_unique_and_sorted() -> None:
    assert sorted(LEAVES) == LEAVES
    assert len(LEAVES) == len(LEAF_SET)


def test_every_leaf_has_exactly_one_handler_parser() -> None:
    assert sorted(name for name, _ in LEAF_PARSERS) == LEAVES
    for name, parser in LEAF_PARSERS:
        assert callable(parser.get_default("handler")), name


def test_no_dead_group_parsers() -> None:
    """Every non-leaf parser must lead somewhere: subcommands or a handler."""
    for name, parser in PARSERS:
        if not name or parser.get_default("handler") is not None:
            continue
        assert any(isinstance(action, argparse._SubParsersAction) for action in parser._actions), (
            f"group {name!r} has neither handler nor subcommands"
        )


def test_registrars_are_unique() -> None:
    assert len(set(REGISTRARS)) == len(REGISTRARS)
    modules = [register.__module__ for register in REGISTRARS]
    assert len(set(modules)) == len(modules)


def test_no_duplicate_option_strings_or_dests() -> None:
    for name, parser in PARSERS:
        options = [opt for action in parser._actions for opt in action.option_strings]
        duplicates = [opt for opt, count in Counter(options).items() if count > 1]
        assert duplicates == [], f"{name or 'solvara'}: duplicate options {duplicates}"
        dests = [action.dest for action in parser._actions if action.dest != "help"]
        dup_dests = [dest for dest, count in Counter(dests).items() if count > 1]
        assert dup_dests == [], f"{name or 'solvara'}: duplicate dests {dup_dests}"


def test_choices_have_no_duplicates() -> None:
    for name, parser in PARSERS:
        for action in parser._actions:
            if action.choices:
                choices = list(action.choices)
                assert len(choices) == len(set(choices)), f"{name} {action.dest}: {choices}"


def test_required_options_have_no_defaults() -> None:
    """A required option with a default would never actually be required."""
    for name, parser in PARSERS:
        for action in parser._actions:
            if getattr(action, "required", False):
                assert action.default in (
                    None,
                    argparse.SUPPRESS,
                ), f"{name} {action.dest} is required but defaults to {action.default!r}"


def test_option_types_are_int_or_text() -> None:
    """Numeric parsing is exact-integer or string; never float money."""
    for name, parser in PARSERS:
        for action in parser._actions:
            if action.type is not None:
                assert action.type is int, f"{name} {action.dest}: type {action.type!r}"


def test_global_options_exist_once() -> None:
    dests = [action.dest for action in PARSER._actions]
    for expected in ("db", "actor", "json", "request_id", "error_report_dir", "version"):
        assert dests.count(expected) == 1, expected


def test_status_leaves_take_a_code_and_a_status() -> None:
    """The lifecycle shape every register status leaf shares."""
    checked = 0
    for name, parser in LEAF_PARSERS:
        if not name.endswith(" status"):
            continue
        positionals = [
            action.dest
            for action in parser._actions
            if not action.option_strings and not isinstance(action, argparse._SubParsersAction)
        ]
        assert positionals[:2] == ["code", "status"], f"{name}: {positionals}"
        checked += 1
    assert checked > 300, checked


def test_add_leaves_take_a_code_first() -> None:
    # Readings and samples are keyed by their parent, not a code.
    parent_keyed = {"reading add": "meter", "sample add": "channel"}
    checked = 0
    for name, parser in LEAF_PARSERS:
        if not name.endswith(" add"):
            continue
        positionals = [
            action.dest
            for action in parser._actions
            if not action.option_strings and not isinstance(action, argparse._SubParsersAction)
        ]
        expected = parent_keyed.get(name, "code")
        assert positionals and positionals[0] == expected, f"{name}: {positionals}"
        checked += 1
    assert checked > 300, checked


def test_mutating_share_is_sane() -> None:
    """Roughly half the surface mutates; a collapse means drift."""
    share = len(MUTATING) / len(LEAVES)
    assert 0.35 < share < 0.65, share
