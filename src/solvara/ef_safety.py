"""Plant safety cases: process safety, loading, storage, transport.

A safety case ties one plant to one hazard scope with its issue
and expiry dates. It registers draft, is approved second-person
into active, and may be suspended, expire or be withdrawn; an
active case past its expiry date is presented expired-by-date so
reporting never relies on someone remembering to move it.
Shipment loading is gated on an active, unexpired case for the
plant — product does not leave a plant whose safety case has
lapsed.
"""

from __future__ import annotations

from solvara import ef_plants, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day, today_iso

SAFETY_KINDS = (
    "process_safety",
    "marine_loading",
    "storage",
    "transport",
    "environmental",
)
SAFETY_STATUSES = ("draft", "active", "suspended", "expired", "withdrawn")
SAFETY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "withdrawn"),
    "active": ("suspended", "expired", "withdrawn"),
    "suspended": ("active", "expired", "withdrawn"),
    "expired": ("withdrawn",),
    "withdrawn": (),
}

_SAFETY_SELECT = (
    "SELECT ef_safety_cases.*, ef_plants.code AS plant_code,"
    " ef_plants.product AS product FROM ef_safety_cases"
    " JOIN ef_plants ON ef_plants.id = ef_safety_cases.plant_id"
)
_SAFETY_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    "product",
    "title",
    "kind",
    "issued_on",
    "expires_on",
    "status",
    "approved_by",
    "approved_on",
    "created_by",
    *entity.SPEC_TAIL,
)
safety_row = entity.row_lookup(_SAFETY_SELECT, "ef_safety_cases", "safety case")


def present_safety(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SAFETY_SPEC)
    today = today_iso()
    presented["expired_by_date"] = bool(
        row["status"] == "active" and str(row["expires_on"]) < today
    )
    presented["days_to_expiry"] = (
        parse_day(str(row["expires_on"]), "expires_on") - parse_day(today, "today")
    ).days
    return presented


get_safety = entity.derived_presenter(safety_row, present_safety)
list_safety = entity.presenting_lister(
    "list_safety",
    _SAFETY_SELECT,
    _SAFETY_SPEC,
    "ef_safety_cases.expires_on, ef_safety_cases.code",
    (
        ("plant_code", "ef_plants.code", validate.optional_code),
        ("kind", "ef_safety_cases.kind", validate.choice_filter(SAFETY_KINDS, "kind")),
        (
            "status",
            "ef_safety_cases.status",
            validate.choice_filter(SAFETY_STATUSES, "status"),
        ),
    ),
    get_safety,
)


def add_safety(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    title: str,
    kind: str,
    issued_on: str,
    expires_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    title = validate.require_name(title, "title")
    kind = validate.require_choice(kind, SAFETY_KINDS, "kind")
    issued = parse_day(issued_on, "issued_on")
    expires = parse_day(expires_on, "expires_on")
    if expires <= issued:
        raise errors.ValidationError(
            f"expires_on {expires} must follow issued_on {issued}",
            code="safety_expiry_not_after_issue",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = ef_plants.plant_row(store, plant_code)
        if plant["status"] == "retired":
            raise errors.ConflictError(
                f"e-fuel plant {plant_code} is retired", code="plant_retired"
            )
        live = store.fetch_one(
            "SELECT code FROM ef_safety_cases WHERE plant_id = ?"
            " AND kind = ? AND status IN ('draft','active','suspended')"
            " ORDER BY code LIMIT 1",
            (plant["id"], kind),
        )
        if live is not None:
            raise errors.ConflictError(
                f"plant {plant_code} already has live {kind}" f" safety case {live['code']}",
                code="safety_case_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="ef_safety_cases",
            label="safety case",
            values={
                "code": code,
                "plant_id": plant["id"],
                "title": title,
                "kind": kind,
                "issued_on": issued.isoformat(),
                "expires_on": expires.isoformat(),
                "status": "draft",
                "approved_by": None,
                "approved_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="efsafety.add",
            entity="ef_safety_case",
            detail=f"{kind} safety case {title} for {plant_code}",
            present_row=lambda s, c: get_safety(s, c),
        )


def set_safety_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> active (second person) / suspended / expired / withdrawn."""
    target = validate.require_choice(status, SAFETY_STATUSES, "status")
    day = day_or_today(on)
    with store.transaction():
        row = safety_row(store, code)
        entity.check_transition("safety case", code, str(row["status"]), target, SAFETY_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "active" and row["status"] == "draft":
            entity.second_person(
                row, "created_by", actor, "safety case", code, "recorded", "approve it"
            )
            if day < str(row["issued_on"]):
                raise errors.ValidationError(
                    f"approved_on {day} precedes issued_on {row['issued_on']}",
                    code="approved_before_issued",
                )
            if day > str(row["expires_on"]):
                raise errors.ConflictError(
                    f"safety case {code} expired on {row['expires_on']}",
                    code="safety_case_expired",
                )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "expired" and day <= str(row["expires_on"]):
            raise errors.ConflictError(
                f"safety case {code} does not expire until {row['expires_on']}",
                code="safety_case_not_expired",
            )
        entity.apply_status_change(
            store,
            actor,
            table="ef_safety_cases",
            label="safety case",
            row=row,
            target=target,
            transitions=SAFETY_TRANSITIONS,
            audit_action="efsafety.status",
            entity="ef_safety_case",
            extra=extra,
        )
        return get_safety(store, code)


def active_safety_case(store: Store, plant_id: int, on: str) -> Row | None:
    """An active, unexpired safety case for the plant, if any."""
    return store.fetch_one(
        "SELECT * FROM ef_safety_cases WHERE plant_id = ?"
        " AND status = 'active' AND issued_on <= ? AND expires_on >= ?"
        " ORDER BY expires_on, code LIMIT 1",
        (plant_id, on, on),
    )
