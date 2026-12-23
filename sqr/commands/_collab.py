"""Helpers for the shared-project commands: people lookup, 202 "sent for approval" answers."""

import re
from typing import Any

from rich.markup import escape

from sqr import api
from sqr.ui import console, fail, ok

ROLES = ("editor", "viewer")


def members(client: api.Api, slug: str) -> dict[str, Any]:
    """`GET /projects/{slug}/members`: {my_role, editor_approval, owner, members, invites}."""
    data: dict[str, Any] = client.get(f"/projects/{slug}/members")
    return data


def people(data: dict[str, Any]) -> list[dict[str, Any]]:
    """The owner first (role `owner`), then the members."""
    owner = {**data["owner"], "role": "owner"}
    return [owner, *data.get("members", [])]


def is_shared(data: dict[str, Any]) -> bool:
    return bool(data.get("members"))


def _local(email: str | None) -> str:
    return (email or "").split("@")[0].lower()


def describe(person: dict[str, Any]) -> str:
    email = person.get("email")
    return f"{person['name']} <{email}>" if email else str(person["name"])


def _me_keys(client: api.Api) -> tuple[str, set[str]]:
    """The caller's e-mail (may be empty) and the names they may be listed under."""
    me = client.get("/auth/me")
    email = str(me.get("email") or "").lower()
    names = {n.lower() for n in (me.get("display_name"), _local(email)) if n}
    return email, names


def me_member(client: api.Api, data: dict[str, Any]) -> dict[str, Any]:
    """The caller in the people list (found by e-mail, else by name)."""
    email, names = _me_keys(client)
    everyone = people(data)
    by_mail = [p for p in everyone if email and (p.get("email") or "").lower() == email]
    found = by_mail or [p for p in everyone if str(p["name"]).lower() in names]
    if len(found) != 1:
        fail("Can't tell which person you are in this project.", "Use the person's e-mail.")
    return found[0]


def match_people(
    client: api.Api, data: dict[str, Any], raw: str, *, pool: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """People matching `raw`: e-mail, name or e-mail local part, or `me` (case-insensitive)."""
    key = raw.strip().lstrip("@").lower()
    everyone = pool if pool is not None else people(data)
    if key == "me":
        mine = me_member(client, data)
        return [p for p in everyone if p["user_id"] == mine["user_id"]]
    return [
        p
        for p in everyone
        if key in {str(p["name"]).lower(), (p.get("email") or "").lower(), _local(p.get("email"))}
        and key
    ]


def person(
    client: api.Api,
    slug: str,
    raw: str,
    *,
    data: dict[str, Any] | None = None,
    pool: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """One person of the project by what people type. Several matches: list them, exit 1."""
    data = data or members(client, slug)
    found = match_people(client, data, raw, pool=pool)
    if len(found) == 1:
        return found[0]
    if not found:
        names = ", ".join(p["name"] for p in (pool if pool is not None else people(data)))
        fail(f"No one matches '{raw}' in {slug}.", f"People here: {names}.")
    listing = "; ".join(describe(p) for p in found)
    fail(f"'{raw}' matches more than one person: {listing}.", "Use the e-mail.")


def pending(result: Any) -> bool:
    """True (after printing a note) when the server answered 202: the change waits for the owner."""
    if not (isinstance(result, dict) and result.get("pending_approval")):
        return False
    m = re.match(r"Sent to (.+?) for approval", str(result.get("detail") or ""))
    owner = m.group(1) if m else "the owner"
    ok(f"Sent to {escape(owner)} for approval (proposal {result.get('proposal_id')}).")
    return True


def note(text: str) -> None:
    console.print(text, markup=False)
