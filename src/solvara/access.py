"""User accounts and role enforcement.

Before any user exists the tool is in bootstrap mode: mutations need a
named actor (attribution) but no role check. Registering the first user
requires that user to be an admin; from then on every mutation actor
must be an active user, viewers are read-only, and only admins manage
users. This is attribution-grade control over a local file, documented
honestly in SECURITY.md — not authentication.
"""

from __future__ import annotations

from solvara.entity import require_row, require_unique_code
from solvara.entity_lifecycle import transitioned as _transitioned
from solvara.entity_present import Spec, present, present_all
from solvara.errors import ConflictError, PermissionDeniedError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_stamp
from solvara.validate import require_choice, require_code, require_name

ROLES = ("admin", "operator", "viewer")
_SPEC: Spec = (
    "code",
    "name",
    "role",
    "status",
)


def _user_row(store: Store, code: str) -> dict[str, object] | None:
    return store.fetch_one("SELECT * FROM users WHERE code = ?", (code,))


def user_count(store: Store) -> int:
    return store.count_rows("users")


def add_user(store: Store, actor: str, *, code: str, name: str, role: str) -> Payload:
    code = require_code(code)
    name = require_name(name)
    role = require_choice(role, ROLES, "role")
    now = now_stamp()
    with store.transaction():
        if user_count(store) == 0 and role != "admin":
            raise ConflictError(
                "the first registered user must be an admin", code="bootstrap_admin"
            )
        require_unique_code(store, "users", code, "user")
        store.execute(
            "INSERT INTO users(code, name, role, status, created_at, updated_at)"
            " VALUES (?, ?, ?, 'active', ?, ?)",
            (code, name, role, now, now),
        )
        store.audit(actor, "user.add", "user", code, role)
        return present(require_row(_user_row(store, code), "user", code), _SPEC)


def _require_user(store: Store, code: str) -> Row:
    return require_row(_user_row(store, require_code(code)), "user", code)


def set_user_status(store: Store, actor: str, code: str, status: str) -> Payload:
    status = require_choice(status, ("active", "disabled"), "status")

    def guard(row: Row) -> None:
        if status == "disabled" and row["role"] == "admin":
            admins = store.fetch_one(
                "SELECT COUNT(*) AS n FROM users WHERE role = 'admin' AND status = 'active'"
            )
            if admins is not None and int(admins["n"]) <= 1:
                raise ConflictError("cannot disable the last active admin", code="last_admin")

    return _transitioned(
        store,
        actor,
        lookup=_require_user,
        code=code,
        spec=_SPEC,
        table="users",
        label="user",
        allowed_from=("active", "disabled"),
        target=status,
        entity="user",
        audit_action="user.status",
        guard=guard,
        audit_detail=status,
    )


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
