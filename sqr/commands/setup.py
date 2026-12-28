"""`sqr login`, `sqr env [use|add]` and `sqr init`."""

import contextlib
import os
import shutil
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from typing import Annotated, Any

import httpx
import typer
from rich.markup import escape

from sqr import agent_id, api, config
from sqr.commands._s4util import slugify
from sqr.constants import API_LEVEL
from sqr.project import LINK_FILE
from sqr.state import state
from sqr.ui import console, err_console, fail, ok

env_app = typer.Typer(
    help="Environments: named API profiles (local, prod, ...).", invoke_without_command=True
)


def _default_agent_name() -> str:
    name = socket.gethostname()
    return name.removesuffix(".local") or name


def _device_part(name: str) -> str:
    """The device of a stored name: `claude@Rocket` -> `Rocket`, `laptop` -> `laptop`."""
    return name.split("@", 1)[1] if "@" in name else name


def _print_next_steps() -> None:
    console.print(
        "Next: sqr install  (sets up hooks for Claude Code, Codex, ...), "
        "then sqr init in a project.",
        markup=False,
        soft_wrap=True,
    )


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


POLL_DEFAULT_INTERVAL = 3.0
POLL_MAX_SECONDS = 600.0
POLL_NET_RETRIES = 3


def _level() -> dict[str, str]:
    """Headers of the calls made before there is a token. `unknown` (a plain
    terminal) pairs the device only; a real agent running `sqr login`/`sqr init` is named
    (see agent_id.login_kind)."""
    return {"X-Sqr-Api": str(API_LEVEL), "X-Sqr-Agent": agent_id.login_kind()}


# Injectable for tests, so polling never really waits.
sleep = time.sleep
clock = time.monotonic


def _server_auth(base_url: str) -> str:
    """The server's auth mode from /meta: "accounts" or "local" (also for old servers)."""
    try:
        meta = httpx.get(f"{base_url}/meta", headers=_level(), timeout=api.TIMEOUT).json()
    except (httpx.HTTPError, ValueError):
        message, hint = agent_id.unreachable(
            base_url, "Check the URL (`sqr env`) and that the server is running."
        )
        fail(message, hint)
    auth = meta.get("auth") if isinstance(meta, dict) else None
    return "accounts" if auth == "accounts" else "local"


def _open_browser(url: str) -> None:
    if os.environ.get("SQR_NO_BROWSER") == "1":
        return
    with contextlib.suppress(Exception):
        webbrowser.open(url)


def _post_json(url: str, body: dict[str, Any]) -> httpx.Response:
    try:
        return httpx.post(url, json=body, headers=_level(), timeout=api.TIMEOUT)
    except httpx.HTTPError:
        message, hint = agent_id.unreachable(url.rsplit("/device", 1)[0], "")
        fail(message, hint)


def _device_login(env: str, base_url: str, agent: str | None) -> None:
    agent_name = agent or _default_agent_name()
    resp = _post_json(f"{base_url}/device/start", {"agent_name": agent_name})
    if resp.status_code == 429:
        api.fail_rate_limited(resp)
    if resp.status_code != 200:
        fail(f"Could not start the login ({resp.status_code}): {api._detail(resp)}")
    start = resp.json()
    device_code = start["device_code"]
    interval = float(start.get("interval") or POLL_DEFAULT_INTERVAL)
    limit = min(float(start.get("expires_in") or POLL_MAX_SECONDS), POLL_MAX_SECONDS)

    console.print(
        f"Open this page and approve: {start['verification_url']}", markup=False, soft_wrap=True
    )
    console.print(f"Code: {start['user_code']}", markup=False, soft_wrap=True)
    console.file.flush()
    _open_browser(start["verification_url"])

    try:
        paired = _poll_token(base_url, device_code, interval, limit)
    except KeyboardInterrupt:
        err_console.print("Cancelled. Nothing was paired.")
        raise typer.Exit(130) from None
    config.set_profile_credentials(
        env,
        agent_name=paired["agent_name"],
        agent_token=paired["agent_token"],
        user_token=paired["user_token"],
        email=paired["email"],
    )
    data = config.load_credentials()
    data["profiles"][env].pop("owner_token", None)  # stale from local mode
    config.save_credentials(data)
    ok(f"Paired this device ({_device_part(paired['agent_name'])}) with {paired['email']}.")
    _print_next_steps()


def _poll_token(base_url: str, device_code: str, interval: float, limit: float) -> dict[str, Any]:
    started = clock()
    failures = 0
    with contextlib.ExitStack() as stack:
        if console.is_terminal:
            stack.enter_context(console.status("Waiting for approval in the browser..."))
        while True:
            if clock() - started >= limit:
                fail("Timed out waiting for approval.", "Run `sqr login` again.")
            try:
                resp = httpx.post(
                    f"{base_url}/device/token",
                    json={"device_code": device_code},
                    headers=_level(),
                    timeout=api.TIMEOUT,
                )
            except httpx.HTTPError:
                failures += 1
                if failures >= POLL_NET_RETRIES:
                    fail(f"Lost contact with the server at {base_url}.", "Run `sqr login` again.")
                sleep(interval)
                continue
            failures = 0
            if resp.status_code == 200:
                return dict(resp.json())
            if resp.status_code == 428:
                sleep(interval)
                continue
            if resp.status_code == 410:
                try:
                    status = str(resp.json().get("status", "expired"))
                except ValueError:
                    status = "expired"
                what = "was already used" if status == "consumed" else "expired"
                fail(f"This code {what}.", "Run `sqr login` again.")
            if resp.status_code == 404:
                fail("The server doesn't know this code.", "Run `sqr login` again.")
            if resp.status_code == 429:
                api.fail_rate_limited(resp)
            fail(f"Server error {resp.status_code}: {api._detail(resp)}")


def _owner_login(env: str, base_url: str, agent: str | None, owner_token: str | None) -> None:
    if not agent:
        agent = str(typer.prompt("Agent name", default=_default_agent_name()))
    if not owner_token:
        owner_token = _read_owner_token()
    owner_client = api.Api(base_url, owner_token, as_me=True)
    owner_client.agent = agent_id.login_kind()
    created = owner_client.post("/agents", {"name": agent})
    config.set_profile_credentials(
        env, agent_name=created["name"], agent_token=created["token"], owner_token=owner_token
    )
    ok(f"Paired this device ({_device_part(created['name'])}) with this local server.")
    _print_next_steps()


def login(
    agent: Annotated[
        str | None,
        typer.Option(
            "--agent",
            help="Device name for this machine, shown next to the agent kind "
            "(default: the hostname). It is not the coding agent.",
        ),
    ] = None,
    url: Annotated[
        str | None, typer.Option("--url", help="API URL; saved on the active env.")
    ] = None,
    owner_token: Annotated[
        str | None,
        typer.Option(
            "--owner-token",
            envvar="SQR_OWNER_TOKEN",
            help="Local mode only: the owner token (otherwise asked for, hidden).",
        ),
    ] = None,
    device: Annotated[
        bool, typer.Option("--device", help="Pair through the browser even on a local server.")
    ] = False,
) -> None:
    """Pair this machine with your account (browser), or with a local server (owner token)."""
    env = config.active_env_name(state.env)
    if url:
        fresh = not config.config_path().exists()
        cfg = config.load_config()
        cfg["profiles"].setdefault(env, {})["api_url"] = url.rstrip("/")
        if fresh:
            # Writing the first config.toml must not switch the active env (prod -> local).
            cfg["active_env"] = env
        config.save_config(cfg)
    try:
        profile = config.get_profile(env)
    except KeyError:
        fail(f"No env named '{env}'.", "Create it with `sqr env add <name> <api_url>`.")
    auth = _server_auth(profile.api_url)
    if auth == "accounts" and owner_token:
        fail(
            "Owner tokens only work against a local server.",
            "This server uses accounts: run `sqr login` (without --owner-token).",
        )
    if auth == "accounts" or device:
        _device_login(env, profile.api_url, agent)
    else:
        _owner_login(env, profile.api_url, agent, owner_token)


def logout() -> None:
    """Forget this env's stored credentials (local only; the server is not contacted)."""
    env = config.active_env_name(state.env)
    data = config.load_credentials()
    entry = data.get("profiles", {}).get(env)
    if not entry:
        console.print(f"Nothing to remove: env '{env}' has no stored credentials.", markup=False)
        return
    del data["profiles"][env]
    config.save_credentials(data)
    who = (
        f" removed agent '{entry['agent_name']}' credentials."
        if entry.get("agent_name")
        else (" removed stored credentials.")
    )
    ok(f"Logged out of env '{escape(env)}':{escape(who)}")


def _show_identity(profile: config.Profile, *, reachable: bool) -> None:
    """The signed-in user: from the server when possible, else the stored email."""
    note = ""
    email: str | None = None
    token = profile.me_token or profile.agent_token
    if reachable and token:
        with contextlib.suppress(httpx.HTTPError, ValueError, AttributeError):
            resp = httpx.get(
                f"{profile.api_url}/auth/me",
                headers={**_level(), "Authorization": f"Bearer {token}"},
                timeout=3.0,
            )
            if resp.status_code == 200:
                email = str(resp.json().get("email"))
                if not profile.me_token:
                    note = " (agent only; run `sqr login` for --as-me)"
    if email is None:
        email = profile.email
        if email:
            note = " (stored)"
    if email:
        console.print(f"  user: {escape(email)}{escape(note)}")
    elif profile.user_token:
        console.print("  user: signed in")
    else:
        console.print("  user: [dim]not signed in[/dim]")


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
    meta: dict[str, Any] = {}
    try:
        got = httpx.get(f"{profile.api_url}/meta", headers=_level(), timeout=3.0).json()
        meta = got if isinstance(got, dict) else {}
    except (httpx.HTTPError, ValueError):
        pass
    if meta:
        console.print(f"  auth: {escape(str(meta.get('auth') or 'local'))}")
        console.print(
            f"  server: {escape(str(meta.get('app_name')))} {escape(str(meta.get('version')))}"
            f" (env {escape(str(meta.get('env')))})"
        )
    else:
        console.print("  server: [dim]not reachable[/dim]")
    local = meta.get("auth", "local") != "accounts"
    if local or profile.owner_token:
        console.print(f"  owner token: {'stored' if profile.owner_token else 'missing'}")
    _show_identity(profile, reachable=bool(meta))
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


def _stdin_is_tty() -> bool:
    """True when a person can answer prompts (kept separate so tests can patch it)."""
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def _linked_project_is_gone(link: Path) -> bool:
    """True only when the server clearly answers 404 for the linked project. Never raises."""
    try:
        from sqr.project import read_link

        slug = read_link(link)
        prof = config.get_profile(state.env)
        if not prof.agent_token:
            return False
        resp = httpx.get(
            f"{prof.api_url}/projects/{slug}",
            headers={"Authorization": f"Bearer {prof.agent_token}", **_level()},
            timeout=api.TIMEOUT,
        )
        return resp.status_code == 404 and "No project" in resp.text
    except Exception:
        return False


def _maybe_agents_md(root: Path, flag: bool | None, interactive: bool) -> None:
    """The AGENTS.md block: asked when a person answers, yes otherwise unless a flag says no."""
    from sqr.agents import projectmd

    want = flag
    if want is None:
        want = (
            typer.confirm(
                "Add sqr instructions to AGENTS.md (read by Codex, Gemini CLI and Copilot CLI)?",
                default=True,
            )
            if interactive
            else True
        )
    if not want:
        return
    try:
        if projectmd.add(root):
            ok(f"sqr instructions added to {projectmd.FILE_NAME}.")
    except Exception:  # noqa: BLE001 - linking worked; the block is a bonus
        console.print(f"[yellow]![/yellow] Could not write {projectmd.FILE_NAME}.")


def _shared_projects(client: api.Api) -> list[dict[str, Any]]:
    """Projects other people shared with the caller (none on a server without sharing)."""
    found: list[dict[str, Any]] = client.get("/projects")
    return [p for p in found if p.get("my_role") in ("editor", "viewer")]


def _shared_label(p: dict[str, Any]) -> str:
    return f"{p['slug']} (shared by {p.get('owner_name') or '?'}, {p['my_role']})"


def init(
    space: Annotated[
        str | None, typer.Option("--space", help="Space name (created if new).")
    ] = None,
    project: Annotated[
        str | None, typer.Option("--project", help="Project slug (default: the folder name).")
    ] = None,
    name: Annotated[
        str | None,
        typer.Option(
            "--name", help="Project name, used when creating it (default: from the slug)."
        ),
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="Overwrite an existing .sqr.")] = False,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Never prompt; use defaults for what is missing."),
    ] = False,
    agents_md: Annotated[
        bool | None,
        typer.Option(
            "--agents-md/--no-agents-md",
            help="Add the sqr block to AGENTS.md (read by Codex, Gemini CLI and Copilot CLI). "
            "Default: ask, or yes with -y.",
        ),
    ] = None,
) -> None:
    """Link this folder to a project (creating the space and project if needed).

    With a terminal, missing values are asked for.
    Without one (when an agent runs it) or with --yes, nothing is asked:
    a missing space is taken when you have exactly one,
    a missing slug is the folder name, a missing name comes from the slug.
    One command: sqr init --space S --project slug --name "Name" -y
    """
    interactive = _stdin_is_tty() and not yes
    link = Path.cwd() / LINK_FILE
    if link.exists() and not force and _linked_project_is_gone(link):
        console.print("The project this folder was linked to no longer exists; linking again.")
        force = True
    if link.exists() and not force:
        console.print(f"This folder is already linked ({LINK_FILE} exists).")
        if not interactive:
            console.print("Left as it was. To overwrite it, run: sqr init --force")
            return
        if not typer.confirm("Overwrite it?", default=False):
            console.print("Left as it was.")
            return
    client = api.client()
    if project is not None and space is None:
        # A shared project lives in no space of the caller: link it without asking for one.
        hit = next((p for p in _shared_projects(client) if p["slug"] == project), None)
        if hit is not None:
            console.print(f"Project '{escape(project)}' is shared with you; linking to it.")
            _write_link(client, link, hit, agents_md, interactive)
            return
    if interactive and space is None and project is None:
        # One picker: own and shared projects together; a space is asked only for a new project.
        everyone: list[dict[str, Any]] = client.get("/projects")
        mine = [p for p in everyone if p.get("my_role") not in ("editor", "viewer")]
        theirs = [p for p in everyone if p.get("my_role") in ("editor", "viewer")]
        if mine:
            console.print("Projects: " + escape(", ".join(p["slug"] for p in mine)))
        if theirs:
            console.print("Shared with you: " + escape(", ".join(_shared_label(p) for p in theirs)))
        project = str(
            typer.prompt(
                "Project slug (existing, or a new one to create)",
                default=slugify(Path.cwd().name),
            )
        )
        picked = next((p for p in [*mine, *theirs] if p["slug"] == project), None)
        if picked is not None:
            if picked in theirs:
                console.print(f"Project '{escape(project)}' is shared with you; linking to it.")
            else:
                console.print(f"Project '{escape(project)}' already exists; linking to it.")
            _write_link(client, link, picked, agents_md, interactive)
            return
    spaces: list[dict[str, Any]] = client.get("/spaces")

    if space is None:
        if interactive:
            if spaces:
                console.print("Spaces: " + ", ".join(escape(s["name"]) for s in spaces))
            space = str(typer.prompt("Space (existing name, or a new one to create)"))
        elif len(spaces) == 1:
            space = str(spaces[0]["name"])
            console.print(f"Space: {escape(space)} (your only space)")
        else:
            listed = ", ".join(escape(s["name"]) for s in spaces) or "none yet"
            fail(
                "Can't pick a space without asking.",
                f"Spaces: {listed}. Run: sqr init --space <name> -y (a new name creates it).",
            )
    match = next((s for s in spaces if s["name"].lower() == space.lower()), None)
    if match is None:
        match = client.post("/spaces", {"name": space})
        ok(f"Space '{match['name']}' created.")

    projects: list[dict[str, Any]] = client.get("/projects", space_id=match["id"])
    shared = _shared_projects(client) if interactive else []
    if project is None:
        default_slug = slugify(Path.cwd().name)
        if interactive:
            known = ", ".join(p["slug"] for p in projects)
            if known:
                console.print(f"Projects in {escape(match['name'])}: {escape(known)}")
            if shared:
                listed = ", ".join(_shared_label(p) for p in shared)
                console.print(f"Shared with you: {escape(listed)}")
            project = str(typer.prompt("Project slug", default=default_slug))
        else:
            project = default_slug
            console.print(
                f"Project slug: {escape(project)} (default from the folder name; use --project)"
            )
    existing = next((p for p in projects if p["slug"] == project), None)
    is_shared = False
    if existing is None:
        shared = shared or _shared_projects(client)
        existing = next((p for p in shared if p["slug"] == project), None)
        if existing is not None:
            is_shared = True
            console.print(f"Project '{escape(project)}' is shared with you; linking to it.")
    if existing is None:
        default_name = project.replace("-", " ").title()
        if name:
            pname = name
        elif interactive:
            pname = typer.prompt("Project name", default=default_name)
        else:
            pname = default_name
            console.print(
                f"Project name: {escape(pname)} (default from the folder name; "
                "change it in the Console or with --name)"
            )
        existing = client.post(
            "/projects", {"space_id": match["id"], "slug": project, "name": pname}
        )
        ok(f"Project '{existing['name']}' created.")
    elif not is_shared:
        console.print(f"Project '{escape(existing['slug'])}' already exists; linking to it.")
    _write_link(client, link, existing, agents_md, interactive)


def _write_link(
    client: api.Api,
    link: Path,
    existing: dict[str, Any],
    agents_md: bool | None,
    interactive: bool,
) -> None:
    """Write `.sqr` for `existing` and print where to go next."""
    link.write_text(f'project = "{existing["slug"]}"\n', encoding="utf-8")
    # Lets the Console tick "Link a folder". Never fail the link over it.
    with contextlib.suppress(Exception):
        client.post(f"/projects/{existing['slug']}/linked")
    ok(f"Linked this folder to '{existing['slug']}'.")
    _maybe_agents_md(link.parent, agents_md, interactive)
    console.print(
        f"Goals: {config.console_url()}/p/{existing['slug']}/goals", markup=False, soft_wrap=True
    )
    if not (existing.get("top_goal_md") or "").strip():
        console.print("[dim]Set the top goal: sqr --as-me goal --edit[/dim]")


INSTALL_HINT_UNIX = "curl -fsSL https://squirlabs.com/install.sh | sh"
INSTALL_HINT_WINDOWS = (
    'powershell -ExecutionPolicy ByPass -c "irm https://squirlabs.com/install.ps1 | iex"'
)
INSTALL_HINT = INSTALL_HINT_WINDOWS if sys.platform == "win32" else INSTALL_HINT_UNIX
# No git needed: GitHub serves any branch, tag or commit as a zip (same source as the installers).
INSTALL_SOURCE_URL = "https://github.com/tomasmajercik/squirlabs-cli/archive/{ref}.zip"


def _install_source() -> str:
    """SQR_INSTALL_SOURCE, else the zip of SQR_REF (default main)."""
    return os.environ.get("SQR_INSTALL_SOURCE") or INSTALL_SOURCE_URL.format(
        ref=os.environ.get("SQR_REF") or "main"
    )


def _installed_with_uv() -> bool:
    """True when `uv tool list` lists sqr (uv on PATH)."""
    uv = shutil.which("uv")
    if not uv:
        return False
    try:
        out = subprocess.run([uv, "tool", "list"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return False
    if out.returncode != 0:
        return False
    return any(line.split(" ")[0] == "sqr" for line in out.stdout.splitlines())


def _refresh() -> None:
    """Refresh hooks and slash commands with the (new) sqr binary; this process has old code."""
    sqr_bin = shutil.which("sqr")
    cmd = [sqr_bin] if sqr_bin else [sys.executable, "-m", "sqr"]
    subprocess.run([*cmd, "install", "--refresh"])
    try:  # the new binary reports the version it now is
        out = subprocess.run([*cmd, "--version"], capture_output=True, text=True, timeout=10)
        if out.returncode == 0 and out.stdout.strip():
            console.print(f"Now on: {out.stdout.strip()}", markup=False)
    except (OSError, subprocess.SubprocessError, AttributeError):
        pass


def _editable_source() -> str | None:
    """The folder sqr runs from when it is an editable install (`uv tool install -e ./cli`)."""
    try:
        import json
        from importlib.metadata import distribution

        raw = distribution("sqr").read_text("direct_url.json")
        data = json.loads(raw) if raw else {}
        if isinstance(data, dict) and (data.get("dir_info") or {}).get("editable"):
            return str(data.get("url") or "").removeprefix("file://") or "?"
    except Exception:  # noqa: BLE001
        return None
    return None


def update() -> None:
    """Upgrade sqr to the latest version (uv tool installs only)."""
    editable = _editable_source()
    if editable is not None:
        console.print(
            f"sqr runs from your own folder ({editable}), an editable install. "
            "Update that folder (git pull) instead; sqr update changes nothing.",
            markup=False,
            soft_wrap=True,
        )
        raise typer.Exit(0)
    if not _installed_with_uv():
        hint = INSTALL_HINT_WINDOWS if sys.platform == "win32" else INSTALL_HINT_UNIX
        console.print(
            f"sqr wasn't installed with uv. Update with: {hint}",
            markup=False,
            soft_wrap=True,
        )
        _refresh()
        raise typer.Exit(1)
    uv = shutil.which("uv") or "uv"
    code = subprocess.run(
        [
            uv,
            "tool",
            "install",
            "--force",
            "--reinstall",
            "--refresh",
            "--python",
            "3.12",
            _install_source(),
        ]
    ).returncode
    if code == 0:
        _refresh()
    elif sys.platform == "win32":  # a running sqr.exe can't be replaced
        console.print(
            f"Upgrade failed. Close sqr and run: {INSTALL_HINT_WINDOWS}",
            markup=False,
            soft_wrap=True,
        )
    raise typer.Exit(code)


def register(app: typer.Typer) -> None:
    app.command("login")(login)
    app.command("logout")(logout)
    app.command("init")(init)
    app.command("update")(update)
    app.add_typer(env_app, name="env")
