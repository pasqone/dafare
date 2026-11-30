"""Where is the todo file?  First match wins:

1. --file / -f on the command line
2. environment variable DAFARE_FILE
3. "file = ..." in ~/.config/dafare/config.toml
4. ~/.dafare (the default)
"""

from __future__ import annotations

import json
import os
import re
import tomllib
from pathlib import Path


DEFAULT_FILE = Path("~/.dafare")


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    return Path(base).expanduser() / "dafare" / "config.toml"


def todo_path(cli_value: str | None = None) -> Path:
    if cli_value:
        return Path(cli_value).expanduser()
    if env := os.environ.get("DAFARE_FILE"):
        return Path(env).expanduser()
    if value := load_config().get("file"):
        return (config_path().parent / Path(value).expanduser()).resolve()
    return DEFAULT_FILE.expanduser()


def load_config() -> dict:
    cfg = config_path()
    try:
        return tomllib.loads(cfg.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def save_setting(key: str, value: str | bool | None) -> None:
    """Store one setting (e.g. the theme) in config.toml, keeping the others.
    None removes the setting."""
    data = load_config()
    if value is None:
        data.pop(key, None)
    else:
        data[key] = value
    cfg = config_path()
    cfg.parent.mkdir(parents=True, exist_ok=True)
    def _format_val(v):
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, str):
            return json.dumps(v, ensure_ascii=False)
        return None

    lines = []
    for k, v in data.items():
        if (formatted := _format_val(v)) is not None:
            lines.append(f"{k} = {formatted}")
    cfg.write_text("# dafare settings\n" + "\n".join(lines) + "\n", encoding="utf-8")


# lists live next to the main one: ~/.dafare, ~/.dafare-einkauf, ~/.dafare-work …
# (editor leftovers like ~/.dafare.swp or ~/.dafare~ don't match)
LIST_RE = re.compile(r"^\.dafare(-[\w-]+)?$")


def list_files() -> list[Path]:
    """All lists in the home folder, the main one first."""
    home = Path.home()
    found = [p for p in home.glob(".dafare*") if p.is_file() and LIST_RE.match(p.name)]
    return sorted(found, key=lambda p: (p.name != ".dafare", p.name.casefold()))


def new_list_path(name: str) -> Path | None:
    """~/.dafare-<name>, with spaces and odd characters turned into '-'."""
    clean = re.sub(r"[^\w-]+", "-", name.strip()).strip("-")
    return Path.home() / f".dafare-{clean}" if clean else None


def set_default_file(path: Path) -> None:
    """Remember the list dafare opens next time (the main list needs no entry)."""
    path = Path(path).expanduser().resolve()
    save_setting("file", None if path == DEFAULT_FILE.expanduser().resolve() else str(path))
