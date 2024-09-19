"""Field validation shared by every domain module."""

from __future__ import annotations

import re
from collections.abc import Callable

from solvara.errors import ValidationError

_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{1,31}$")


def require_code(text: str, field: str = "code") -> str:
    """Entity codes are uppercase, speakable, and stable in exports."""
    code = text.strip()
    if not _CODE_RE.match(code):
        raise ValidationError(
            f"{field} must be 2-32 chars of A-Z, 0-9, '-' or '_', starting "
            f"alphanumeric: {text!r}",
            code="bad_code",
        )
    return code


def require_name(text: str, field: str = "name", *, max_len: int = 160) -> str:
    name = " ".join(text.split())
    if not name:
        raise ValidationError(f"{field} must not be blank", code="blank_value")
    if len(name) > max_len:
        raise ValidationError(f"{field} exceeds {max_len} characters", code="value_too_long")
    return name


def optional_text(text: str | None, field: str, *, max_len: int = 500) -> str:
    if text is None:
        return ""
    cleaned = text.strip()
    if len(cleaned) > max_len:
        raise ValidationError(f"{field} exceeds {max_len} characters", code="value_too_long")
    return cleaned


def require_choice(text: str, choices: tuple[str, ...], field: str) -> str:
    value = text.strip()
    if value not in choices:
        raise ValidationError(
            f"{field} must be one of {', '.join(choices)}: {text!r}", code="bad_choice"
        )
    return value


def require_actor(text: str | None) -> str:
    actor = (text or "").strip()
    if not actor:
        raise ValidationError(
            "an actor is required for every mutation (--actor)", code="actor_required"
        )
    if len(actor) > 80:
        raise ValidationError("actor exceeds 80 characters", code="value_too_long")
    return actor


def escape_like(text: str) -> str:
    """Escape LIKE wildcards so search text is matched literally."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def optional_code(text: str | None, field: str = "code") -> str | None:
    """Validate an optional entity-code filter; None passes through."""
    return require_code(text, field) if text is not None else None


def optional_choice(text: str | None, choices: tuple[str, ...], field: str) -> str | None:
    """Validate an optional choice filter; None passes through."""
    return require_choice(text, choices, field) if text is not None else None


FilterValidator = Callable[[str | None], str | None]


def choice_filter(choices: tuple[str, ...], field: str) -> FilterValidator:
    """Validator for an optional choice filter in a declarative listing."""
    return lambda text: optional_choice(text, choices, field)


def name_filter(field: str, *, max_len: int = 160) -> FilterValidator:
    """Validator for an optional name filter in a declarative listing."""
    return lambda text: require_name(text, field, max_len=max_len) if text is not None else None


def require_actuals(subject: str, actuals: dict[str, int | None]) -> dict[str, int]:
    """Completion actuals, all present or refused whole as one error.

    Returns the same mapping narrowed to ``int`` so callers need no
    assert to satisfy the type checker after the missing check.
    """
    missing = [name for name, value in actuals.items() if value is None]
    if missing:
        raise ValidationError(f"{subject}; missing {', '.join(missing)}", code="actuals_required")
    return {name: value for name, value in actuals.items() if value is not None}
