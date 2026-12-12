"""Sync a list with a small web endpoint (see server/index.php).

The server keeps one file per list and hands out its hash as a version.
We remember the last state both sides agreed on (the "base"). If both sides
changed since then, the two edits are merged line by line (three-way merge).
"""

from __future__ import annotations

import difflib
import hashlib
import os
import re
import secrets
import shutil
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from dafare.config import load_config

TIMEOUT = 10


class SyncError(Exception):
    pass


@dataclass
class Settings:
    url: str
    token: str


def settings() -> Settings | None:
    cfg = load_config()
    url, token = cfg.get("sync_url"), cfg.get("sync_token")
    return Settings(str(url).rstrip("/"), str(token)) if url and token else None


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def list_id(path: Path) -> str:
    """Name on the server: ~/.dafare -> main, ~/.dafare-work -> work."""
    name = Path(path).name
    if name == ".dafare":
        return "main"
    short = name.removeprefix(".dafare-")
    if short != "main" and re.fullmatch(r"[A-Za-z0-9_-]{1,60}", short):
        return short
    # umlauts, other file names: the server only accepts plain ASCII
    return "x-" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:32]


def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or "~/.local/state"
    return Path(base).expanduser() / "dafare" / "sync"


# ---------- merging ----------


def _regions(base: list[str], x: list[str]) -> list[tuple[int, int, list[str]]]:
    ops = difflib.SequenceMatcher(None, base, x, autojunk=False).get_opcodes()
    return [(i1, i2, x[j1:j2]) for tag, i1, i2, j1, j2 in ops if tag != "equal"]


def _side_text(base, regs, start, end) -> list[str]:
    out, cur = [], start
    for i1, i2, rep in regs:
        out += base[cur:i1] + rep
        cur = i2
    return out + base[cur:end]


def merge3(base: str, mine: str, theirs: str) -> str:
    """Combine two edits of the same base. Lines changed on only one side are
    taken as they are; if both sides changed the same spot, both versions are
    kept (nothing is lost, you tidy up by hand)."""
    b, m, t = (s.split("\n") for s in (base, mine, theirs))
    regs = sorted([(r, 0) for r in _regions(b, m)] + [(r, 1) for r in _regions(b, t)], key=lambda x: x[0][:2])
    out, pos, i = [], 0, 0
    while i < len(regs):
        start, end = regs[i][0][0], regs[i][0][1]
        group = [regs[i]]
        i += 1
        while i < len(regs) and (regs[i][0][0] < end or regs[i][0][0] == start):
            end = max(end, regs[i][0][1])
            group.append(regs[i])
            i += 1
        out += b[pos:start]
        sides = [[r for r, s in group if s == k] for k in (0, 1)]
        if not sides[1]:
            out += _side_text(b, sides[0], start, end)
        elif not sides[0]:
            out += _side_text(b, sides[1], start, end)
        else:
            ta, tb = (_side_text(b, s, start, end) for s in sides)
            out += ta + ([l for l in tb if l not in ta] if ta != tb else [])
        pos = end
    return "\n".join(out + b[pos:])


def union(a: str, b: str) -> str:
    """First sync of a device that already has its own list: keep both."""
    la = a.split("\n")
    extra = [l for l in b.split("\n") if l.strip() and l not in la]
    if not extra:
        return a
    return a.rstrip("\n") + "\n" + "\n".join(extra) + "\n"


# ---------- talking to the server ----------


def _request(s: Settings, name: str, method: str, body: str | None = None, etag: str | None = None):
    url = f"{s.url}/?{urllib.parse.urlencode({'list': name})}"
    req = urllib.request.Request(url, method=method, data=None if body is None else body.encode("utf-8"))
    req.add_header("Authorization", f"Bearer {s.token}")
    if etag is not None:
        req.add_header("If-Match", f'"{etag}"')
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except (urllib.error.URLError, OSError) as e:
        raise SyncError(f"server not reachable: {getattr(e, 'reason', e)}") from e


def _fetch(s: Settings, name: str) -> str | None:
    code, body = _request(s, name, "GET")
    if code == 404:
        return None
    if code == 401:
        raise SyncError("wrong token (sync_token in config.toml)")
    if code != 200:
        raise SyncError(f"server answered {code}")
    return body


def _push(s: Settings, name: str, text: str, remote: str | None) -> bool:
    """False if someone else saved in between."""
    code, _ = _request(s, name, "PUT", text, etag="" if remote is None else digest(remote))
    if code == 409:
        return False
    if code != 200:
        raise SyncError(f"server answered {code} when saving")
    return True


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8") if p.is_file() else ""


def _write(p: Path, text: str) -> None:
    p = p.resolve()  # a symlinked list stays a symlink
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".sync-tmp")
    tmp.write_text(text, encoding="utf-8", newline="")
    if p.exists():
        shutil.copymode(p, tmp)
    os.replace(tmp, p)


def _replace(p: Path, expected: str, new: str) -> bool:
    """Write only if the file was not edited while we talked to the server."""
    if _read(p) != expected:
        return False
    _write(p, new)
    return True


def sync_file(path: Path, s: Settings | None = None) -> str:
    """Bring one list in line with the server. Returns what happened:
    'unchanged', 'pushed', 'pulled' or 'merged'."""
    s = s or settings()
    if s is None:
        raise SyncError("sync is not set up (run: dafare sync init URL)")
    path = Path(path)
    name = list_id(path)
    base_file = state_dir() / f"{name}.base"
    base = base_file.read_text(encoding="utf-8") if base_file.is_file() else None
    result = "unchanged"
    for _ in range(4):
        local = _read(path)
        remote = _fetch(s, name)
        if remote is None:  # server has nothing yet
            if not local:
                return "unchanged"
            if _push(s, name, local, None):
                _write(base_file, local)
                return "pushed"
            continue
        if remote == local:
            _write(base_file, local)
            return result
        if base is None:  # first contact, both sides have content
            merged = union(remote, local)
        elif remote == base:  # only we changed
            merged = local
        elif local == base:  # only the server changed
            if not _replace(path, local, remote):
                continue
            _write(base_file, remote)
            return "pulled"
        else:
            merged = merge3(base, local, remote)
        if merged != local and not _replace(path, local, merged):
            continue
        if merged == remote or _push(s, name, merged, remote):
            _write(base_file, merged)
            return "merged" if merged != local and merged != remote else ("pushed" if merged != remote else "pulled")
        result = "merged"  # lost a race: fetch again and retry
    raise SyncError("server keeps changing, try again")
