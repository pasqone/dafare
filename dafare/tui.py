"""Interactive board: one tile per group, arrow keys move a cursor over tasks."""

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from rich.style import Style
from rich.table import Table
from rich.text import Text
from textual.app import App, ComposeResult, SystemCommand
from textual.command import DiscoveryHit, Hit, Hits, Provider
from textual.binding import Binding
from textual.containers import Horizontal, ScrollableContainer, Vertical
from textual.screen import ModalScreen
from textual.theme import Theme
from textual.color import Color
from textual.widgets import Input, Label, OptionList, Static

from dafare.cli import styled
from dafare import sync
from dafare.config import DEFAULT_FILE as MAIN_LIST
from dafare.config import config_path, list_files, load_config, new_list_path, save_setting, set_default_file
from dafare.model import Doc, Group, Task

def usable_themes(app: App) -> list[str]:
    """All themes except the ansi-* ones: they only use the terminal's default colours,
    so dafare's own card colours and shades turn grey there."""
    return sorted(name for name in app.available_themes if not name.startswith("ansi"))


def pictures_dir() -> Path:
    try:
        out = subprocess.run(["xdg-user-dir", "PICTURES"], capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return Path(out.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    return Path.home() / "Pictures"


def unique(path: Path) -> Path:
    """path, or path-2, path-3 … if it already exists."""
    n = 2
    candidate = path
    while candidate.exists():
        candidate = path.with_name(f"{path.stem}-{n}{path.suffix}")
        n += 1
    return candidate


def svg_to_png(svg: str, out: Path) -> Path | None:
    """Convert with ImageMagick; None if it is not installed or fails."""
    magick = shutil.which("magick") or shutil.which("convert")
    if not magick:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "screen.svg"
        src.write_text(svg, encoding="utf-8")
        try:
            result = subprocess.run([magick, str(src), str(out)], capture_output=True, timeout=120)
        except (OSError, subprocess.SubprocessError):
            return None
    return out if result.returncode == 0 and out.exists() else None


def copy_text(text: str) -> bool:
    """Put text on the desktop clipboard (Wayland or X11). False if no tool is there."""
    for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, input=text.encode(), stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=5, check=True)
                return True
            except (OSError, subprocess.SubprocessError):
                continue
    return False


# card colours, one after another (important cards are told apart by their bold frame)
CARD_COLORS = ["#5c9ded", "#e5c07b", "#b48ead", "#4fc1c9", "#e06c75", "#8fbf5a", "#9a86fd", "#d08ac0", "#45b39d", "#7aa6c2"]

# key bar: two rows, three aligned columns: tasks/groups │ view   ...   app (right-aligned)
# each key has a long and a short label; short ones are used when the window is narrow
KEYS = [
    (
        [("n", "new", "new"), ("e", "edit", "edit"), ("space", "done", "done"), ("!", "prio", "prio"),
         ("u", "undo", "undo")],
        [("/", "search", "search")],
        [("k", "keys", "keys"), ("^p", "menu", "menu")],
    ),
    (
        [("N", "new group", "group"), ("E", "edit group", "rename"), ("D", "delete group", "del group"),
         ("d", "delete", "del")],
        [("h", "hide done", "hide")],
        [("q", "quit", "quit")],
    ),
]


# amber phosphor on black, the same look as the Omarchy theme of the same name
THEME_1BIT = Theme(
    name="1bit_of_p45q",
    primary="#ffb000",
    secondary="#e0a020",
    accent="#ffd27a",
    success="#9db040",
    warning="#ff8c00",
    error="#e0502a",
    foreground="#e0a020",
    background="#000000",
    surface="#0d0a00",
    panel="#1a1200",
    dark=True,
)


# logo: "df" as a 1-bit bitmap in braille (11×3 cells = 22×12 dots); the colours come from the theme
LOGO_GREEN, LOGO_BLUE = "#4ade80", "#60a5fa"  # fallbacks if a theme defines no colours
LOGO = [
    "⠀⠀⠀⠀⢸⣿⠀⣾⡟⠛⠛",
    "⣠⡶⠶⠶⢾⣿⠶⣿⡷⠶⠶",
    "⠻⣧⣤⣤⣼⠿⠀⣿⡇⠀⠀",
]


LOGO_FADE = (0.0, 0.3, 0.6)  # per line: how far the colour is blended towards the background


def logo_lines(theme) -> list[Text]:
    """The logo as three lines of text. Left to right the colour runs from the theme's success
    colour (d) to its primary colour (f); top to bottom it gets darker."""
    from textual.color import Color

    bg = Color.parse(theme.background or "#1e1e1e")
    left = Color.parse(theme.success or LOGO_GREEN)
    right = Color.parse(theme.primary or LOGO_BLUE)
    lines = []
    for cells, fade in zip(LOGO, LOGO_FADE):
        line = Text()
        for i, cell in enumerate(cells):
            color = left.blend(right, i / (len(cells) - 1)).blend(bg, fade)
            line.append(cell, style=color.hex)
        lines.append(line)
    return lines


BAR_COLOR, BAR_EMPTY, IMPORTANT_RED = "#8b80f9", "#5c6370", "#f87171"
BAR_SLOTS = 8


class Banner(Static):
    """Logo, name, version, file, progress and today's date at the top."""

    def on_mount(self) -> None:
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.refresh_info())
        self.set_interval(60, self.refresh_info)  # the date changes at midnight
        self.refresh_info()

    def refresh_info(self) -> None:
        app = self.app
        try:
            from importlib.metadata import version

            ver = version("dafare")
        except Exception:
            ver = ""
        path = short_path(app.path)
        tasks = app.doc.tasks
        done = sum(t.done for t in tasks)
        open_ = len(tasks) - done
        important = sum(1 for t in tasks if not t.done and t.priority)
        percent = round(100 * done / len(tasks)) if tasks else 0
        filled = round(BAR_SLOTS * done / len(tasks)) if tasks else 0
        ok = app.current_theme.success or LOGO_GREEN

        logo = logo_lines(app.current_theme)
        info = [
            Text.assemble(("dafare", "bold"), (f" v{ver}" if ver else "", "dim"), (f" · {path}", "dim")),
            Text.assemble(
                (str(open_), f"bold {ok}"), " open  ",
                ("▰" * filled, BAR_COLOR), ("▱" * (BAR_SLOTS - filled), BAR_EMPTY),
                f"  {done} done", (f" · {percent}%", "dim"),
            ),
            Text.assemble((str(important), f"bold {IMPORTANT_RED}"), " important",
                          (f" · {datetime.now():%a %d %b}", "dim")),
        ]
        table = Table.grid(padding=(0, 1))
        table.add_column(no_wrap=True, min_width=11)  # the logo never gets squeezed
        table.add_column(no_wrap=True, style="dim")  # divider
        table.add_column(no_wrap=True, overflow="ellipsis")  # a long path gets cut instead
        for left, right in zip(logo, info):
            table.add_row(left, " │ ", right)
        self.info = info
        self.update(table)


class KeyBar(Static):
    """Two-line key help at the bottom."""

    def on_mount(self) -> None:
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.refresh_keys())
        self.refresh_keys()

    def on_resize(self) -> None:
        self.refresh_keys()

    def _section(self, keys, short: bool, sep: str) -> Text:
        accent = self.app.current_theme.accent or "yellow"
        show_done = getattr(self.app, "show_done", True)
        text = Text()
        for i, (key, long_label, short_label) in enumerate(keys):
            label = short_label if short else long_label
            if key == "h" and not show_done:
                label = "show" if short else "show done"
            if i:
                text.append(sep, style="dim")
            text.append(key, style=f"bold {accent}")
            text.append(f" {label}")
        return text

    def refresh_keys(self) -> None:
        width = (self.size.width or 200) - 2
        # wide → long labels; narrower → short labels; narrowest → also tighter separators
        for short, sep in ((False, " · "), (True, " · "), (True, "  ")):
            rows = [tuple(self._section(part, short, sep) for part in row) for row in KEYS]
            needed = sum(max(r[i].cell_len for r in rows) for i in range(3)) + 3 + 2
            if needed <= width:
                break
        table = Table.grid(expand=True)
        table.add_column(no_wrap=True)
        table.add_column(no_wrap=True, style="dim")  # separator
        table.add_column(no_wrap=True)
        table.add_column(ratio=1)  # empty space pushes the last column to the right
        table.add_column(no_wrap=True, justify="right")
        for left, middle, right in rows:
            table.add_row(left, " │ ", middle, "", right)
        self.table = table
        self.update(table)

    def plain_lines(self) -> list[str]:
        """The bar as plain text (for tests)."""
        from rich.console import Console

        with open("/dev/null", "w") as devnull:
            console = Console(width=self.size.width - 2, record=True, file=devnull)
            console.print(self.table)
            return console.export_text().splitlines()


# the keys side panel (menu → Keys): names only, same order as the key bar
HELP_KEYS = [
    ("Tasks", [("n", "new"), ("e", "edit"), ("space", "done"), ("!", "prio"), ("d", "delete"), ("u", "undo"),
               ("c", "copy")]),
    ("Groups", [("N", "new group"), ("E", "edit group"), ("D", "delete group")]),
    ("View", [("↑↓", "move"), ("⇧↑↓", "select more"), ("←→", "prev/next card"), ("/", "search"), ("esc", "clear search"), ("h", "hide/show done")]),
    ("App", [("k", "keys"), ("^p", "menu"), ("q", "quit")]),
]


class HelpPanel(Static):
    """Replaces Textual's own keys panel (same name, so the menu's "Keys" entry toggles it)."""

    def on_mount(self) -> None:
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.refresh_keys())
        self.refresh_keys()

    def refresh_keys(self) -> None:
        accent = self.app.current_theme.accent or "yellow"
        table = Table.grid(padding=(0, 1))
        table.add_column(justify="right", no_wrap=True)
        table.add_column(no_wrap=True)
        for n, (title, keys) in enumerate(HELP_KEYS):
            if n:
                table.add_row("", "")
            table.add_row("", Text(title, style="bold underline"))
            for key, name in keys:
                table.add_row(Text(key, style=f"bold {accent}"), name)
        self.table = table
        self.update(table)


class Tile(Static):
    def __init__(self, index: int, group: Group, tasks: list[Task], color: str):
        super().__init__()
        self.index = index
        self.group = group
        self.tasks = tasks
        self.color = Color.parse(color)
        self.styles.border_title_color = self.color
        if not group.priority:  # important cards get a thick yellow/red frame via CSS
            self.styles.border = ("round", self.color)
        self.border_title = group.name or "(no group)"
        done = sum(t.done for t in group.tasks)
        hidden = done and not any(t.done for t in tasks)
        self.border_subtitle = f"✓ {done} hidden" if hidden else ""
        if group.priority:
            self.add_class(f"prio{group.priority}")

    def paint(self, selected: int | None, marked: set[int] = frozenset()) -> None:
        # two columns, so wrapped lines stay indented under the text
        table = Table.grid(expand=True)
        table.add_column(width=3)
        table.add_column(ratio=1)
        box = self.color.rich_color
        for i, t in enumerate(self.tasks):
            sel = i == selected
            if t.done:
                mark, text = Text("☑", style="bold green"), Text.assemble((t.text, "dim strike"))
            else:
                mark, text = Text("☐", style=Style(color=box)), styled(t)
            if sel:
                style = "reverse"
            elif i in marked:  # part of a multi-selection
                base = Color.parse(self.app.current_theme.background or "#000000")
                style = Style(bgcolor=base.blend(self.color, 0.45).rich_color, bold=True)
            else:
                style = ""
            table.add_row(mark, text, style=style)
        if not self.tasks:
            table.add_row("", Text("no tasks", style="dim italic"))
        self.set_class(selected is not None, "current")
        self.styles.background = self.color.with_alpha(0.22 if selected is not None else 0.08)
        self.update(table)

    def on_click(self) -> None:
        self.app.anchor = None
        self.app.select_tile(self.index)


class Board(ScrollableContainer, can_focus=False):
    """Scrolls with the cursor; arrow keys go to the app, not to the scrollbar."""


class AddScreen(ModalScreen[str | None]):
    AUTO_FOCUS = "Input"
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, prompt: str, placeholder: str = "text…", value: str = ""):
        super().__init__()
        self.prompt = prompt
        self.placeholder = placeholder
        self.value = value

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Label(self.prompt)
            yield Input(self.value, placeholder=self.placeholder, id="new", select_on_focus=False)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ConfirmScreen(ModalScreen[bool]):
    BINDINGS = [
        Binding("y", "answer(True)", "Yes"),
        Binding("n", "answer(False)", "No"),
        Binding("escape", "answer(False)", "No"),
    ]

    def __init__(self, question: str):
        super().__init__()
        self.question = question

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Label(self.question)
            yield Label("[b]y[/b] = yes    [b]n[/b] / Esc = no", classes="hint")

    def action_answer(self, yes: bool) -> None:
        self.dismiss(yes)


NEW_LIST = "__new__"


def short_path(path: Path) -> str:
    path, home = str(Path(path).expanduser().resolve()), str(Path.home())
    return "~" + path[len(home):] if path.startswith(home) else path


def is_main_list(path: Path) -> bool:
    return Path(path).expanduser().resolve() == MAIN_LIST.expanduser().resolve()


def list_name(path: Path) -> str:
    return Path(path).name.removeprefix(".dafare-")


def to_trash(path: Path) -> bool:
    """Move a file to the desktop trash (recoverable). False if that is not possible."""
    for cmd in (["gio", "trash"], ["trash-put"]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run([*cmd, str(path)], check=True, capture_output=True, timeout=10)
                return True
            except (OSError, subprocess.SubprocessError):
                continue
    return False


class ListPicker(ModalScreen[str | None]):
    """Choose one of the lists, make a new one, rename (r) or delete (d) one."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("r", "rename", "Rename"),
        Binding("d", "delete", "Delete"),
    ]
    AUTO_FOCUS = "OptionList"

    def __init__(self, current: Path):
        super().__init__()
        self.current = Path(current).expanduser().resolve()
        self.paths: list[Path] = []

    def _load_paths(self) -> None:
        self.current = Path(self.app.path).expanduser().resolve()
        self.paths = [p.resolve() for p in list_files()]
        if self.current not in self.paths:  # e.g. opened with -f somewhere else
            self.paths.insert(0, self.current)

    def _labels(self) -> list[str]:
        return [("● " if p == self.current else "  ") + short_path(p) for p in self.paths] + ["+ New list…"]

    def compose(self) -> ComposeResult:
        self._load_paths()
        with Vertical(id="lists"):
            yield Label("[b]Lists[/b]\n[dim]Enter open · r rename · d delete · Esc back[/dim]")
            yield OptionList(*self._labels(), id="list-list")

    def on_mount(self) -> None:
        self.query_one(OptionList).highlighted = self.paths.index(self.current)

    def refresh_lists(self, highlight: Path | None = None) -> None:
        self._load_paths()
        options = self.query_one(OptionList)
        options.clear_options()
        options.add_options(self._labels())
        target = Path(highlight).resolve() if highlight else self.current
        options.highlighted = self.paths.index(target) if target in self.paths else 0

    def _highlighted_list(self) -> Path | None:
        i = self.query_one(OptionList).highlighted
        return self.paths[i] if i is not None and i < len(self.paths) else None

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        i = event.option_index
        self.dismiss(NEW_LIST if i == len(self.paths) else str(self.paths[i]))

    def action_rename(self) -> None:
        path = self._highlighted_list()
        if path is None:
            return
        if is_main_list(path):
            self.notify("The main list ~/.dafare keeps its name.", timeout=3)
            return

        async def renamed(name: str | None) -> None:
            new = new_list_path(name or "")
            if new is None or new == path:
                return
            if new.exists():
                self.notify(f"{short_path(new)} already exists.", severity="warning")
                return
            if await self.app.rename_list(path, new):
                self.refresh_lists(highlight=new)

        self.app.push_screen(AddScreen(f"Rename list [b]{short_path(path)}[/b]", "name…", list_name(path)), renamed)

    def action_delete(self) -> None:
        path = self._highlighted_list()
        if path is None:
            return
        if is_main_list(path):
            self.notify("The main list ~/.dafare can't be deleted.", timeout=3)
            return
        try:
            n = len(Doc.load(path).tasks)
        except OSError:
            n = 0

        async def delete(yes: bool | None) -> None:
            if yes and await self.app.delete_list(path):
                self.refresh_lists()

        what = f" with {n} task{'s' if n != 1 else ''}" if n else ""
        self.app.push_screen(ConfirmScreen(f"Delete list [b]{short_path(path)}[/b]{what}?\n"
                                           "[dim]It goes to the trash.[/dim]"), delete)

    def action_cancel(self) -> None:
        self.dismiss(None)


APP_URL = "https://github.com/pasqone/dafare"
APP_LICENSE = "GPL-3.0-or-later"
APP_AUTHOR = "p45q"


def app_version() -> str:
    try:
        from importlib.metadata import version

        return version("dafare")
    except Exception:
        return ""


class HelpScreen(ModalScreen[None]):
    """About dafare: version, files, author, licence."""

    BINDINGS = [Binding("escape", "close", "Close"), Binding("enter", "close", "Close")]

    def compose(self) -> ComposeResult:
        import platform

        import textual

        app = self.app
        logo = Text("\n").join(logo_lines(app.current_theme))
        head = Table.grid(padding=(0, 2))
        head.add_column()
        head.add_column()
        head.add_row(logo, Text.assemble(
            ("dafare", "bold"), (f" v{app_version()}", "dim"), "\n",
            ("A todo app for the terminal,\nworking on a plain-text list.", "dim")))
        facts = Table.grid(padding=(0, 2))
        facts.add_column(style="dim", justify="right")
        facts.add_column()
        for label, value in [
            ("List", short_path(app.path)),
            ("All lists", "~/.dafare, ~/.dafare-<name>"),
            ("Settings", short_path(config_path())),
            ("", ""),
            ("Author", APP_AUTHOR),
            ("License", APP_LICENSE),
            ("Source", APP_URL),
            ("", ""),
            ("Built with", f"Python {platform.python_version()} · Textual {textual.__version__}"),
        ]:
            facts.add_row(label, value)
        with Vertical(id="help"):
            yield Static(head)
            yield Static(facts, id="help-facts")
            yield Label('[i]"This is just a thing... and things can be replaced."[/i]', id="quote")

    def action_close(self) -> None:
        self.dismiss(None)


class MenuCommands(Provider):
    """The Ctrl+P menu in dafare's own order (Textual would sort it alphabetically)."""

    async def discover(self) -> Hits:
        for name, help_text, callback, *_ in self.app.get_system_commands(self.screen):
            yield DiscoveryHit(name, callback, help=help_text)

    async def search(self, query: str) -> Hits:
        matcher = self.matcher(query)
        for name, help_text, callback, *_ in self.app.get_system_commands(self.screen):
            if (score := matcher.match(name)) > 0:
                yield Hit(score, matcher.highlight(name), callback, help=help_text)


class ThemePicker(ModalScreen[str | None]):
    """Theme list: moving through it previews the theme, Enter keeps it, Esc goes back."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]
    AUTO_FOCUS = "OptionList"

    def __init__(self, current: str):
        super().__init__()
        self.original = current
        self.names: list[str] = []

    def compose(self) -> ComposeResult:
        self.names = usable_themes(self.app)
        with Vertical(id="themes"):
            yield Label("[b]Theme[/b]\n[dim]Enter keep · Esc back[/dim]")
            yield OptionList(*self.names, id="theme-list")

    def on_mount(self) -> None:
        if self.original in self.names:
            self.query_one(OptionList).highlighted = self.names.index(self.original)

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        self.app.theme = self.names[event.option_index]  # live preview

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(self.names[event.option_index])

    def action_cancel(self) -> None:
        self.app.theme = self.original
        self.dismiss(None)


class DafareApp(App):
    TITLE = "dafare"
    AUTO_FOCUS = None  # keys go to the board, not to the (hidden) search box
    COMMANDS = {MenuCommands}
    CSS = """
    #main { height: 1fr; }
    #board {
        layout: vertical;
        padding: 0 1;
        height: 1fr;
    }
    Tile {
        height: auto;
        border-title-style: bold;
        border-subtitle-color: $success;
        padding: 0 1 0 3;
    }
    Tile.prio1 { border: heavy #f2c94c; }
    Tile.prio2 { border: heavy #ff5c57; }
    HelpPanel {
        width: 28; height: 1fr;
        padding: 1 1; background: $panel; border-left: vkey $foreground 20%;
    }
    Banner { dock: top; height: 3; padding: 0 2; margin-bottom: 1; }
    KeyBar { dock: bottom; height: 2; padding: 0 1; background: $panel; }
    #empty { padding: 1 2; color: $text-muted; }
    #search { dock: bottom; display: none; }
    #search.visible { display: block; }
    AddScreen, ConfirmScreen { align: center middle; }
    ThemePicker { align: right middle; background: $background 0%; }
    ListPicker, HelpScreen { align: center middle; }
    #help {
        width: 62; height: auto;
        border: thick $accent; background: $surface; padding: 1 2;
    }
    #help-facts { margin: 1 0; }
    #lists {
        width: 50; height: auto; max-height: 80%;
        border: thick $accent; background: $surface; padding: 0 1;
    }
    #list-list { height: auto; max-height: 20; }
    #themes {
        width: 34; height: 80%; margin-right: 2;
        border: thick $accent; background: $surface; padding: 0 1;
    }
    #theme-list { height: 1fr; }
    .hint { margin-top: 1; color: $text-muted; }
    #dialog {
        width: 70; height: auto;
        border: thick $accent; background: $surface; padding: 1 2;
    }
    """
    BINDINGS = [
        Binding("up", "move(0, -1)", show=False),
        Binding("down", "move(0, 1)", show=False),
        Binding("shift+up", "extend(-1)", show=False),
        Binding("shift+down", "extend(1)", show=False),
        Binding("left", "move(-1, 0)", show=False),
        Binding("right", "move(1, 0)", show=False),
        Binding("space", "done", "Done"),
        Binding("h", "toggle_done", "Hide done"),
        Binding("d", "delete", "Del"),
        Binding("delete", "delete", show=False),
        Binding("D", "delete_group", "Del group", key_display="⇧D"),
        Binding("u", "undo", "Undo"),
        Binding("n", "add", "New"),
        Binding("e", "edit", "Edit"),
        Binding("E", "rename_group", show=False),
        Binding("N", "add_group", "New group"),
        Binding("exclamation_mark", "important", "Prio", key_display="!"),
        Binding("slash", "search", "Search", key_display="/"),
        Binding("escape", "clear_search", "Clear search", show=False),
        Binding("q", "quit", "Quit"),
        Binding("k", "toggle_keys", "Keys"),
        Binding("c", "copy", "Copy"),
        Binding("ctrl+p", "command_palette", "menu", show=False, priority=True),
    ]

    def __init__(self, path: Path):
        super().__init__()
        self.register_theme(THEME_1BIT)
        self.path = Path(path)
        self.doc = Doc.load(self.path)
        self.mtime = self._file_mtime()
        self.query_text = ""
        self.syncing = self.sync_again = False
        self.sync_error = ""  # reported once, not every minute
        self.sync_timer = None
        self.view: list[tuple[Group, list[Task]]] = []
        self.tiles: list[Tile] = []
        self.cur_tile = 0
        self.cur_task = 0
        self.anchor: tuple[int, int] | None = None  # start of a Shift+arrow selection
        self.undo_step = None  # ("done"/"reopened", task), ("deleted", line_no, raw), ("group", start, lines)
        raw_done = load_config().get("show_done")
        if isinstance(raw_done, bool):
            self.show_done = raw_done
        elif isinstance(raw_done, str):
            self.show_done = raw_done.lower() not in ("no", "false", "0")
        else:
            self.show_done = True

    # ---------- layout ----------

    def compose(self) -> ComposeResult:
        yield Banner()
        with Horizontal(id="main"):  # cards, and the keys panel when shown
            yield Board(id="board")
        yield Input(placeholder="search… (Enter: back to board, Esc: clear)", id="search")
        yield KeyBar()

    def get_system_commands(self, screen):
        """The menu (Ctrl+P): names only, no explanations."""
        yield SystemCommand("Lists", "", self.action_switch_list)
        yield SystemCommand("Theme", "", self.action_change_theme)
        if screen.query(HelpPanel):
            yield SystemCommand("Hide keys", "", self.action_hide_help_panel)
        else:
            yield SystemCommand("Show keys", "", self.action_show_help_panel)
        yield SystemCommand("Screenshot", "", lambda: self.set_timer(0.2, self.save_png_screenshot))
        yield SystemCommand("Help", "", lambda: self.push_screen(HelpScreen()))
        yield SystemCommand("Quit", "", self.action_quit)

    def action_switch_list(self) -> None:
        async def chosen(choice: str | None) -> None:
            if choice == NEW_LIST:
                self.push_screen(AddScreen("New list – just a name, e.g. [b]einkauf[/b]", "name…"), create)
            elif choice:
                await self.open_list(Path(choice))

        async def create(name: str | None) -> None:
            path = new_list_path(name or "")
            if path is None:
                return
            if path.exists():
                self.notify(f"{short_path(path)} already exists – opened it.", timeout=3)
            else:
                try:
                    path.write_text("", encoding="utf-8")
                except OSError as e:
                    self.notify(f"Cannot create {short_path(path)}: {e}", severity="error")
                    return
            await self.open_list(path)

        self.push_screen(ListPicker(self.path), chosen)

    async def rename_list(self, old: Path, new: Path) -> bool:
        try:
            old.rename(new)
        except OSError as e:
            self.notify(f"Cannot rename: {e}", severity="error")
            return False
        if self.path.expanduser().resolve() == old.resolve():
            self.path = new
            self.mtime = self._file_mtime()
            set_default_file(new)
            await self.rebuild()
        elif load_config().get("file") == str(old.resolve()):
            set_default_file(new)
        self.notify(f"Renamed to {short_path(new)}", timeout=3)
        return True

    async def delete_list(self, path: Path) -> bool:
        if not to_trash(path):
            self.notify("Cannot move the list to the trash – nothing deleted.", severity="error")
            return False
        if self.path.expanduser().resolve() == path.resolve():
            await self.open_list(MAIN_LIST.expanduser())  # also makes it the default again
        elif load_config().get("file") == str(path.resolve()):
            set_default_file(MAIN_LIST.expanduser())
        self.notify(f"Deleted {short_path(path)} (in the trash)", timeout=4)
        return True

    async def open_list(self, path: Path) -> None:
        """Show another list and make it the default for the next start."""
        try:
            doc = Doc.load(path)
        except OSError as e:
            self.notify(f"Cannot open {short_path(path)}: {e}", severity="error")
            return
        self.path, self.doc = Path(path), doc
        self.mtime = self._file_mtime()
        self.undo_step = None  # undo belongs to the previous list
        self.cur_tile = self.cur_task = 0
        try:
            set_default_file(self.path)
        except OSError as e:
            self.notify(f"Cannot save the choice: {e}", severity="warning")
        await self.rebuild()
        self.notify(f"List: {short_path(self.path)}", timeout=2)
        self.start_sync()

    def check_action(self, action: str, parameters) -> bool | None:
        if isinstance(self.screen, ModalScreen) and action not in ("quit", "command_palette"):
            return False  # a dialog is open: board keys stay quiet
        return True

    def action_toggle_keys(self) -> None:
        if self.screen.query(HelpPanel):
            self.action_hide_help_panel()
        else:
            self.action_show_help_panel()

    def action_change_theme(self) -> None:
        self._previewing = True

        def chosen(name: str | None) -> None:
            self._previewing = False
            if name:
                self.theme = name
                self._remember_theme(self.current_theme)

        self.push_screen(ThemePicker(self.theme), chosen)

    def action_copy(self) -> None:
        """Copy the selected task(s) (or the group name of an empty card)."""
        tasks, group = self.selected_tasks, self.current_group
        text = "\n".join(t.text for t in tasks) if tasks else (group.name if group else "")
        if self.anchor is not None:
            self.anchor = None
            self.paint()
        if not text:
            return
        if not copy_text(text):
            self.copy_to_clipboard(text)  # terminal clipboard (works in many terminals)
        self.notify(f"Copied {len(tasks)} tasks" if len(tasks) > 1 else f"Copied: {text}", timeout=2)

    def save_png_screenshot(self) -> None:
        """Screenshot as PNG in the pictures folder (SVG if ImageMagick is missing)."""
        svg = self.export_screenshot()
        folder = pictures_dir()
        stamp = datetime.now().strftime("%Y-%m-%d-%H%M")

        def work() -> None:
            try:
                folder.mkdir(parents=True, exist_ok=True)
                out = svg_to_png(svg, unique(folder / f"dafare-{stamp}.png"))
                if out is None:
                    out = unique(folder / f"dafare-{stamp}.svg")
                    out.write_text(svg, encoding="utf-8")
                    msg = f"Saved as SVG (PNG needs ImageMagick): {out}"
                else:
                    msg = f"Screenshot saved: {out}"
                self.call_from_thread(self.notify, msg, timeout=5)
            except OSError as e:
                self.call_from_thread(self.notify, f"Screenshot failed: {e}", severity="error")

        self.run_worker(work, thread=True)

    def action_show_help_panel(self) -> None:
        if not self.screen.query(HelpPanel):
            self.query_one("#main").mount(HelpPanel())

    def action_hide_help_panel(self) -> None:
        self.screen.query(HelpPanel).remove()

    def _remember_theme(self, theme) -> None:
        if getattr(self, "_previewing", False):
            return  # only a preview in the theme list
        if load_config().get("theme") == theme.name:
            return  # nothing new (also happens right at start-up)
        try:
            save_setting("theme", theme.name)
        except OSError as e:
            self.notify(f"Cannot save theme: {e}", severity="warning")

    async def on_mount(self) -> None:
        theme = load_config().get("theme")
        if theme in usable_themes(self):
            self.theme = theme
        self.theme_changed_signal.subscribe(self, self._remember_theme)
        self.sub_title = str(self.path)
        await self.rebuild()
        self.set_interval(2, self.check_file)
        if sync.settings():
            self.set_interval(60, self.start_sync)
            self.start_sync()

    def _compute_view(self) -> None:
        words = self.query_text.casefold().split()
        self.view = []
        for g in sorted(self.doc.groups, key=lambda g: -g.priority):
            tasks = g.open_tasks
            if self.show_done:
                tasks += [t for t in g.tasks if t.done]  # done ones at the bottom
            if words and not all(w in g.name.casefold() for w in words):
                tasks = [t for t in tasks if all(w in f"{t.text} {g.name}".casefold() for w in words)]
                if not tasks:
                    continue
            self.view.append((g, tasks))

    async def rebuild(self, keep: Task | Group | None = None) -> None:
        """Recompute visible tiles; put the cursor on `keep` if given."""
        self.anchor = None  # positions change, so a multi-selection ends here
        self._compute_view()
        if self.is_mounted and self.query(Banner):
            self.query_one(Banner).refresh_info()
        board = self.query_one("#board")
        await board.remove_children()
        order = {id(g): n for n, g in enumerate(self.doc.groups)}  # colour follows file order
        self.tiles = [
            Tile(i, g, tasks, CARD_COLORS[order[id(g)] % len(CARD_COLORS)])
            for i, (g, tasks) in enumerate(self.view)
        ]
        if self.tiles:
            await board.mount_all(self.tiles)
        else:
            await board.mount(Static("Nothing here.", id="empty"))
        if isinstance(keep, Group):
            for ti, (g, _) in enumerate(self.view):
                if g.line_no == keep.line_no:
                    self.cur_tile, self.cur_task = ti, 0
        elif keep is not None:
            for ti, (_, tasks) in enumerate(self.view):
                for ki, t in enumerate(tasks):
                    if t.line_no == keep.line_no:
                        self.cur_tile, self.cur_task = ti, ki
        self.paint()

    def paint(self) -> None:
        if not self.tiles:
            return
        self.cur_tile = max(0, min(self.cur_tile, len(self.tiles) - 1))
        n = len(self.view[self.cur_tile][1])
        self.cur_task = max(0, min(self.cur_task, n - 1))
        marked = self._selected_positions()
        for tile in self.tiles:
            rows = {ki for ti, ki in marked if ti == tile.index}
            tile.paint(self.cur_task if tile.index == self.cur_tile else None, rows)
        self.tiles[self.cur_tile].scroll_visible(animate=False)

    @property
    def current_task(self) -> Task | None:
        if not self.view:
            return None
        tasks = self.view[self.cur_tile][1]
        return tasks[self.cur_task] if tasks else None

    @property
    def current_group(self) -> Group | None:
        return self.view[self.cur_tile][0] if self.view else None

    def select_tile(self, index: int) -> None:
        self.cur_tile, self.cur_task = index, 0
        self.paint()

    # ---------- keys ----------

    def _flat(self) -> list[tuple[int, int]]:
        """All task positions (card, row) in screen order."""
        return [(ti, ki) for ti, (_, tasks) in enumerate(self.view) for ki in range(len(tasks))]

    def _selected_positions(self) -> list[tuple[int, int]]:
        if self.anchor is None or self.current_task is None:
            return []
        flat = self._flat()
        try:
            a, b = flat.index(self.anchor), flat.index((self.cur_tile, self.cur_task))
        except ValueError:
            return []
        return flat[min(a, b): max(a, b) + 1]

    @property
    def selected_tasks(self) -> list[Task]:
        """The Shift+arrow selection, or just the task under the cursor."""
        positions = self._selected_positions()
        if len(positions) > 1:
            return [self.view[ti][1][ki] for ti, ki in positions]
        return [self.current_task] if self.current_task else []

    def action_extend(self, dy: int) -> None:
        """Shift+↑/↓: select more tasks within the current card (stops at its edges)."""
        if self.current_task is None:
            return
        if self.anchor is None:
            self.anchor = (self.cur_tile, self.cur_task)
        target = self.cur_task + dy
        if 0 <= target < len(self.view[self.cur_tile][1]):
            self.cur_task = target
        self.paint()

    def action_move(self, dx: int, dy: int) -> None:
        self.anchor = None
        if not self.view:
            return
        n = len(self.view[self.cur_tile][1])
        if dx:  # left/right: previous/next card
            target = self.cur_tile + dx
            if 0 <= target < len(self.view):
                self.cur_tile, self.cur_task = target, 0
        elif dy < 0:
            if self.cur_task > 0:
                self.cur_task -= 1
            elif self.cur_tile > 0:  # jump to the card above
                self.cur_tile -= 1
                self.cur_task = len(self.view[self.cur_tile][1]) - 1
        else:
            if self.cur_task < n - 1:
                self.cur_task += 1
            elif self.cur_tile + 1 < len(self.view):  # card below
                self.cur_tile += 1
                self.cur_task = 0
        self.paint()

    async def action_done(self) -> None:
        """Toggle done. The cursor stays in place, so you can tick off one after another."""
        if len(tasks := self.selected_tasks) > 1:
            reopen = all(t.done for t in tasks)

            def apply(doc: Doc, found: list[Task]) -> None:
                for t in found:
                    current = doc.task_at(t.line_no)
                    if reopen:
                        doc.mark_open(current)
                    elif not current.done:
                        doc.mark_done(current)

            await self._batch(tasks, apply)
            self.notify(f"{len(tasks)} tasks {'open again' if reopen else 'done'}   (u = undo)", timeout=4)
            return
        task = self.current_task
        if task is None:
            return
        if task.done:
            if new := await self._edit(task, Doc.mark_open):
                self.undo_step = ("reopened", new)
        elif new := await self._edit(task, Doc.mark_done):
            self.undo_step = ("done", new)
            if not self.show_done:
                self.notify(f"Done: {new.text}   (u = undo)", timeout=4)

    async def action_toggle_done(self) -> None:
        self.show_done = not self.show_done
        self.query_one(KeyBar).refresh_keys()
        try:
            save_setting("show_done", "yes" if self.show_done else "no")
        except OSError:
            pass
        keep = self.current_task
        await self.rebuild(keep=keep if keep and not keep.done else None)
        self.notify("Showing done tasks" if self.show_done else "Hiding done tasks", timeout=2)

    async def action_delete(self) -> None:
        if len(tasks := self.selected_tasks) > 1:

            def apply(doc: Doc, found: list[Task]) -> None:
                for t in sorted(found, key=lambda t: -t.line_no):  # bottom up: line numbers stay valid
                    doc.delete(doc.task_at(t.line_no))

            await self._batch(tasks, apply)
            self.notify(f"Deleted {len(tasks)} tasks   (u = undo)", timeout=5)
            return
        task = self.current_task
        if task is None:
            return
        removed = await self._edit(task, Doc.delete)
        if removed:
            self.undo_step = ("deleted", *removed)
            self.notify(f"Deleted: {task.text}   (u = undo)", timeout=5)

    async def action_undo(self) -> None:
        step, self.undo_step = self.undo_step, None
        if step is None:
            self.notify("Nothing to undo.", timeout=2)
        elif step[0] == "done":
            if new := await self._edit(step[1], Doc.mark_open, keep=True):
                self.notify(f"Open again: {new.text}", timeout=3)
        elif step[0] == "edited":
            await self._edit(step[1], lambda d, t: d.set_text(t, step[2]), keep=True)
            self.notify("Edit undone.", timeout=2)
        elif step[0] == "renamed":
            doc = Doc.load(self.path)
            same = [g for g in doc.groups if g.line_no == step[1].line_no and g.name == step[1].name]
            if same:
                await self._save(doc, keep=doc.rename_group(same[0], step[2]))
                self.notify("Rename undone.", timeout=2)
        elif step[0] == "reopened":
            if new := await self._edit(step[1], Doc.mark_done, keep=True):
                self.notify(f"Done again: {new.text}", timeout=3)
        elif step[0] == "deleted":
            doc = Doc.load(self.path)
            new = doc.restore(step[1], step[2])
            await self._save(doc, keep=new)
            self.notify(f"Back again: {step[2].strip()}", timeout=3)
        elif step[0] == "snapshot":
            _, before, after = step
            if Doc.load(self.path).render() != after:
                self.notify("The file was changed elsewhere – cannot undo.", severity="warning")
                return
            await self._save(Doc(before, self.path))
            self.notify("Undone.", timeout=2)
        else:  # a whole group
            doc = Doc.load(self.path)
            group = doc.restore_lines(step[1], step[2])
            await self._save(doc, keep=group)
            self.notify(f"Group back again: {group.name if group else ''}", timeout=3)

    def action_delete_group(self) -> None:
        group = self.current_group
        if group is None:
            return

        async def delete(yes: bool | None = True) -> None:
            if not yes:
                return
            doc = Doc.load(self.path)
            same = [g for g in doc.groups if g.line_no == group.line_no and g.name == group.name]
            if not same:
                self.notify("The file was changed elsewhere – reloaded, please try again.", severity="warning")
                self.doc = doc
                await self.rebuild()
                return
            start, removed = doc.delete_group(same[0])
            await self._save(doc)
            self.undo_step = ("group", start, removed)
            self.notify(f"Deleted group: {group.name}   (u = undo)", timeout=5)

        n = len(group.tasks)
        if n == 0:
            self.call_later(delete)
        else:
            done = sum(t.done for t in group.tasks)
            extra = f", {done} of them done" if done else ""
            q = f"Delete group [b]{group.name or '(no group)'}[/b] with {n} task{'s' if n != 1 else ''}{extra}?"
            self.push_screen(ConfirmScreen(q), delete)

    async def action_important(self) -> None:
        """Cycle: normal → (!) → (!!) → normal."""
        if len(tasks := self.selected_tasks) > 1:
            level = (self.current_task.priority + 1) % 3  # all get the same level

            def apply(doc: Doc, found: list[Task]) -> None:
                for t in found:
                    doc.set_priority(doc.task_at(t.line_no), level)

            await self._batch(tasks, apply)
            return
        task = self.current_task
        if task:
            level = (task.priority + 1) % 3
            await self._edit(task, lambda d, t: d.set_priority(t, level), keep=True)

    def action_add(self) -> None:
        group = self.current_group
        name = group.name if group else ""

        async def added(text: str | None) -> None:
            if not text or not text.strip():
                return
            priority = 0
            if m := re.search(r"\s+(!!?)\s*$", text):
                priority, text = len(m.group(1)), text[: m.start()]
            doc = Doc.load(self.path)
            new = doc.add_task(name, text, priority)
            await self._save(doc, keep=new)

        prompt = f"New task in [b]{name or 'Inbox'}[/b]  –  end with ! or !! to mark it important"
        self.push_screen(AddScreen(prompt), added)

    def action_edit(self) -> None:
        task = self.current_task
        if task is None:
            self.notify("No task here. Shift+E renames the group.", timeout=3)
            return

        async def edited(text: str | None) -> None:
            if not text or not text.strip() or text.strip() == task.text:
                return
            old = task.text
            if new := await self._edit(task, lambda d, t: d.set_text(t, text), keep=True):
                self.undo_step = ("edited", new, old)

        self.push_screen(AddScreen("Edit task  –  Enter saves, Esc cancels", value=task.text), edited)

    def action_rename_group(self) -> None:
        group = self.current_group
        if group is None or group.line_no < 0:
            return

        async def renamed(name: str | None) -> None:
            if not name or not name.strip() or name.strip() == group.name:
                return
            doc = Doc.load(self.path)
            same = [g for g in doc.groups if g.line_no == group.line_no and g.name == group.name]
            if not same:
                self.notify("The file was changed elsewhere – reloaded, please try again.", severity="warning")
                self.doc = doc
                await self.rebuild()
                return
            new = doc.rename_group(same[0], name)
            await self._save(doc, keep=new)
            self.undo_step = ("renamed", new, group.name)

        self.push_screen(AddScreen("Rename group  –  Enter saves, Esc cancels", value=group.name), renamed)

    def action_add_group(self) -> None:
        async def added(name: str | None) -> None:
            if not name or not name.strip():
                return
            doc = Doc.load(self.path)
            existed = doc.has_group(name)
            group = doc.add_group(name)
            if existed:
                self.notify(f"Group '{group.name}' already exists.", timeout=3)
            else:
                await self._save(doc)
            await self.action_clear_search()
            await self.rebuild(keep=group)

        self.push_screen(AddScreen("New group – press [b]n[/b] afterwards to add tasks", "group name…"), added)

    def action_search(self) -> None:
        box = self.query_one("#search", Input)
        box.add_class("visible")
        box.focus()

    async def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "search":
            self.query_text = event.value
            self.cur_tile = self.cur_task = 0
            await self.rebuild()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "search":
            self.set_focus(None)
            if not event.value:
                event.input.remove_class("visible")

    async def action_clear_search(self) -> None:
        if self.anchor is not None:  # Esc first ends a multi-selection
            self.anchor = None
            self.paint()
            return
        box = self.query_one("#search", Input)
        box.remove_class("visible")
        self.set_focus(None)
        if box.value:
            box.value = ""  # triggers on_input_changed → rebuild

    # ---------- file ----------

    async def _edit(self, task: Task, change, keep: bool = False) -> Task | None:
        """Re-read the file, find the task again, change it, save."""
        try:
            doc = Doc.load(self.path)
        except OSError as e:
            self.notify(f"Cannot read file: {e}", severity="error")
            return None
        found = doc.locate(task)
        if found is None:
            self.notify("The file was changed elsewhere – reloaded, please try again.", severity="warning")
            self.doc = doc
            await self.rebuild()
            return None
        new = change(doc, found)
        await self._save(doc, keep=new if keep else None)
        return new

    async def _batch(self, tasks: list[Task], apply) -> None:
        """Change several tasks in one go; u restores the file as it was before."""
        doc = Doc.load(self.path)
        found = [doc.locate(t) for t in tasks]
        if any(f is None for f in found):
            self.notify("The file was changed elsewhere – reloaded, please try again.", severity="warning")
            self.doc = doc
            await self.rebuild()
            return
        before = doc.render()
        apply(doc, found)
        after = doc.render()
        if after == before:
            await self.rebuild()
            return
        await self._save(doc)
        self.undo_step = ("snapshot", before, after)

    async def _save(self, doc: Doc, keep: Task | Group | None = None) -> None:
        try:
            doc.save()
        except OSError as e:
            self.notify(f"Cannot save: {e}", severity="error")
            return
        self.doc = doc
        self.mtime = self._file_mtime()
        await self.rebuild(keep=keep)
        self.sync_soon()

    # ---------- sync ----------

    def sync_soon(self) -> None:
        """Upload a moment after the last change, not on every key press."""
        if not sync.settings():
            return
        if self.sync_timer:
            self.sync_timer.stop()
        self.sync_timer = self.set_timer(2, self.start_sync)

    def start_sync(self) -> None:
        if not sync.settings():
            return
        if self.syncing:
            self.sync_again = True
            return
        self.syncing = True
        self.run_worker(self._sync(self.path))

    async def _sync(self, path: Path) -> None:
        try:
            if not path.is_file():
                return
            what = await asyncio.to_thread(sync.sync_file, path)
        except (sync.SyncError, OSError, UnicodeError) as e:
            if str(e) != self.sync_error:
                self.sync_error = str(e)
                self.notify(f"Not synced: {e}", severity="warning", timeout=6)
        else:
            self.sync_error = ""
            if what in ("pulled", "merged") and path == self.path:
                await self.check_file()
        finally:
            self.syncing = False
            if self.sync_again:
                self.sync_again = False
                self.call_later(self.start_sync)

    def _file_mtime(self) -> float | None:
        try:
            return self.path.stat().st_mtime
        except OSError:
            return None

    async def check_file(self) -> None:
        """Pick up changes made in an editor while dafare is open."""
        m = self._file_mtime()
        if m is not None and m != self.mtime:
            self.mtime = m
            keep = self.current_task
            self.doc = Doc.load(self.path)
            await self.rebuild(keep=keep)
            self.notify("Todo file changed on disk – reloaded.", timeout=2)
