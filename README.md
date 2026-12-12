# dafare

<p align="center">
  <strong>A modern, distraction-free terminal card board for your plain-text Markdown todos.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.11+-3776ab.svg?style=flat-square&logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/built%20with-Textual-00d2ff.svg?style=flat-square" alt="Textual">
  <img src="https://img.shields.io/badge/format-Markdown-black.svg?style=flat-square&logo=markdown" alt="Markdown">
  <img src="https://img.shields.io/badge/license-GPL--3.0-blue.svg?style=flat-square" alt="License">
</p>

<p align="center">
  <img src="preview.png" alt="dafare preview" width="800">
</p>

---

*dafare* (*Italian for "to do"* / *"cose da fare"*) bridges the gap between the speed of plain text and the clarity of a visual card board.

Your tasks live in a simple file (`~/.dafare` by default). **dafare respects your file:** it only touches the lines an action is about (marking a task done changes exactly that one line). Your indentation, numbering, blank lines and line order stay byte-for-byte as they were.

---

## ✨ Features

- 📂 **Zero Lock-In:** Pure Markdown text file. Open and edit it in Neovim, VS Code, or sync it via Git or Syncthing.
- ⚡ **Dual Workflow:** Lightning-fast CLI for instant capture (`dafare add`, `dafare done`), plus a rich interactive TUI (`dafare`) when you need the big picture.
- 🗂️ **Visual Cards:** One colorful card per group, bold yellow/red frames for high-priority groups (shown first), completed tasks struck through at the bottom of each card.
- ⌨️ **Keyboard-Driven & Intuitive:** Fluid arrow navigation, multi-item selection with `Shift+↑/↓`, and single-key actions.
- 🔍 **Live Search:** Instant search (`/`) across all groups — every word you type must match.
- 🛡️ **Atomic & Safe:** Atomic writes prevent file corruption on unexpected shutdowns, robust undo (`u`), and deleted lists move safely to the desktop trash.
- 🔄 **Auto-Reload:** Keeps your terminal in sync if the file changes externally in another editor.
- 🌈 **Live Theme Switcher:** Pick from 15+ built-in themes (`Ctrl+P` → Theme) with real-time preview.

---

## 🚀 Quick Start

### Installation

Requires **Python 3.11+**. Developed and tested on Linux.

Install via [uv](https://github.com/astral-sh/uv) (recommended) or [pipx](https://github.com/pypa/pipx):

```bash
uv tool install git+https://github.com/pasqone/dafare.git
# or with pipx:
pipx install git+https://github.com/pasqone/dafare.git
```

Or run directly from source:

```bash
git clone https://github.com/pasqone/dafare.git
cd dafare
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
```

Update later with `uv tool upgrade dafare` (or `pipx upgrade dafare`).

### Optional helpers

dafare works without these; they only enable a few extras:

| Feature | Needs |
|---|---|
| Copy tasks to clipboard (`c`) | `wl-copy` (Wayland) or `xclip` / `xsel` (X11) |
| Delete lists to the trash | `gio` (GNOME, usually preinstalled) or `trash-put` (trash-cli) |
| PNG screenshots | ImageMagick (otherwise screenshots are saved as SVG) |

---

## Sync between devices (optional)

dafare can keep a list in sync through your own web space (PHP needed, HTTPS only).

1. Run `dafare sync init https://example.org/dafare-sync --server-dir server`
   and upload the contents of `server/` (with the new `config.php`) to that address.
2. On every other device run `dafare sync join https://example.org/dafare-sync`
   and enter the token that `dafare sync show` prints on the first one.

The app then syncs on start, after changes, once a minute and on quit;
`dafare sync` does it by hand. Changes from two devices are merged line by line.
Lists are stored unencrypted on your server, protected by the token.
A list is synced once you open it; renaming or deleting it is not passed on.

## ⚡ CLI Usage

Capture tasks or check your progress in milliseconds right from your shell:

```bash
dafare                           # opens the interactive TUI
dafare ls                        # list open tasks (important items first)
dafare ls HA                     # list tasks in a specific group
dafare add HA "Fix rolling door !"  # add task: trailing '!' = (!), '!!' = (!!)
dafare done ikea                 # mark task containing "ikea" as done
dafare rm ikea                   # delete task completely
dafare rmgroup HA                # delete a group and all its tasks (-y skips confirmation)
dafare -f project.md ls          # run on any custom Markdown file
```

---

## 🎮 Interactive TUI Controls

Launch the board anytime by typing `dafare`.

| Action | Keys | Description |
|---|---|---|
| **Tasks** | `Space` | Toggle done / open (keeps cursor steady) |
| | `!` | Cycle priority: normal → `(!)` important → `(!!)` critical |
| | `n` | Add new task to current group (end with `!` or `!!` for priority) |
| | `e` | Edit task text in place |
| | `d` / `Del` | Delete task |
| | `u` | **Undo** last action (toggle, delete, edit, or rename) |
| | `c` | Copy task or selected tasks to clipboard |
| **Groups** | `N` | Add new group |
| | `Shift+E` | Rename current group |
| | `Shift+D` | Delete current group (asks for confirmation) |
| **Navigation** | `↑` `↓` `←` `→` | Navigate tasks and jump between cards |
| | `Shift+↑` `Shift+↓` | Multi-select tasks within a card (`Space`, `!`, `d`, `c` act on all) |
| | `/` | Live search (Enter returns to board, `Esc` clears) |
| | `h` | Toggle hide / show completed tasks |
| **App** | `k` | Toggle side help panel |
| | `Ctrl+P` | Command menu (Lists, Theme, Show keys, Screenshot, Help, Quit) |
| | `q` | Quit |

> 💡 **Tip:** Hold `Shift` while dragging with the mouse to use your terminal's native text selection.

---

## 📁 The Plain-Text Format

`dafare` reads your natural Markdown notes without requiring awkward syntax:

```markdown
- Home Assistant
    1. Overview dashboard layout
    Fix garden pump (!!)
    [x] Buy batteries

- Work Project
    Setup SSH keys on server (!)
    Deploy preview containers ONGOING
    Document API endpoints (?)
```

- **Group:** A non-indented line (leading `- `, `* `, or `# ` headers are supported).
- **Task:** Any indented line under a group. Numbers (`1. `) and bullet points are preserved.
- **Priority:** `(!)` for important, `(!!)` for critical.
- **Markers:** `(?)` highlights unclear items, `ONGOING` marks in-progress tasks.
- **Done:** Represented by `[x]` after indentation.

---

## 📂 Multiple Lists

Manage separate boards for work, personal, and side-projects with ease:

- Press `Ctrl+P` → **Lists** to switch between lists, create a new one (`+ New list…`), rename (`r`), or delete (`d` to trash).
- Lists are stored cleanly in your home folder: `~/.dafare`, `~/.dafare-work`, `~/.dafare-shopping`, etc.
- Your last active list is automatically remembered for the next session.

---

## ⚙️ Configuration

dafare picks the todo file in this order (first match wins):

1. `dafare -f path/to/file.md`
2. the environment variable `DAFARE_FILE`
3. `file = "…"` in `~/.config/dafare/config.toml`
4. `~/.dafare` (default)

The config file is written for you when you switch lists, pick a theme or toggle completed tasks. You can also edit it by hand:

```toml
file = "~/notes/todo.md"
theme = "nord"
show_done = false
```

---

## 🛠️ Development & Testing

```bash
git clone https://github.com/pasqone/dafare.git && cd dafare
uv venv && uv pip install -e '.[dev]'
pytest    # runs all 87 automated CLI, Model, and TUI tests
```

---

## 📄 License

Distributed under the [GPL-3.0 License](LICENSE).  
Created with ❤️ by **p45q**.
