"""Find the project linked to the current folder through a `.sqr` file."""

import tomllib
from pathlib import Path

from sqr.ui import fail

LINK_FILE = ".sqr"


def find_link(start: Path | None = None) -> Path | None:
    here = (start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        candidate = folder / LINK_FILE
        if candidate.is_file():
            return candidate
    return None


def linked_slug(start: Path | None = None) -> str | None:
    link = find_link(start)
    if link is None:
        return None
    try:
        with link.open("rb") as f:
            data = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return None
    slug = data.get("project")
    return slug if isinstance(slug, str) and slug else None


def resolve_slug(explicit: str | None = None) -> str:
    """The slug given on the command line, else the one from `.sqr`, else exit with a hint."""
    if explicit:
        return explicit
    slug = linked_slug()
    if slug is None:
        fail("No project linked to this folder.", "Run `sqr init` here, or pass a project slug.")
    return slug
