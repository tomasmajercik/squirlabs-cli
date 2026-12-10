"""`sqr login`, `sqr env [use|add]` and `sqr init`."""

import contextlib
import socket
import sys
from pathlib import Path
from typing import Annotated, Any

import httpx
import typer
from rich.markup import escape

from sqr import api, config
from sqr.commands._s4util import slugify
from sqr.project import LINK_FILE
from sqr.state import state
from sqr.ui import console, fail, ok

env_app = typer.Typer(
    help="Environments: named API profiles (local, prod, ...).", invoke_without_command=True
)


def _default_agent_name() -> str:
    name = socket.gethostname()
    return name.removesuffix(".local") or name


def _read_owner_token() -> str:
    """Hidden prompt on a terminal; a plain line from stdin otherwise (no getpass warning)."""
    if sys.stdin.isatty():
        return str(typer.prompt("Owner token", hide_input=True))
    typer.echo("Owner token: ", nl=False)
    line = sys.stdin.readline().strip()
    typer.echo()
    if not line:
        fail("No owner token given.", "Pass --owner-token or set SQR_OWNER_TOKEN.")
    return line


def login(
    agent: Annotated[
        str | None,
        typer.Option("--agent", help="Name for this machine's agent (default: asked for)."),
    ] = None,
    url: Annotated[
        str | None, typer.Option("--url", help="API URL; saved on the active env.")
    ] = None,
    owner_token: Annotated[
        str | None,
        typer.Option(
            "--owner-token",
            envvar="SQR_OWNER_TOKEN",
            help="Owner token (otherwise asked for, hidden).",
        ),
    ] = None,
) -> None:
    """Register this machine as an agent and store its credentials."""
    env = config.active_env_name(state.env)
    if url:
        cfg = config.load_config()
        cfg["profiles"].setdefault(env, {})["api_url"] = url.rstrip("/")
        config.save_config(cfg)
    try:
        profile = config.get_profile(env)
    except KeyError:
        fail(f"No env named '{env}'.", "Create it with `sqr env add <name> <api_url>`.")
    if not agent:
        agent = str(typer.prompt("Agent name", default=_default_agent_name()))
    if not owner_token:
        owner_token = _read_owner_token()
    created = api.Api(profile.api_url, owner_token, owner=True).post("/agents", {"name": agent})
    config.set_profile_credentials(
        env, agent_name=created["name"], agent_token=created["token"], owner_token=owner_token
    )
    ok(f"Logged in as agent '{created['name']}'. Acorns safe.")


@env_app.callback()
def env_show(ctx: typer.Context) -> None:
    """Show the active env."""
    if ctx.invoked_subcommand is not None:
        return
    try:
        profile = config.get_profile(state.env)
    except KeyError as e:
        fail(f"No env named '{e.args[0]}'.", "Create it with `sqr env add <name> <api_url>`.")
    console.print(f"[bold]{escape(profile.name)}[/bold]  {escape(profile.api_url)}")
    console.print(
        f"  agent: {escape(profile.agent_name) if profile.agent_name else 'not logged in'}"
    )
    console.print(f"  agent token: {'stored' if profile.agent_token else 'missing'}")
    console.print(f"  owner token: {'stored' if profile.owner_token else 'missing'}")
    try:
        meta = httpx.get(f"{profile.api_url}/meta", timeout=3.0).json()
        console.print(
            f"  server: {escape(str(meta.get('app_name')))} {escape(str(meta.get('version')))}"
            f" (env {escape(str(meta.get('env')))})"
        )
    except (httpx.HTTPError, ValueError, AttributeError):
        console.print("  server: [dim]not reachable[/dim]")
    others = [n for n in config.load_config()["profiles"] if n != profile.name]
    if others:
        console.print(f"  other envs: {', '.join(others)}")


@env_app.command("use")
def env_use(name: Annotated[str, typer.Argument(help="Env name.")]) -> None:
    """Make an env the active one."""
    cfg = config.load_config()
    if name not in cfg["profiles"]:
        known = ", ".join(cfg["profiles"])
        fail(f"No env named '{name}'.", f"Known envs: {known}. Add one with `sqr env add`.")
    cfg["active_env"] = name
    config.save_config(cfg)
    ok(f"Using env '{name}'.")


@env_app.command("add")
def env_add(
    name: Annotated[str, typer.Argument(help="Env name.")],
    api_url: Annotated[str, typer.Argument(help="API base URL.")],
) -> None:
    """Add (or update) an env profile. Run `sqr --env <name> login` afterwards."""
    cfg = config.load_config()
    cfg["profiles"].setdefault(name, {})["api_url"] = api_url.rstrip("/")
    config.save_config(cfg)
    ok(f"Env '{name}' points at {api_url.rstrip('/')}.")


def init(
    space: Annotated[
        str | None, typer.Option("--space", help="Space name (created if new).")
    ] = None,
    project: Annotated[str | None, typer.Option("--project", help="Project slug.")] = None,
    name: Annotated[
        str | None, typer.Option("--name", help="Project name, used when creating it.")
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="Overwrite an existing .sqr.")] = False,
) -> None:
    """Link this folder to a project (creating the space and project if needed)."""
    link = Path.cwd() / LINK_FILE
    if link.exists() and not force:
        console.print(f"This folder is already linked ({LINK_FILE} exists).")
        if not typer.confirm("Overwrite it?", default=False):
            console.print("Left as it was.")
            return
    client = api.client()
    spaces: list[dict[str, Any]] = client.get("/spaces")

    if space is None:
        if spaces:
            console.print("Spaces: " + ", ".join(escape(s["name"]) for s in spaces))
        space = str(typer.prompt("Space (existing name, or a new one to create)"))
    match = next((s for s in spaces if s["name"].lower() == space.lower()), None)
    if match is None:
        match = client.post("/spaces", {"name": space})
        ok(f"Space '{match['name']}' created.")

    projects: list[dict[str, Any]] = client.get("/projects", space_id=match["id"])
    if project is None:
        known = ", ".join(p["slug"] for p in projects)
        if known:
            console.print(f"Projects in {escape(match['name'])}: {escape(known)}")
        project = str(typer.prompt("Project slug", default=slugify(Path.cwd().name)))
    existing = next((p for p in projects if p["slug"] == project), None)
    if existing is None:
        pname = name or typer.prompt("Project name", default=project.replace("-", " ").title())
        existing = client.post(
            "/projects", {"space_id": match["id"], "slug": project, "name": pname}
        )
        ok(f"Project '{existing['name']}' created.")
    else:
        console.print(f"Project '{escape(existing['slug'])}' already exists; linking to it.")

    link.write_text(f'project = "{existing["slug"]}"\n', encoding="utf-8")
    # Lets the Console tick "Link a folder". Never fail the link over it.
    with contextlib.suppress(Exception):
        client.post(f"/projects/{existing['slug']}/linked")
    ok(f"Linked this folder to '{existing['slug']}'.")
    console.print(
        f"Goals: {config.console_url()}/p/{existing['slug']}/goals", markup=False, soft_wrap=True
    )
    if not (existing.get("top_goal_md") or "").strip():
        console.print("[dim]Set the top goal: sqr --as-me goal --edit[/dim]")


def register(app: typer.Typer) -> None:
    app.command("login")(login)
    app.command("init")(init)
    app.add_typer(env_app, name="env")
