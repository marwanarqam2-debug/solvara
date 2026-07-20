"""Direct tests for the thin ``access`` module (bootstrap + roles).

The CLI surface exercises user management end to end elsewhere;
these pin the module contract itself: bootstrap mode before any
user exists, the first-user-must-be-admin rule, the authorize
matrix once users exist, and the last-active-admin guard.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import access
from solvara.errors import ConflictError, PermissionDeniedError, ValidationError
from solvara.store import Store


@pytest.fixture()
def store(db_path: Path) -> Store:
    with Store(db_path) as opened:
        opened.migrate()
        yield opened


def _seed_users(store: Store) -> None:
    access.add_user(store, "root", code="ADMIN-01", name="Ada Admin", role="admin")
    access.add_user(store, "ADMIN-01", code="OPS-01", name="Ollie Ops", role="operator")
    access.add_user(store, "ADMIN-01", code="VIEW-01", name="Vera Viewer", role="viewer")


def test_bootstrap_mode_allows_any_named_actor(store: Store) -> None:
    assert access.user_count(store) == 0
    # No users yet: mutations need attribution, not a role.
    access.authorize(store, "anyone", mutating=True)
    access.authorize(store, "anyone", mutating=True, admin_only=True)
    access.authorize(store, "", mutating=False)


def test_first_user_must_be_admin(store: Store) -> None:
    with pytest.raises(ConflictError) as caught:
        access.add_user(store, "root", code="OPS-01", name="Ollie", role="operator")
    assert caught.value.code == "bootstrap_admin"
    assert access.user_count(store) == 0  # refused whole, nothing half-written


def test_add_user_normalises_and_presents(store: Store) -> None:
    created = access.add_user(store, "root", code="ADMIN-01", name="  Ada   Admin  ", role="admin")
    assert created == {
        "code": "ADMIN-01",
        "name": "Ada Admin",
        "role": "admin",
        "status": "active",
    }
    assert access.user_count(store) == 1


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"code": "lower", "name": "Ada", "role": "admin"}, "bad_code"),
        ({"code": "ADMIN-01", "name": "   ", "role": "admin"}, "blank_value"),
        ({"code": "ADMIN-01", "name": "Ada", "role": "superuser"}, "bad_choice"),
        ({"code": "ADMIN-01", "name": "Ada", "role": "Admin"}, "bad_choice"),
    ],
)
def test_add_user_refuses_bad_fields(store: Store, kwargs: dict[str, str], code: str) -> None:
    with pytest.raises(ValidationError) as caught:
        access.add_user(store, "root", **kwargs)  # type: ignore[arg-type]
    assert caught.value.code == code
    assert access.user_count(store) == 0


def test_duplicate_user_code_refused(store: Store) -> None:
    access.add_user(store, "root", code="ADMIN-01", name="Ada", role="admin")
    with pytest.raises(ConflictError) as caught:
        access.add_user(store, "ADMIN-01", code="ADMIN-01", name="Other", role="viewer")
    assert caught.value.code == "duplicate_code"
    assert [user["code"] for user in access.list_users(store)] == ["ADMIN-01"]


def test_list_users_sorted_by_code(store: Store) -> None:
    _seed_users(store)
    assert [user["code"] for user in access.list_users(store)] == [
        "ADMIN-01",
        "OPS-01",
        "VIEW-01",
    ]
    assert [user["role"] for user in access.list_users(store)] == [
        "admin",
        "operator",
        "viewer",
    ]


@pytest.mark.parametrize(
    ("actor", "mutating", "admin_only", "code"),
    [
        ("ADMIN-01", True, True, None),
        ("ADMIN-01", True, False, None),
        ("ADMIN-01", False, False, None),
        ("OPS-01", True, False, None),
        ("OPS-01", False, False, None),
        ("OPS-01", True, True, "admin_required"),
        ("OPS-01", False, True, "admin_required"),
        ("VIEW-01", False, False, None),
        ("VIEW-01", True, False, "viewer_read_only"),
        # Admin check precedes the viewer check: a viewer asking for
        # an admin command hears about the admin requirement first.
        ("VIEW-01", True, True, "admin_required"),
        ("GHOST-01", True, False, "unknown_actor"),
        ("GHOST-01", False, False, "unknown_actor"),
        ("", True, False, "unknown_actor"),
        # Anonymous reads stay open once users exist.
        ("", False, False, None),
    ],
)
def test_authorize_matrix(
    store: Store, actor: str, mutating: bool, admin_only: bool, code: str | None
) -> None:
    _seed_users(store)
    if code is None:
        access.authorize(store, actor, mutating=mutating, admin_only=admin_only)
    else:
        with pytest.raises(PermissionDeniedError) as caught:
            access.authorize(store, actor, mutating=mutating, admin_only=admin_only)
        assert caught.value.code == code
        assert caught.value.exit_status == 1


def test_disabled_user_loses_access_until_reenabled(store: Store) -> None:
    _seed_users(store)
    disabled = access.set_user_status(store, "ADMIN-01", "OPS-01", "disabled")
    assert disabled["status"] == "disabled"
    with pytest.raises(PermissionDeniedError) as caught:
        access.authorize(store, "OPS-01", mutating=False)
    assert caught.value.code == "unknown_actor"
    access.set_user_status(store, "ADMIN-01", "OPS-01", "active")
    access.authorize(store, "OPS-01", mutating=True)


def test_last_active_admin_cannot_be_disabled(store: Store) -> None:
    access.add_user(store, "root", code="ADMIN-01", name="Ada", role="admin")
    with pytest.raises(ConflictError) as caught:
        access.set_user_status(store, "ADMIN-01", "ADMIN-01", "disabled")
    assert caught.value.code == "last_admin"
    # A second active admin lifts the guard...
    access.add_user(store, "ADMIN-01", code="ADMIN-02", name="Ben", role="admin")
    assert access.set_user_status(store, "ADMIN-02", "ADMIN-01", "disabled")["status"] == "disabled"
    # ...and now ADMIN-02 is the last active admin again.
    with pytest.raises(ConflictError) as caught:
        access.set_user_status(store, "ADMIN-02", "ADMIN-02", "disabled")
    assert caught.value.code == "last_admin"


def test_set_user_status_refusals(store: Store) -> None:
    _seed_users(store)
    with pytest.raises(ValidationError) as caught:
        access.set_user_status(store, "ADMIN-01", "OPS-01", "retired")
    assert caught.value.code == "bad_choice"
    with pytest.raises(Exception) as caught:  # NotFoundError, exit 1
        access.set_user_status(store, "ADMIN-01", "NOPE-01", "disabled")
    assert getattr(caught.value, "exit_status", None) == 1
    # Re-disabling is refused as already-in-status, not a no-op.
    access.set_user_status(store, "ADMIN-01", "VIEW-01", "disabled")
    with pytest.raises(ConflictError) as caught:
        access.set_user_status(store, "ADMIN-01", "VIEW-01", "disabled")
    assert caught.value.code == "already_in_status"
