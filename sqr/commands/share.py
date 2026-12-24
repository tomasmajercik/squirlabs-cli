"""`sqr share | members | leave | invites | team`: working on a project with other people.

Sharing is a human action: these commands always use your user token (like `sqr task verify`),
because the server answers an agent token with 403 "Agents can't change sharing."
"""

from typing import Annotated, Any

import typer
from rich.markup import escape

from sqr import api, sanitize
from sqr.commands import _collab, _fmt
from sqr.commands.overview import relative_time
from sqr.project import resolve_slug
from sqr.ui import console, fail, header, ok

ProjectOpt = Annotated[
    str | None, typer.Option("--project", "-p", help="Project slug (default: from .sqr).")
]
YesOpt = Annotated[bool, typer.Option("--yes", "-y", help="Don't ask for confirmation.")]

APPROVALS = {
    "off": "editors change goals and tasks directly",
    "goals": "editors' goal changes wait for your approval",
    "all": "editors' goal and task changes wait for your approval",
}


def _role(raw: str) -> str:
    role = raw.strip().lower()
    if role not in _collab.ROLES:
        fail(f"'{raw}' is not a role.", "Use editor or viewer.")
    return role


def share(
    email: Annotated[str | None, typer.Argument(help="E-mail of the person to invite.")] = None,
    role: Annotated[str, typer.Option("--role", help="editor (default) or viewer.")] = "editor",
    approval: Annotated[
        str | None,
        typer.Option("--approval", help="What editors may do alone: off, goals or all."),
    ] = None,
    project: ProjectOpt = None,
) -> None:
    """Invite someone to this project, or set how much editors need your approval."""
    if email is None and approval is None:
        fail("Name an e-mail to invite, or pass --approval off|goals|all.")
    role = _role(role)
    if approval is not None and approval not in APPROVALS:
        fail(f"'{approval}' is not a setting.", "Use off, goals or all.")
    slug = resolve_slug(project)
    client = api.client(as_me_override=True)
    if email is not None:
        resp = client.request(
            "POST", f"/projects/{slug}/invites", json={"email": email.strip(), "role": role}
        )
        invite = resp.json()
        verb = "Invited" if resp.status_code == 201 else "Updated the invite for"
        ok(f"{verb} {escape(invite['email'])} as {invite['role']}.")
        if not invite.get("has_account"):
            _collab.note("They have no account yet: the invite waits until they sign up.")
        else:
            _collab.note("They see it in the Console, or with `sqr invites`.")
    if approval is not None:
        client.patch(f"/projects/{slug}/sharing", {"editor_approval": approval})
        ok(f"Approval is {approval}: {APPROVALS[approval]}.")


members_app = typer.Typer(help="Who is in this project.", no_args_is_help=False)


@members_app.callback(invoke_without_command=True)
def members_list(ctx: typer.Context, project: ProjectOpt = None) -> None:
    """List the people in this project (and the pending invites, for the owner)."""
    if ctx.invoked_subcommand is not None:
        return
    slug = resolve_slug(project)
    data = _collab.members(api.client(as_me_override=True), slug)
    header(f"{slug} · members")
    rows = _collab.people(data)
    width = max(len(p["name"]) for p in rows)
    mail = max((len(p.get("email") or "") for p in rows), default=0)
    for p in rows:
        seen = relative_time(p.get("last_active_at")) if p.get("last_active_at") else "—"
        console.print(
            f"  {escape(p['name']):<{width}}  {escape(p.get('email') or ''):<{mail}}  "
            f"{p['role']:<7}  [dim]{seen}[/dim]"
        )
    for inv in data.get("invites") or []:
        console.print(f"  [dim]invited {escape(inv['email'])} as {inv['role']} (pending)[/dim]")
    if data["my_role"] == "owner" and rows[1:]:
        mode = data["editor_approval"]
        console.print(f"\n[dim]Approval: {mode} ({APPROVALS[mode]})[/dim]")


@members_app.command("role")
def members_role(
    who: Annotated[str, typer.Argument(help="E-mail, name or `me`.")],
    role: Annotated[str, typer.Argument(help="editor or viewer.")],
    project: ProjectOpt = None,
) -> None:
    """Change a member's role (owner only)."""
    new = _role(role)
    slug = resolve_slug(project)
    client = api.client(as_me_override=True)
    data = _collab.members(client, slug)
    target = _collab.person(client, slug, who, data=data, pool=data.get("members", []))
    client.patch(f"/projects/{slug}/members/{target['user_id']}", {"role": new})
    ok(f"{escape(target['name'])} is now {new}.")


@members_app.command("remove")
def members_remove(
    who: Annotated[str, typer.Argument(help="E-mail, name or `me`; or a pending invite's e-mail.")],
    yes: YesOpt = False,
    project: ProjectOpt = None,
) -> None:
    """Remove someone from this project (owner only), or revoke a pending invite."""
    slug = resolve_slug(project)
    client = api.client(as_me_override=True)
    data = _collab.members(client, slug)
    key = who.strip().lower()
    invite = next((i for i in data.get("invites") or [] if i["email"].lower() == key), None)
    if invite is not None and not _collab.match_people(
        client, data, who, pool=data.get("members", [])
    ):
        client.delete(f"/invites/{invite['id']}")
        ok(f"Invite for {escape(invite['email'])} withdrawn.")
        return
    target = _collab.person(client, slug, who, data=data, pool=data.get("members", []))
    if not yes and not typer.confirm(f"Remove {target['name']} from {slug}?", default=False):
        console.print("Left as it was.")
        raise typer.Exit(1)
    client.delete(f"/projects/{slug}/members/{target['user_id']}")
    ok(f"{escape(target['name'])} is no longer in {slug}.")


def leave(yes: YesOpt = False, project: ProjectOpt = None) -> None:
    """Leave a project somebody shared with you."""
    slug = resolve_slug(project)
    client = api.client(as_me_override=True)
    data = _collab.members(client, slug)
    if data["my_role"] == "owner":
        fail("You own this project.", "Archive or delete it in the Console instead.")
    me = _collab.me_member(client, data)
    if not yes and not typer.confirm(f"Leave {slug}?", default=False):
        console.print("Left as it was.")
        raise typer.Exit(1)
    client.delete(f"/projects/{slug}/members/{me['user_id']}")
    ok(f"You left {slug}.")


invites_app = typer.Typer(help="Invitations to projects of other people.", no_args_is_help=False)


@invites_app.callback(invoke_without_command=True)
def invites_list(ctx: typer.Context) -> None:
    """List the invitations waiting for you."""
    if ctx.invoked_subcommand is not None:
        return
    invites: list[dict[str, Any]] = api.client(as_me_override=True).get("/invites")
    if not invites:
        console.print("No invitations waiting.")
        return
    for i in invites:
        console.print(
            f"  [cyan]{i['id']:>4}[/cyan]  {escape(i['project_name'])}  "
            f"[dim]from {escape(i['owner_name'])} ({escape(i['owner_email'])}) as {i['role']}[/dim]"
        )
    console.print(
        "\n[dim]Join with `sqr invites accept <id>`, or `sqr invites decline <id>`.[/dim]"
    )


@invites_app.command("accept")
def invites_accept(invite_id: Annotated[int, typer.Argument(metavar="ID")]) -> None:
    """Join the project of an invitation."""
    result = api.client(as_me_override=True).post(f"/invites/{invite_id}/accept")
    slug = result["slug"]
    ok(f"You joined '{escape(slug)}'.")
    console.print(f"In its folder: sqr init --project {slug}", markup=False)


@invites_app.command("decline")
def invites_decline(invite_id: Annotated[int, typer.Argument(metavar="ID")]) -> None:
    """Say no to an invitation."""
    api.client(as_me_override=True).post(f"/invites/{invite_id}/decline")
    ok("Invitation declined.")


def _refs(refs: list[dict[str, Any]]) -> str:
    return ", ".join(f"#{r['number']}" for r in refs)


def team(
    since: Annotated[
        str | None, typer.Option("--since", help="Only what happened since this date, YYYY-MM-DD.")
    ] = None,
    project: ProjectOpt = None,
) -> None:
    """What your colleagues and their agents did, and what to keep your hands off."""
    when = _fmt.parse_date(since) if since is not None else None
    slug = resolve_slug(project)
    out = api.client().get(f"/projects/{slug}/team", since=when)
    header(f"{slug} · team")
    console.print(f"[dim]{escape(sanitize.DATA_MARK)}[/dim]\n")
    people = out.get("people") or []
    unblocked = out.get("unblocked") or []
    dont = out.get("dont_touch") or []
    if out.get("since"):
        console.print(f"[dim]since {_fmt.when(out['since'])}[/dim]\n")
    if not (people or unblocked or dont):
        console.print("Nothing new from your team.")
    for p in people:
        agents = f" ({', '.join(sanitize.name(a) for a in p['agents'])})" if p.get("agents") else ""
        console.print(f"[bold]{escape(sanitize.name(p['name']))}[/bold]{escape(agents)}")
        if p.get("done"):
            titles = "; ".join(
                f"#{t['number']} {sanitize.one_line(t['title'], 80)}" for t in p["done"]
            )
            console.print(f"  done      {escape(titles)}")
        for a in p.get("answers") or []:
            line = escape(sanitize.quoted(a["answer_line"], 120))
            console.print(f"  answered  #{a['task']['number']}: {line}")
        for c in p.get("rule_changes") or []:
            title = escape(sanitize.quoted(c["title"], 60))
            console.print(f"  changed   {sanitize.one_line(c['kind'], 20)} {title}")
        if p.get("for_team"):
            more = (
                f"  [dim]sqr checkin {p['for_team_hash']}[/dim]" if p.get("for_team_hash") else ""
            )
            console.print(f"  for team  {escape(sanitize.quoted(p['for_team']))}{more}")
    if unblocked:
        console.print("\n[bold]Ready now[/bold]")
        for u in unblocked:
            by = f" ({sanitize.name(u['by'])})" if u.get("by") else ""
            console.print(
                f"  #{u['task']['number']} {escape(sanitize.one_line(u['task']['title'], 80))}: "
                f"#{u['waited_on']['number']}{escape(by)} is done"
            )
    if dont:
        console.print("\n[bold]Don't touch[/bold] [dim](colleagues are on it)[/dim]")
        for d in dont:
            names = ", ".join(sanitize.path(f) for f in d["files"]) if d.get("files") else ""
            files = f": {names}" if names else ""
            console.print(
                f"  #{d['task']['number']} {escape(sanitize.one_line(d['task']['title'], 80))} "
                f"({escape(sanitize.name(d['person']))}){escape(files)}"
            )
    if out.get("pending_approval"):
        console.print(f"\n{out['pending_approval']} waiting for the owner's approval.")


def register(app: typer.Typer) -> None:
    app.command("share")(share)
    app.add_typer(members_app, name="members")
    app.command("leave")(leave)
    app.add_typer(invites_app, name="invites")
    app.command("team")(team)
