"""Small helpers shared by the S4 command modules."""

import re
from typing import Any

from sqr import api
from sqr.ui import fail


def plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:63].strip("-")
    return slug


def find_space(client: api.Api, name: str) -> dict[str, Any]:
    """Look a space up by name (case-insensitive) or exit with the known names."""
    spaces: list[dict[str, Any]] = client.get("/spaces")
    for space in spaces:
        if str(space["name"]).lower() == name.lower():
            return space
    known = ", ".join(s["name"] for s in spaces) or "none yet"
    fail(f"No space named '{name}'.", f"Known spaces: {known}. Create one with `sqr space add`.")
