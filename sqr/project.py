"""Find the project linked to the current folder through a `.sqr` file."""

import tomllib
from pathlib import Path

LINK_FILE = ".sqr"


class InvalidLink(Exception):
    """A `.sqr` file exists but is not valid TOML with `project = "<slug>"`."""

    def __init__(self, path: Path, reason: str) -> None:
        super().__init__(f"{path}: {reason}")
        self.path = path
        self.reason = reason


def find_link(start: Path | None = None) -> Path | None:
    here = (start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        candidate = folder / LINK_FILE
        if candidate.is_file():
            return candidate
    return None


def project_root(start: Path | None = None) -> Path | None:
    """The folder that holds the nearest `.sqr`."""
    link = find_link(start)
    return link.parent if link else None


def read_link(link: Path) -> str:
    """The slug in `link`. Raises InvalidLink."""
    try:
        with link.open("rb") as f:
            data = tomllib.load(f)
    except OSError as e:
        raise InvalidLink(link, f"cannot read it ({e.strerror})") from None
    except tomllib.TOMLDecodeError as e:
        raise InvalidLink(link, f"not valid TOML ({e})") from None
    slug = data.get("project")
    if not isinstance(slug, str) or not slug.strip():
        raise InvalidLink(link, 'missing `project = "<slug>"`')
    return slug.strip()


def linked_slug(start: Path | None = None) -> str | None:
    """The linked slug, None if no `.sqr`. Raises InvalidLink for a malformed one."""
    link = find_link(start)
    return read_link(link) if link else None


def safe_linked_slug(start: Path | None = None) -> str | None:
    """Like linked_slug, but never raises (for hooks): malformed counts as unlinked."""
    try:
        return linked_slug(start)
    except Exception:
        return None


def resolve_slug(explicit: str | None = None) -> str:
    """The slug given on the command line, else the one from `.sqr`, else exit with a hint."""
    from sqr.ui import fail

    if explicit:
        return explicit
    try:
        slug = linked_slug()
    except InvalidLink as e:
        fail(
            f"Invalid .sqr at {e.path}: {e.reason}.",
            'It should contain one line: project = "<slug>". Run `sqr init --force` to rewrite it.',
        )
    if slug is None:
        fail("No project linked to this folder.", "Run `sqr init` here, or pass a project slug.")
    return slug
