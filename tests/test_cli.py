import shutil
from pathlib import Path

import pytest

from dafare.cli import main

REAL = Path(__file__).parent / "fixtures" / "2do.md"


@pytest.fixture
def todo(tmp_path, monkeypatch):
    p = tmp_path / "home" / ".dafare"  # default path ~/.dafare (HOME set in conftest)
    shutil.copy(REAL, p)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    return p


def test_ls_hides_done_and_sorts_important_first(todo, capsys):
    assert main(["ls"]) == 0
    out = capsys.readouterr().out
    assert out.index("mini PC homelab") < out.index("Laptop setup")  # (!!) group first
    assert "PASSWORDS" in out


def test_ls_group(todo, capsys):
    assert main(["ls", "ha"]) == 0
    out = capsys.readouterr().out
    assert "IKEA" in out and "OpenClaw" not in out


def test_add_with_bang(todo, capsys):
    assert main(["add", "SSH", "key", "on", "laptop", "!"]) == 0
    assert "    key on laptop (!)\n" in todo.read_text()


def test_add_with_bang_in_quotes(todo, capsys):
    assert main(["add", "SSH", "key on laptop !"]) == 0
    assert "    key on laptop (!)\n" in todo.read_text()
    assert main(["add", "SSH", "key on laptop !!"]) == 0
    assert "    key on laptop (!!)\n" in todo.read_text()


def test_add_creates_missing_default_file(tmp_path, monkeypatch, capsys):
    home = tmp_path / "new_home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    p = home / ".dafare"
    assert not p.exists()
    assert main(["add", "Inbox", "First task"]) == 0
    assert p.exists()
    assert "First task" in p.read_text()


def test_done_unique(todo, capsys):
    assert main(["done", "ikea"]) == 0
    assert "    [x] 6. IKEA batteries\n" in todo.read_text()
    capsys.readouterr()
    assert main(["ls", "HA"]) == 0
    out = capsys.readouterr().out
    assert "IKEA" not in out and "1 done" in out


def test_done_ambiguous_changes_nothing(todo, capsys):
    before = todo.read_text()
    assert main(["done", "laptop"]) == 1
    assert "more specific" in capsys.readouterr().out
    assert todo.read_text() == before


def test_file_option_and_env(todo, tmp_path, monkeypatch, capsys):
    other = tmp_path / "x.md"
    other.write_text("- Solo\n    one\n")
    assert main(["-f", str(other), "ls"]) == 0
    assert "Solo" in capsys.readouterr().out
    monkeypatch.setenv("DAFARE_FILE", str(other))
    assert main(["ls"]) == 0
    assert "Solo" in capsys.readouterr().out


def test_config_file(todo, tmp_path, monkeypatch, capsys):
    other = tmp_path / "y.md"
    other.write_text("- FromConfig\n")
    cfg = tmp_path / "cfg" / "dafare"
    cfg.mkdir(parents=True)
    (cfg / "config.toml").write_text(f'file = "{other}"\n')
    assert main(["ls"]) == 0
    assert "FromConfig" in capsys.readouterr().out


def test_missing_file(capsys):
    assert main(["ls"]) == 2
    assert "not found" in capsys.readouterr().out


def test_rm(todo, capsys):
    assert main(["rm", "jiggler"]) == 0
    text = todo.read_text()
    assert "jiggler" not in text
    assert "- USB gadgets\n\n" in text  # group stays


def test_rmgroup_needs_yes_without_terminal(todo, capsys):
    before = todo.read_text()
    assert main(["rmgroup", "HA"]) == 1
    assert "-y" in capsys.readouterr().out
    assert todo.read_text() == before
    assert main(["rmgroup", "HA", "-y"]) == 0
    assert "- HA" not in todo.read_text() and "IKEA" not in todo.read_text()


def test_rmgroup_asks(todo, monkeypatch, capsys):
    import dafare.cli as cli

    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(cli.console, "input", lambda q: "n")
    assert main(["rmgroup", "ssh"]) == 1
    assert "- SSH" in todo.read_text()
    monkeypatch.setattr(cli.console, "input", lambda q: "j")
    assert main(["rmgroup", "ssh"]) == 0
    assert "- SSH" not in todo.read_text()


def test_default_is_home_dafare_not_current_folder(todo, tmp_path, monkeypatch, capsys):
    (tmp_path / "2do.md").write_text("- WrongFile\n")
    monkeypatch.chdir(tmp_path)
    assert main(["ls"]) == 0
    out = capsys.readouterr().out
    assert "WrongFile" not in out and "Laptop setup" in out
