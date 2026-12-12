"""Command line:  dafare  [-f FILE]  [add GROUP TEXT [!] | ls [GROUP] | done KEYWORD]

Without a command the interactive TUI opens.
"""

from __future__ import annotations

import argparse
import re
import sys
from getpass import getpass
from pathlib import Path

from rich.console import Console
from rich.text import Text

from dafare.config import todo_path
from dafare.model import Doc, Group, Task

console = Console(highlight=False)


def styled(task: Task) -> Text:
    """Task text with markers coloured (shared with the TUI)."""
    text = Text(task.text)
    if task.priority == 2:
        text.stylize("bold red")
    elif task.priority == 1:
        text.stylize("bold yellow")
    text.highlight_regex(r"\(!!\)", "bold white on red")
    text.highlight_regex(r"\(!\)", "bold black on yellow")
    text.highlight_regex(r"\(\?\)", "bold magenta")
    text.highlight_regex(r"\bONGOING\b", "bold cyan")
    return text


def print_group(group: Group) -> None:
    title = Text(group.name or "(no group)", style="bold underline")
    if group.priority == 2:
        title.stylize("red")
    elif group.priority == 1:
        title.stylize("yellow")
    console.print(title)
    open_ = group.open_tasks
    for t in open_:
        console.print(Text("  • ") + styled(t))
    if not open_:
        console.print("  –", style="dim")
    done = len(group.tasks) - len(open_)
    if done:
        console.print(f"  ✓ {done} done", style="dim green")


def cmd_ls(doc: Doc, args) -> int:
    if args.group:
        g = doc.find_group(" ".join(args.group))
        if g is None:
            console.print(f"[red]No group matches '{' '.join(args.group)}'.[/]")
            return 1
        print_group(g)
        return 0
    groups = sorted(doc.groups, key=lambda g: -g.priority)
    for i, g in enumerate(groups):
        if i:
            console.print()
        print_group(g)
    return 0


def cmd_add(doc: Doc, args) -> int:
    text = " ".join(args.text).strip()
    priority = 0
    while True:
        if m := re.search(r"\s+(!!?)$", text):
            priority = max(priority, len(m.group(1)))
            text = text[: m.start()].rstrip()
        elif text in ("!", "!!"):
            priority = max(priority, len(text))
            text = ""
        else:
            break
    if not text:
        console.print("[red]Nothing to add.[/]")
        return 1
    existed = doc.find_group(args.group) is not None
    task = doc.add_task(args.group, text, priority)
    doc.save()
    note = "" if existed else "  [yellow](new group)[/]"
    console.print(Text("Added to ", style="green") + Text(task.group.name, style="bold") + Text(": ") + styled(task), end="")
    console.print(note)
    return 0


def find_one(doc: Doc, args) -> Task | None:
    query = " ".join(args.keyword)
    hits = doc.search(query)
    exact = [t for t in hits if t.text.casefold() == query.casefold()]
    if len(exact) == 1:
        hits = exact
    if not hits:
        console.print(f"[red]No open task contains '{query}'.[/]")
        return None
    if len(hits) > 1:
        console.print(f"[yellow]'{query}' matches {len(hits)} tasks – please be more specific:[/]")
        for t in hits:
            console.print(Text(f"  {t.group.name}: ", style="dim") + styled(t))
        return None
    return hits[0]


def cmd_done(doc: Doc, args) -> int:
    if (task := find_one(doc, args)) is None:
        return 1
    task = doc.mark_done(task)
    doc.save()
    console.print(Text("✓ Done: ", style="green") + Text(task.text))
    return 0


def cmd_rm(doc: Doc, args) -> int:
    if (task := find_one(doc, args)) is None:
        return 1
    doc.delete(task)
    doc.save()
    console.print(Text("✗ Deleted: ", style="red") + Text(task.text))
    return 0


def cmd_rmgroup(doc: Doc, args) -> int:
    name = " ".join(args.group)
    group = doc.find_group(name)
    if group is None:
        console.print(f"[red]No group matches '{name}'.[/]")
        return 1
    n = len(group.tasks)
    if n and not args.yes:
        question = f"Delete group [b]{group.name}[/b] with {n} task{'s' if n != 1 else ''}? [y/N] "
        if not sys.stdin.isatty():
            console.print(f"[yellow]Group '{group.name}' has {n} tasks – add -y to really delete it.[/]")
            return 1
        if console.input(question).strip().lower() not in ("y", "yes", "j", "ja"):
            console.print("Cancelled.")
            return 1
    doc.delete_group(group)
    doc.save()
    console.print(Text("✗ Deleted group: ", style="red") + Text(group.name, style="bold"))
    return 0


def cmd_sync(path: Path, args) -> int:
    from dafare import sync
    from dafare.config import config_path, save_setting

    if args.action == "show":
        if not (s := sync.settings()):
            console.print("Sync is not set up.")
            return 1
        print(f"URL:   {s.url}\nToken: {s.token}")
        return 0
    if args.action == "join":
        if not args.url:
            console.print("[red]Usage: dafare sync join URL[/]")
            return 2
        token = getpass("Token (from 'dafare sync show' on the other device): ").strip()
        if not token:
            return 2
        save_setting("sync_url", args.url.rstrip("/"))
        save_setting("sync_token", token)
        config_path().chmod(0o600)
        console.print("Saved. Now run: dafare sync")
        return 0
    if args.action == "init":
        if not args.url:
            console.print("[red]Usage: dafare sync init URL [--server-dir DIR][/]")
            return 2
        token = sync.new_token()
        save_setting("sync_url", args.url.rstrip("/"))
        save_setting("sync_token", token)
        config_path().chmod(0o600)  # contains the token: only you may read it
        cfg = Path(args.server_dir or ".") / "config.php"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(f"<?php\nreturn ['token_hash' => '{sync.token_hash(token)}'];\n", encoding="utf-8")
        cfg.chmod(0o600)
        console.print(f"Token saved in your dafare settings, its hash written to {cfg}.")
        console.print("Upload the server folder (with this config.php), then run: dafare sync")
        return 0
    try:
        what = sync.sync_file(path)
    except sync.SyncError as e:
        console.print(f"[red]Sync failed:[/] {e}")
        return 1
    console.print({"unchanged": "Already in sync.", "pushed": "Uploaded your changes.",
                   "pulled": "Got newer changes from the server.", "merged": "Merged changes from both sides."}[what])
    return 0


def sync_on_exit(path: Path) -> None:
    """Upload what was changed just before quitting."""
    from dafare import sync

    if sync.settings() and path.is_file():
        try:
            sync.sync_file(path)
        except (sync.SyncError, OSError, UnicodeError) as e:
            console.print(f"[yellow]Not synced:[/] {e}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dafare", description="Todo app for a plain-text todo file (~/.dafare). No command opens the TUI.")
    p.add_argument("-f", "--file", help="todo file (default: $DAFARE_FILE, file in ~/.config/dafare/config.toml, ~/.dafare)")
    sub = p.add_subparsers(dest="cmd")
    a = sub.add_parser("add", help="add a task:  add GROUP TEXT... [!|!!]")
    a.add_argument("group")
    a.add_argument("text", nargs="+")
    ls = sub.add_parser("ls", help="list open tasks:  ls [GROUP]")
    ls.add_argument("group", nargs="*")
    d = sub.add_parser("done", help="mark a task done:  done KEYWORD...")
    d.add_argument("keyword", nargs="+")
    r = sub.add_parser("rm", help="delete a task completely:  rm KEYWORD...")
    r.add_argument("keyword", nargs="+")
    rg = sub.add_parser("rmgroup", help="delete a group with all its tasks:  rmgroup GROUP [-y]")
    rg.add_argument("group", nargs="+")
    rg.add_argument("-y", "--yes", action="store_true", help="don't ask")
    sy = sub.add_parser("sync", help="sync this list with your web server:  sync [init URL | join URL | show]")
    sy.add_argument("action", nargs="?", choices=["init", "join", "show"])
    sy.add_argument("url", nargs="?")
    sy.add_argument("--server-dir", help="where init writes the server's config.php (default: current folder)")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    path = todo_path(args.file)
    if args.cmd == "sync" and args.action:
        return cmd_sync(path, args)
    if not path.is_file():
        if args.file is None and args.cmd in (None, "add"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")
        else:
            console.print(
                f"[red]Todo file not found: {path.absolute()}[/]\n"
                "Create ~/.dafare, use --file, set DAFARE_FILE, or put  file = \"/path/to/list\"  "
                "into ~/.config/dafare/config.toml"
            )
            return 2
    if args.cmd is None:
        from dafare.tui import DafareApp

        app = DafareApp(path)
        app.run()
        sync_on_exit(app.path)
        return 0
    if args.cmd == "sync":
        return cmd_sync(path, args)
    doc = Doc.load(path)
    return {"ls": cmd_ls, "add": cmd_add, "done": cmd_done, "rm": cmd_rm, "rmgroup": cmd_rmgroup}[args.cmd](doc, args)


if __name__ == "__main__":
    sys.exit(main())
