"""User accounts and role enforcement.

Before any user exists the tool is in bootstrap mode: mutations need a
named actor (attribution) but no role check. Registering the first user
requires that user to be an admin; from then on every mutation actor
must be an active user, viewers are read-only, and only admins manage
users. This is attribution-grade control over a local file, documented
honestly in SECURITY.md — not authentication.
"""

from __future__ import annotations

from solvara.entity import Spec, present, present_all
from solvara.errors import ConflictError, NotFoundError, PermissionDeniedError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import format_instant, now_utc
from solvara.validate import require_choice, require_code, require_name

ROLES = ("admin", "operator", "viewer")
_SPEC: Spec = (
    ("code", "code"), ("name", "name"), ("role", "role"), ("status", "status"),
)


def _user_row(store: Store, code: str) -> dict[str, object] | None:
    return store.fetch_one("SELECT * FROM users WHERE code = ?", (code,))


def user_count(store: Store) -> int:
    return store.count_rows("users")


def add_user(
    store: Store, actor: str, *, code: str, name: str, role: str
) -> Payload:
    code = require_code(code)
    name = require_name(name)
    role = require_choice(role, ROLES, "role")
    now = format_instant(now_utc())
    with store.transaction():
        if user_count(store) == 0 and role != "admin":
            raise ConflictError(
                "the first registered user must be an admin", code="bootstrap_admin"
            )
        if _user_row(store, code) is not None:
            raise ConflictError(f"user code already exists: {code}", code="duplicate_code")
        store.execute(
            "INSERT INTO users(code, name, role, status, created_at, updated_at)"
            " VALUES (?, ?, ?, 'active', ?, ?)",
            (code, name, role, now, now),
        )
        store.audit(actor, "user.add", "user", code, role)
        row = _user_row(store, code)
        assert row is not None
        return present(row, _SPEC)  # type: ignore[arg-type]


def set_user_status(store: Store, actor: str, code: str, status: str) -> Payload:
    status = require_choice(status, ("active", "disabled"), "status")
    with store.transaction():
        row = _user_row(store, require_code(code))
        if row is None:
            raise NotFoundError(f"user not found: {code}", code="user_not_found")
        if row["status"] == status:
            raise ConflictError(f"user {code} is already {status}", code="already_in_status")
        if status == "disabled" and row["role"] == "admin":
            admins = store.fetch_one(
                "SELECT COUNT(*) AS n FROM users WHERE role = 'admin' AND status = 'active'"
            )
            if admins is not None and int(admins["n"]) <= 1:
                raise ConflictError(
                    "cannot disable the last active admin", code="last_admin"
                )
        store.execute(
            "UPDATE users SET status = ?, updated_at = ? WHERE id = ?",
            (status, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "user.status", "user", code, status)
        updated = _user_row(store, code)
        assert updated is not None
        return present(updated, _SPEC)  # type: ignore[arg-type]


def list_users(store: Store) -> list[Payload]:
    return present_all(store.fetch_all("SELECT * FROM users ORDER BY code"), _SPEC)


def authorize(store: Store, actor: str, *, mutating: bool, admin_only: bool = False) -> None:
    """Enforce roles once users exist; bootstrap mode allows named actors."""
    if user_count(store) == 0:
        return
    if not mutating and not actor:
        return
    row = _user_row(store, actor) if actor else None
    if row is None or row["status"] != "active":
        raise PermissionDeniedError(
            f"actor {actor or '(none)'} is not an active user", code="unknown_actor"
        )
    if admin_only and row["role"] != "admin":
        raise PermissionDeniedError("this command requires an admin", code="admin_required")
    if mutating and row["role"] == "viewer":
        raise PermissionDeniedError("viewers are read-only", code="viewer_read_only")
