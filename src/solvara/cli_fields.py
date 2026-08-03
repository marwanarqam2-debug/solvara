"""Field-spec command declarations for the CLI wiring layer.

One declaration per argument drives both the argparse spec and the
domain call, replacing the handler lambda and argument tuple that
previously restated the same fields twice in each cli_* module.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import Any, Protocol

from solvara.cli_common import (
    ArgSpec,
    Columns,
    CommandSpec,
    SubParsers,
    arg,
    command_group,
    entity_handler,
    lines_handler,
    list_handler,
    read_handler,
    report_handler,
    status_change,
)
from solvara.render import Payload
from solvara.units import (
    parse_energy_wh,
    parse_mass_grams,
    parse_milliunits,
    parse_money_cents,
    parse_percent_bp,
    parse_power_w,
    parse_price_cents_per_kwh,
    parse_tenths,
    parse_tonnes_grams,
)

FieldSpec = tuple[str, str | None, Callable[[Any], Any] | None, dict[str, Any]]

# Shared required-flag kwargs, typed for unpacking into field().
REQ: dict[str, Any] = {"required": True}


def field(
    flag: str,
    *,
    kw: str | None = None,
    conv: Callable[[Any], Any] | None = None,
    **kwargs: Any,
) -> FieldSpec:
    return (flag, kw, conv, kwargs)


def _field_values(args: argparse.Namespace, fields: tuple[FieldSpec, ...]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for flag, kw, conv, kwargs in fields:
        dest = str(kwargs.get("dest") or flag.lstrip("-").replace("-", "_"))
        value = getattr(args, dest) if flag else None
        values[kw or dest] = conv(value) if conv is not None else value
    return values


def _field_args(fields: tuple[FieldSpec, ...]) -> tuple[ArgSpec, ...]:
    return tuple(arg(flag, **kwargs) for flag, _kw, _conv, kwargs in fields if flag)


def _spec_command(
    make_handler: Callable[[str, Columns, Callable[..., Any], tuple[FieldSpec, ...]], Any],
) -> Callable[..., CommandSpec]:
    """Build a field-spec command declaration from its handler maker.

    The generated command takes ``(name, help_text, key, columns, fn,
    fields=())``; ``make_handler`` decides how ``fn`` is invoked
    (mutating with actor, listing, or plain read) and presented.
    """

    def command(
        name: str,
        help_text: str,
        key: str,
        keys: Columns,
        fn: Callable[..., Any],
        fields: tuple[FieldSpec, ...] = (),
    ) -> CommandSpec:
        return name, help_text, make_handler(key, keys, fn, fields), _field_args(fields)

    return command


def _field_handler(factory: Callable[..., Any], *, with_actor: bool) -> Callable[..., Any]:
    """Adapt a cli_common handler factory to field-spec declarations.

    Mutating commands call ``fn(store, actor, **fields)``; listing
    and read commands call ``fn(store, **fields)``.
    """

    def make(key: str, keys: Columns, fn: Callable[..., Any], fields: tuple[FieldSpec, ...]) -> Any:
        if with_actor:
            return factory(key, keys, lambda a, s, u: fn(s, u, **_field_values(a, fields)))
        return factory(key, keys, lambda a, s: fn(s, **_field_values(a, fields)))

    return make


# Mutating command: ``fn(store, actor, **fields)`` presented by key.
entity_command = _spec_command(_field_handler(entity_handler, with_actor=True))
# Listing command: ``fn(store, **fields)`` as a table.
list_command = _spec_command(_field_handler(list_handler, with_actor=False))
# Read command: ``fn(store, **fields)`` shown by key.
read_command = _spec_command(_field_handler(read_handler, with_actor=False))


def status_command(
    name: str,
    help_text: str,
    key: str,
    fn: Callable[..., Payload],
    fields: tuple[FieldSpec, ...],
) -> CommandSpec:
    """Lifecycle command keeping the ``code is now status`` text line.

    ``fn(store, actor, code, status, **other fields)``; code and
    status fields declare the argparse side only.
    """
    extra = tuple(f for f in fields if (f[1] or f[0].lstrip("-")) not in ("code", "status"))

    def handler(args: argparse.Namespace, store: Any) -> tuple[Payload, list[str], int]:
        return status_change(
            key,
            str(args.actor),
            lambda actor: fn(
                store,
                actor,
                str(args.code),
                str(args.status),
                **_field_values(args, extra),
            ),
        )

    return name, help_text, handler, _field_args(fields)


def report_command(
    name: str,
    help_text: str,
    key: str,
    fn: Callable[..., Payload],
    fields: tuple[FieldSpec, ...],
    negative: Callable[[Payload], bool] | str | None = None,
) -> CommandSpec:
    """Report command: ``fn(store, **fields)``, exit 1 on bad news."""
    handler = report_handler(key, lambda a, s: fn(s, **_field_values(a, fields)), negative)
    return name, help_text, handler, _field_args(fields)


# Converters for field specs: exact unit parsing under a field label,
# declared once instead of at every handler call site. Each unit
# parser gets the same label-binding factory; only the parser (and,
# for mass/tonnes, the stored-unit note) differs.
def _converter(parse: Callable[[str, str], Any], label: str) -> Callable[[Any], Any]:
    return lambda value: parse(str(value), label)


ConverterFactory = Callable[[str], Callable[[Any], Any]]


def _converter_factory(parse: Callable[[str, str], Any]) -> ConverterFactory:
    return lambda label: _converter(parse, label)


money = _converter_factory(parse_money_cents)


def opt_money(label: str) -> Callable[[Any], Any]:
    from solvara.units import parse_optional_money_cents

    return lambda value: parse_optional_money_cents(value, label)


price = _converter_factory(parse_price_cents_per_kwh)
energy = _converter_factory(parse_energy_wh)
power = _converter_factory(parse_power_w)
percent = _converter_factory(parse_percent_bp)
milli = _converter_factory(parse_milliunits)
# Kilograms on the CLI, integer grams in the domain.
mass = _converter_factory(parse_mass_grams)
# Tonnes on the CLI, integer grams in the domain.
tonnes = _converter_factory(parse_tonnes_grams)
tenths = _converter_factory(parse_tenths)


class ConvertedField(Protocol):
    """A required converted field: flag, keyword, optional label."""

    def __call__(self, flag: str, kw: str, label: str | None = None) -> FieldSpec: ...


def converted_field(converter: ConverterFactory) -> ConvertedField:
    """Required field spec converting through ``converter``.

    Six CLI modules each restated this wrapper per unit
    (``_milli``/``_power``/``_energy``/``_price``/``_temp``/``_kw``:
    flag, keyword, converter under a label, required); they now
    declare ``_milli = _cf.converted_field(_cf.milli)``. The label
    defaults to the keyword; registers whose error label differs
    from the stored column pass it explicitly.
    """

    def make(flag: str, kw: str, label: str | None = None) -> FieldSpec:
        return field(flag, kw=kw, conv=converter(label or kw), required=True)

    return make


def const(kw: str, value: Any) -> FieldSpec:
    """A fixed domain argument with no CLI flag (approve=True and kin)."""
    convert: Callable[[Any], Any] = lambda _ignored: value  # noqa: E731
    return ("", kw, convert, {})


def or_empty(value: Any) -> Any:
    return value or ""


def opt(conv: Callable[[Any], Any], default: Any) -> Callable[[Any], Any]:
    """Apply ``conv`` when a value was supplied, else ``default``."""
    return lambda value: conv(value) if value else default


# Field specs shared by several command groups, declared once.
CODE_FIELD = field("code")
NOTE_FIELD = field("--note", conv=or_empty)
ON_FIELD = field("--on")
CODE_ONLY_FIELDS: tuple[FieldSpec, ...] = (CODE_FIELD,)
CODE_ON_FIELDS: tuple[FieldSpec, ...] = (CODE_FIELD, ON_FIELD)
SITE_FIELD = field("--site", kw="site_code", required=True)
SITE_FILTER_FIELD = field("--site", kw="site_code")
FROM_TO_FIELDS: tuple[FieldSpec, ...] = (
    field("--from", dest="from_on", kw="from_on"),
    field("--to", dest="to_on", kw="to_on"),
)


def ref_fields(name: str) -> tuple[FieldSpec, FieldSpec]:
    """Required + optional reference field pair for one entity code.

    ``ref_fields("charger")`` is ``--charger`` bound to
    ``charger_code``, once required (for add commands) and once
    optional (for list filters): the pair every cli module restated
    as two ``field()`` declarations per referenced entity.
    """
    kw = f"{name.replace('-', '_')}_code"
    return field(f"--{name}", kw=kw, required=True), field(f"--{name}", kw=kw)


def status_leaf(
    name: str,
    help_text: str,
    key: str,
    fn: Callable[..., Payload],
    choices: tuple[str, ...],
    extra: tuple[FieldSpec, ...] = (),
) -> CommandSpec:
    """Lifecycle leaf: code + status choices (+ optional extra fields)."""
    return status_command(
        name, help_text, key, fn, (CODE_FIELD, field("status", choices=choices), *extra)
    )


def lines_report_command(
    name: str,
    help_text: str,
    key: str,
    fn: Callable[..., Payload],
    fields: tuple[FieldSpec, ...],
    render_lines: Callable[[Payload], list[str]],
    negative: Callable[[Payload], bool] | str | None = None,
) -> CommandSpec:
    """Report command with caller-rendered lines (tables of sub-rows)."""
    handler = lines_handler(
        key, lambda a, s: fn(s, **_field_values(a, fields)), render_lines, negative
    )
    return name, help_text, handler, _field_args(fields)


def headline_lines(headline: str, *tables: tuple[list[Payload], Columns]) -> list[str]:
    """One headline line followed by rendered report tables.

    The shape every ``*_lines`` report renderer repeats (carbon
    summary/aging/ledger, soiling loss/economics/stow): declare the
    headline and the (rows, columns) tables instead of restating the
    list-building scaffolding per report.
    """
    from solvara.render import table

    lines = [headline]
    for rows, columns in tables:
        lines += table(rows, columns)
    return lines


def report_lines(
    headline: str,
    *tables: tuple[str, Columns],
    extra: Callable[[Payload], list[str]] | None = None,
) -> Callable[[Payload], list[str]]:
    """Declarative report renderer: headline template plus tables.

    ``headline`` is a ``str.format`` template over the report fields
    (``"{count} charters; settled {settled_cents} cents"``) and each
    table is ``(report key, columns)``; ``extra`` appends conditional
    footnote lines. This replaces the per-report ``_x_lines`` function
    that restated the headline/table/return scaffolding around one
    f-string and one column list in every cli_* module.
    """
    from solvara.render import table

    def render(report: Payload) -> list[str]:
        lines = [headline.format_map(report)]
        for key, columns in tables:
            lines += table(list(report[key]), columns)
        if extra is not None:
            lines += extra(report)
        return lines

    return render


def register_group(
    sub: SubParsers,
    name: str,
    help_text: str,
    key: str,
    columns: Columns,
    *,
    add: tuple[Callable[..., Any], tuple[FieldSpec, ...]],
    list_filters: tuple[FieldSpec, ...],
    get_one: Callable[..., Any],
    list_fn: Callable[..., Any],
    status: tuple[Callable[..., Payload], tuple[str, ...], tuple[FieldSpec, ...]],
    extra: tuple[CommandSpec, ...] = (),
    label: str | None = None,
    list_key: str | None = None,
) -> None:
    """One register group: add/list/show/status (+ extra leaves).

    Every register in the newer domains shares this shape; declaring
    it once here keeps each cli_* module to its fields and columns
    instead of restating the command_group tuple, the ``unit`` pair
    and the four leaf scaffolds per register.
    """
    shown = label or help_text
    add_fn, add_fields = add
    status_fn, choices, status_extra = status
    command_group(
        sub,
        name,
        help_text,
        (
            entity_command("add", f"register a {shown}", key, columns, add_fn, add_fields),
            list_command(
                "list",
                f"list {name} records",
                list_key or f"{key}s",
                columns,
                list_fn,
                list_filters,
            ),
            read_command("show", f"show one {shown}", key, columns, get_one, CODE_ONLY_FIELDS),
            status_leaf("status", "/".join(choices), key, status_fn, choices, status_extra),
            *extra,
        ),
    )
