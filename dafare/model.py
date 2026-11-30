"""Read 2do.md and change single lines in it, leaving everything else untouched.

The file is kept as a list of raw lines. Parsing only *looks* at the lines;
every edit replaces or inserts exactly one line, so writing the list back
reproduces the original file byte for byte, apart from that one change.

Rules:
- a non-blank line without indentation is a group (leading "- ", "* ", "#" ignored)
- an indented non-blank line is a task of the group above it
- "[x] " after the indentation (and an optional bullet) means done
- markers: (!!) very important, (!) important, (?) unclear, ONGOING status
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

BULLET_RE = re.compile(r"[-*+]\s+")
DONE_RE = re.compile(r"\[[xX]\]\s?")
PRIO_RE = re.compile(r"\s*\(!!?\)")
DONE_MARK = "[x] "
DEFAULT_INDENT = "    "


@dataclass
class Task:
    line_no: int  # index into Doc.lines
    raw: str  # the full line as it is in the file
    indent: str  # leading whitespace
    bullet: str  # optional "- " in front of the text
    text: str  # what remains (numbers like "1." included, done mark removed)
    done: bool
    group: Group | None = field(default=None, repr=False)

    @property
    def priority(self) -> int:
        """2 = (!!), 1 = (!), 0 = normal."""
        if "(!!)" in self.text:
            return 2
        if "(!)" in self.text:
            return 1
        return 0

    @property
    def unclear(self) -> bool:
        return "(?)" in self.text

    @property
    def ongoing(self) -> bool:
        return re.search(r"\bONGOING\b", self.text) is not None


@dataclass
class Group:
    line_no: int  # -1 for tasks that appear before any group line
    name: str
    tasks: list[Task] = field(default_factory=list)

    @property
    def open_tasks(self) -> list[Task]:
        """Not-done tasks, most important first (otherwise file order)."""
        open_ = [t for t in self.tasks if not t.done]
        return sorted(open_, key=lambda t: -t.priority)

    @property
    def priority(self) -> int:
        return max((t.priority for t in self.tasks if not t.done), default=0)


def _indent_width(s: str) -> int:
    return len(s.expandtabs(4)) - len(s.expandtabs(4).lstrip())


def _group_name(line: str) -> str:
    name = line.strip().lstrip("﻿")
    name = re.sub(r"^(#+\s*|[-*+]\s+)", "", name)
    return name.strip()


def parse_task(line_no: int, raw: str) -> Task:
    stripped = raw.lstrip()
    indent = raw[: len(raw) - len(stripped)]
    body = stripped.rstrip("\r")
    bullet = ""
    done = False
    if m := DONE_RE.match(body):  # "[x] - text"
        done, body = True, body[m.end():]
    if m := BULLET_RE.match(body):
        bullet, body = m.group(0), body[m.end():]
    if not done and (m := DONE_RE.match(body)):  # "- [x] text"
        done, body = True, body[m.end():]
    return Task(line_no, raw, indent, bullet, body.rstrip(), done)


class Doc:
    def __init__(self, text: str, path: Path | None = None):
        self.path = path
        self.newline = "\r\n" if "\r\n" in text else "\n"
        # split on the newline only: joining back gives the exact original text
        self.lines = text.split(self.newline)
        self._parse()

    # ---------- reading ----------

    @classmethod
    def load(cls, path: Path) -> Doc:
        path = Path(path)
        return cls(path.read_text(encoding="utf-8"), path)

    def _parse(self) -> None:
        self.groups: list[Group] = []
        current: Group | None = None
        for i, line in enumerate(self.lines):
            if not line.strip():
                continue
            if _indent_width(line) == 0:
                current = Group(i, _group_name(line))
                self.groups.append(current)
            else:
                if current is None:  # tasks before the first group
                    current = Group(-1, "")
                    self.groups.append(current)
                task = parse_task(i, line)
                task.group = current
                current.tasks.append(task)

    @property
    def tasks(self) -> list[Task]:
        return [t for g in self.groups for t in g.tasks]

    def render(self) -> str:
        return self.newline.join(self.lines)

    def find_group(self, name: str) -> Group | None:
        """Exact name (ignoring case), else a unique prefix, else a unique substring."""
        q = name.strip().casefold()
        exact = [g for g in self.groups if g.name.casefold() == q]
        if exact:
            return exact[0]
        for test in (lambda n: n.startswith(q), lambda n: q in n):
            hits = [g for g in self.groups if test(g.name.casefold())]
            if len(hits) == 1:
                return hits[0]
        return None

    def search(self, query: str, include_done: bool = False) -> list[Task]:
        """Tasks containing all words of the query (case-insensitive)."""
        words = query.casefold().split()
        return [
            t
            for t in self.tasks
            if (include_done or not t.done)
            and all(w in t.text.casefold() for w in words)
        ]

    def locate(self, task: Task) -> Task | None:
        """Find the same task again after the file was re-read."""
        if 0 <= task.line_no < len(self.lines) and self.lines[task.line_no] == task.raw:
            return self._task_at(task.line_no)
        same = [t for t in self.tasks if t.raw == task.raw]
        return same[0] if len(same) == 1 else None

    def task_at(self, line_no: int) -> Task | None:
        return self._task_at(line_no)

    def _task_at(self, line_no: int) -> Task | None:
        for t in self.tasks:
            if t.line_no == line_no:
                return t
        return None

    # ---------- changing (each edit touches one line) ----------

    def _set_line(self, line_no: int, new: str) -> Task:
        self.lines[line_no] = new
        self._parse()
        return self._task_at(line_no)

    def mark_done(self, task: Task) -> Task:
        if task.done:
            return task
        pos = len(task.indent) + len(task.bullet)
        return self._set_line(task.line_no, task.raw[:pos] + DONE_MARK + task.raw[pos:])

    def mark_open(self, task: Task) -> Task:
        if not task.done:
            return task
        start = len(task.indent)
        rest = task.raw[start:]
        if m := DONE_RE.match(rest):
            rest = rest[m.end():]
        else:
            b = BULLET_RE.match(rest)
            m = DONE_RE.match(rest, b.end())
            rest = rest[: b.end()] + rest[m.end():]
        return self._set_line(task.line_no, task.raw[:start] + rest)

    def set_text(self, task: Task, text: str) -> Task:
        """Replace the task's text; indentation, bullet and [x] stay as they are."""
        body_end = len(task.raw.rstrip())
        prefix = task.raw[: body_end - len(task.text)]
        tail = task.raw[body_end:]
        return self._set_line(task.line_no, prefix + text.strip() + tail)

    def rename_group(self, group: Group, name: str) -> Group:
        """Replace the group name; a leading "- " (or "#") stays."""
        raw = self.lines[group.line_no]
        body_end = len(raw.rstrip())
        prefix = raw[: body_end - len(group.name)]
        self.lines[group.line_no] = prefix + name.strip() + raw[body_end:]
        self._parse()
        return next(g for g in self.groups if g.line_no == group.line_no)

    def delete(self, task: Task) -> tuple[int, str]:
        """Remove the task's line; returns what is needed to put it back."""
        removed = (task.line_no, self.lines.pop(task.line_no))
        self._parse()
        return removed

    def delete_group(self, group: Group) -> tuple[int, list[str]]:
        """Remove the group line, all its tasks (done ones too) and the blank
        lines after it. Returns (position, removed lines) for undo."""
        start = group.line_no if group.line_no >= 0 else group.tasks[0].line_no
        later = [g.line_no for g in self.groups if g.line_no > start]
        if later:
            end = later[0]
        else:  # last group: keep the final newline, drop blank lines before it
            end = len(self.lines) - (1 if self.lines and self.lines[-1] == "" else 0)
            while start > 0 and not self.lines[start - 1].strip():
                start -= 1
        removed = self.lines[start:end]
        del self.lines[start:end]
        self._parse()
        return start, removed

    def restore_lines(self, start: int, lines: list[str]) -> Group | None:
        """Put a deleted group back (undo)."""
        self.lines[start:start] = lines
        self._parse()
        return next((g for g in self.groups if g.line_no >= start), None)

    def restore(self, line_no: int, raw: str) -> Task | None:
        """Put a deleted line back (undo)."""
        line_no = min(line_no, len(self.lines))
        self.lines.insert(line_no, raw)
        self._parse()
        return self._task_at(line_no)

    def set_priority(self, task: Task, level: int) -> Task:
        """Replace any (!)/(!!) marker with the given level (0 removes it)."""
        raw = task.raw
        end = raw.rstrip()
        tail = raw[len(end):]  # keep trailing whitespace / \r as it was
        end = PRIO_RE.sub("", end)
        mark = {0: "", 1: " (!)", 2: " (!!)"}[level]
        return self._set_line(task.line_no, end + mark + tail)

    def add_task(self, group_name: str, text: str, priority: int = 0) -> Task:
        text = text.strip()
        if priority:
            text += " (!!)" if priority == 2 else " (!)"
        group = self.find_group(group_name) if group_name.strip() else None
        if group is None and not group_name.strip() and self.groups:
            group = self.groups[0]
        if group is not None:
            indent = group.tasks[0].indent if group.tasks else self._usual_indent()
            insert_at = (group.tasks[-1].line_no if group.tasks else group.line_no) + 1
            self.lines.insert(insert_at, indent + text)
        else:
            insert_at = self._append_group(group_name.strip() or "Inbox")
            self.lines.insert(insert_at, self._usual_indent() + text)
        self._parse()
        return self._task_at(insert_at)

    def has_group(self, name: str) -> bool:
        q = name.strip().casefold()
        return any(g.name.casefold() == q for g in self.groups)

    def add_group(self, name: str) -> Group:
        """Append an empty group at the end (or return the one with that exact name)."""
        name = name.strip()
        for g in self.groups:
            if g.name.casefold() == name.casefold():
                return g
        line_no = self._append_group(name) - 1
        self._parse()
        return next(g for g in self.groups if g.line_no == line_no)

    def _usual_indent(self) -> str:
        indents = [t.indent for t in self.tasks]
        return max(set(indents), key=indents.count) if indents else DEFAULT_INDENT

    def _append_group(self, name: str) -> int:
        """Add a group line at the end; return where its first task goes."""
        dash = any(self.lines[g.line_no].lstrip("﻿").startswith("- ") for g in self.groups if g.line_no >= 0)
        has_final_newline = self.lines and self.lines[-1] == ""
        end = len(self.lines) - 1 if has_final_newline else len(self.lines)
        while end > 0 and not self.lines[end - 1].strip():
            end -= 1
        new = ([""] if end > 0 else []) + [("- " if dash or not self.groups else "") + name]
        self.lines[end:end] = new
        if not has_final_newline:
            self.lines.append("")
        return end + len(new)

    # ---------- writing ----------

    def save(self, path: Path | None = None) -> None:
        """Write atomically: a crash can never leave a half-written file."""
        target = Path(path or self.path).resolve()
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".dafare-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                f.write(self.render())
            if target.exists():
                shutil.copymode(target, tmp)
            os.replace(tmp, target)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
