"""Sync core, tested against a tiny fake server that behaves like server/index.php."""

import hashlib
import http.server
import threading

import pytest

from dafare import sync
from dafare.cli import main
from dafare.config import load_config


def test_merge_takes_changes_from_both_sides():
    base = "Home\n    a\n    b\n    c\n"
    mine = "Home\n    a\n    b\n    c\n    mine\n"
    theirs = "Home\n    a\n    [x] b\n    c\n"
    assert sync.merge3(base, mine, theirs) == "Home\n    a\n    [x] b\n    c\n    mine\n"


def test_merge_same_spot_keeps_both():
    base = "G\n    a\n"
    assert sync.merge3(base, "G\n    a1\n", "G\n    a2\n") == "G\n    a1\n    a2\n"


def test_merge_same_change_not_doubled():
    base = "G\n    a\n"
    new = "G\n    a\n    x\n"
    assert sync.merge3(base, new, new) == new


def test_merge_both_add_at_end_keeps_both():
    base = "G\n    a\n"
    assert sync.merge3(base, "G\n    a\n    m\n", "G\n    a\n    t\n") == "G\n    a\n    m\n    t\n"


def test_union_adds_only_new_lines():
    assert sync.union("G\n    a\n", "G\n    a\n    b\n") == "G\n    a\n    b\n"


class Server:
    def __init__(self):
        self.files: dict[str, str] = {}
        srv = self
        token_hash = sync.token_hash("secret")

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _name(self):
                return self.path.split("list=")[1]

            def _auth(self):
                tok = self.headers.get("Authorization", "").removeprefix("Bearer ")
                ok = hashlib.sha256(tok.encode()).hexdigest() == token_hash
                if not ok:
                    self.send_response(401)
                    self.end_headers()
                return ok

            def do_GET(self):
                if not self._auth():
                    return
                body = srv.files.get(self._name())
                self.send_response(404 if body is None else 200)
                self.end_headers()
                if body is not None:
                    self.wfile.write(body.encode())

            def do_PUT(self):
                if not self._auth():
                    return
                n = int(self.headers["Content-Length"])
                new = self.rfile.read(n).decode()
                cur = srv.files.get(self._name())
                cur_hash = "" if cur is None else sync.digest(cur)
                if cur_hash != self.headers.get("If-Match", "").strip('"'):
                    self.send_response(409)
                    self.end_headers()
                    return
                srv.files[self._name()] = new
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok\n")

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.settings = sync.Settings(f"http://127.0.0.1:{self.httpd.server_port}", "secret")

    def close(self):
        self.httpd.shutdown()


@pytest.fixture
def server():
    s = Server()
    yield s
    s.close()


def test_first_push_then_unchanged(server, tmp_path):
    f = tmp_path / ".dafare"
    f.write_text("G\n    a\n")
    assert sync.sync_file(f, server.settings) == "pushed"
    assert server.files["main"] == "G\n    a\n"
    assert sync.sync_file(f, server.settings) == "unchanged"


def test_two_devices(server, tmp_path, monkeypatch):
    f = tmp_path / ".dafare"
    f.write_text("G\n    a\n")
    sync.sync_file(f, server.settings)
    other = tmp_path / "other" / ".dafare"
    other.parent.mkdir()
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state2"))
    sync.sync_file(other, server.settings)
    assert other.read_text() == "G\n    a\n"
    other.write_text("G\n    a\n    from-b\n")
    assert sync.sync_file(other, server.settings) == "pushed"
    monkeypatch.delenv("XDG_STATE_HOME")
    f.write_text("G\n    [x] a\n")
    assert sync.sync_file(f, server.settings) == "merged"
    assert f.read_text() == "G\n    [x] a\n    from-b\n"
    assert server.files["main"] == f.read_text()


def test_pull_only(server, tmp_path):
    f = tmp_path / ".dafare-work"
    f.write_text("G\n    a\n")
    sync.sync_file(f, server.settings)
    server.files["work"] = "G\n    a\n    b\n"
    assert sync.sync_file(f, server.settings) == "pulled"
    assert f.read_text() == "G\n    a\n    b\n"


def test_wrong_token(server, tmp_path):
    f = tmp_path / ".dafare"
    f.write_text("x\n")
    with pytest.raises(sync.SyncError, match="token"):
        sync.sync_file(f, sync.Settings(server.settings.url, "nope"))


def test_server_down(tmp_path):
    f = tmp_path / ".dafare"
    f.write_text("x\n")
    with pytest.raises(sync.SyncError, match="not reachable"):
        sync.sync_file(f, sync.Settings("http://127.0.0.1:9", "t"))


def test_init_writes_config_and_hash(tmp_path):
    srv = tmp_path / "srv"
    assert main(["sync", "init", "https://example.org/dafare/", "--server-dir", str(srv)]) == 0
    cfg = load_config()
    assert cfg["sync_url"] == "https://example.org/dafare"
    php = (srv / "config.php").read_text()
    assert sync.token_hash(cfg["sync_token"]) in php
    assert cfg["sync_token"] not in php


def test_init_makes_settings_private(tmp_path):
    from dafare.config import config_path

    main(["sync", "init", "https://example.org/d", "--server-dir", str(tmp_path / "s")])
    assert config_path().stat().st_mode & 0o077 == 0


def test_list_ids_are_safe(tmp_path):
    assert sync.list_id(tmp_path / ".dafare") == "main"
    assert sync.list_id(tmp_path / ".dafare-work") == "work"
    for odd in (".dafare-büro", ".dafare-main", "todo.md"):
        assert sync.list_id(tmp_path / odd).startswith("x-")


def test_edit_during_sync_is_not_overwritten(server, tmp_path, monkeypatch):
    f = tmp_path / ".dafare"
    f.write_text("G\n    a\n")
    sync.sync_file(f, server.settings)
    server.files["main"] = "G\n    a\n    remote\n"
    fetch, calls = sync._fetch, []

    def fetch_while_editing(*args):
        if not calls:
            f.write_text("G\n    [x] a\n")
        calls.append(1)
        return fetch(*args)

    # first read happens before the fetch, so the edit lands "in between"
    monkeypatch.setattr(sync, "_fetch", fetch_while_editing)
    sync.sync_file(f, server.settings)
    assert f.read_text() == "G\n    [x] a\n    remote\n"


def test_tui_pulls_on_start_and_pushes_changes(server, tmp_path):
    import asyncio

    from dafare.config import save_setting
    from dafare.tui import DafareApp

    f = tmp_path / ".dafare"
    f.write_text("G\n    a\n")
    sync.sync_file(f, server.settings)
    server.files["main"] = "G\n    a\n    remote\n"
    save_setting("sync_url", server.settings.url)
    save_setting("sync_token", server.settings.token)

    async def run():
        app = DafareApp(f)
        async with app.run_test() as pilot:
            await pilot.pause(0.5)
            assert [t.text for t in app.doc.tasks] == ["a", "remote"]
            await pilot.press("space")
            await pilot.pause(3)
            assert "[x] " in server.files["main"]

    asyncio.run(run())
