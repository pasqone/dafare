"""Parser tests. The main test case is a neutral example list with the same quirks as a real one."""

from pathlib import Path

import pytest

from dafare.model import Doc

REAL = Path(__file__).parent / "fixtures" / "2do.md"


@pytest.fixture
def real():
    return Doc.load(REAL)


# ---------- the real file ----------


def test_real_file_groups(real):
    assert [g.name for g in real.groups] == [
        "Laptop setup",
        "mini PC homelab",
        "Website redesign",
        "SSH",
        "HA",
        "3D printing",
        "USB gadgets",
        "Android slideshow app",
        "https://example.com",
        "PASSWORDS",
    ]


def test_real_file_task_counts(real):
    counts = {g.name: len(g.tasks) for g in real.groups}
    assert counts["Laptop setup"] == 2
    assert counts["mini PC homelab"] == 3  # 8-space indentation
    assert counts["HA"] == 5
    assert counts["Android slideshow app"] == 0  # group without tasks
    assert counts["https://example.com"] == 1  # whitespace-only line is not a task
    assert len(real.tasks) == 20


def test_real_file_markers(real):
    by_text = {t.text: t for t in real.tasks}
    assert by_text["CNAME at DNS provider (!!) check"].priority == 2
    assert by_text["health check (!)"].priority == 1
    assert by_text["set hostname on laptop (?)"].unclear
    assert by_text["Vaultwarden (try Bitwarden first, see if I like it) test ONGOING"].ongoing
    assert not by_text["OpenClaw"].ongoing
    assert not any(t.done for t in real.tasks)


def test_real_file_numbers_kept(real):
    ha = real.find_group("HA")
    assert ha.tasks[0].text == "1. Übersicht dashboard (layout still open)"
    assert ha.tasks[1].text.startswith("3. ")


def test_real_file_roundtrip_is_exact(real):
    assert real.render() == REAL.read_text(encoding="utf-8")


def test_important_first(real):
    mini = real.find_group("mini")
    assert mini.open_tasks[0].text.startswith("CNAME")
    assert mini.priority == 2


# ---------- editing changes exactly one line ----------


def changed_lines(before: str, after: str):
    a, b = before.split("\n"), after.split("\n")
    return [(x, y) for x, y in zip(a, b) if x != y]


def test_mark_done_changes_one_line(real):
    before = real.render()
    task = real.find_group("HA").tasks[0]
    real.mark_done(task)
    after = real.render()
    assert changed_lines(before, after) == [
        ("    1. Übersicht dashboard (layout still open)",
         "    [x] 1. Übersicht dashboard (layout still open)")
    ]
    ha = real.find_group("HA")
    assert ha.tasks[0].done
    assert ha.tasks[0].text == "1. Übersicht dashboard (layout still open)"
    assert len(ha.open_tasks) == 4


def test_mark_done_and_back_restores_file(real):
    before = real.render()
    t = real.mark_done(real.tasks[5])
    real.mark_open(t)
    assert real.render() == before


def test_add_task_to_existing_group(real):
    before = real.render().split("\n")
    t = real.add_task("ha", "7. Rollläden", priority=1)
    after = real.render().split("\n")
    assert t.group.name == "HA"
    assert after[t.line_no] == "    7. Rollläden (!)"
    assert after[t.line_no - 1] == "    6. IKEA batteries"
    assert after[: t.line_no] + after[t.line_no + 1:] == before


def test_add_task_uses_group_indentation(real):
    t = real.add_task("mini PC", "Backup")
    assert real.lines[t.line_no] == "        Backup"


def test_add_task_new_group_at_end(real):
    t = real.add_task("Garten", "Hecke schneiden")
    assert t.group.name == "Garten"
    assert real.render().endswith("\n\n- Garten\n    Hecke schneiden\n")
    assert real.render().startswith(REAL.read_text(encoding="utf-8").rstrip())


def test_set_priority(real):
    t = real.search("OpenClaw")[0]
    t = real.set_priority(t, 1)
    assert t.raw == "        OpenClaw (!)"
    t = real.set_priority(t, 2)
    assert t.raw == "        OpenClaw (!!)"
    t = real.set_priority(t, 0)
    assert t.raw == "        OpenClaw"


def test_search_all_words(real):
    hits = real.search("ssh laptop")
    assert [t.text for t in hits] == ["ssh me@laptop.local"]


def test_save_roundtrip(real, tmp_path):
    p = tmp_path / "2do.md"
    real.save(p)
    assert p.read_bytes() == REAL.read_bytes()


# ---------- tolerance ----------


def test_tolerant_parsing():
    text = (
        "\t  loose task before any group\n"
        "Einkauf\n"
        "\t- Milch\n"
        "  * [X] Brot\n"
        "    - [x] Käse (!)\n"
        "      [x] - Wein\n"
        "# Heading group\n"
        "   \n"
        "\n"
        "  Tomaten (?)"  # no trailing newline
    )
    d = Doc(text)
    assert [g.name for g in d.groups] == ["", "Einkauf", "Heading group"]
    ein = d.groups[1]
    assert [t.text for t in ein.tasks] == ["Milch", "Brot", "Käse (!)", "Wein"]
    assert [t.done for t in ein.tasks] == [False, True, True, True]
    assert [t.text for t in ein.open_tasks] == ["Milch"]
    assert d.groups[2].tasks[0].unclear
    assert d.render() == text


def test_mark_open_with_bullet():
    d = Doc("G\n    - [x] Käse\n")
    d.mark_open(d.tasks[0])
    assert d.render() == "G\n    - Käse\n"


def test_crlf_is_kept():
    text = "- A\r\n    eins\r\n    zwei\r\n"
    d = Doc(text)
    d.mark_done(d.tasks[1])
    d.add_task("A", "drei")
    assert d.render() == "- A\r\n    eins\r\n    [x] zwei\r\n    drei\r\n"


def test_add_to_file_without_final_newline():
    d = Doc("- A\n    eins")
    d.add_task("B", "zwei")
    assert d.render() == "- A\n    eins\n\n- B\n    zwei\n"


def test_add_to_empty_file():
    d = Doc("")
    d.add_task("", "erste Aufgabe")
    assert d.render() == "- Inbox\n    erste Aufgabe\n"


def test_add_group(real):
    g = real.add_group("Garten")
    assert g.name == "Garten" and g.tasks == []
    assert real.render() == REAL.read_text(encoding="utf-8") + "\n- Garten\n"
    assert real.add_group("garten") is not None
    assert real.render().count("Garten") == 1


def test_delete_and_restore(real):
    before = real.render()
    t = real.search("IKEA")[0]
    line_no, raw = real.delete(t)
    assert "IKEA" not in real.render()
    assert len(real.find_group("HA").tasks) == 4
    real.restore(line_no, raw)
    assert real.render() == before


@pytest.mark.parametrize("name", ["Laptop setup", "SSH", "Android slideshow app", "PASSWORDS"])
def test_delete_group_and_restore(real, name):
    before = real.render()
    start, removed = real.delete_group(real.find_group(name))
    assert real.find_group(name) is None
    assert len(real.groups) == 9
    real.restore_lines(start, removed)
    assert real.render() == before


def test_delete_middle_group_keeps_neighbours(real):
    real.delete_group(real.find_group("SSH"))
    assert "homelab\n\n\n- HA\n" in real.render()


def test_set_text_keeps_indent_number_and_done(real):
    t = real.search("IKEA")[0]
    t = real.mark_done(t)
    t = real.set_text(t, "6. IKEA batteries swap")
    assert t.raw == "    [x] 6. IKEA batteries swap"
    t = real.set_text(real.search("OpenClaw")[0], "OpenClaw installieren")
    assert t.raw == "        OpenClaw installieren"


def test_rename_group_keeps_dash(real):
    before = real.render()
    g = real.rename_group(real.find_group("PASSWORDS"), "Passwords")
    assert real.lines[g.line_no] == "- Passwords"
    real.rename_group(g, "PASSWORDS")
    assert real.render() == before


def test_list_files_and_new_list_path(tmp_path):
    from dafare.config import list_files, new_list_path

    home = Path.home()  # a temp folder (conftest)
    for name in (".dafare", ".dafare-work", ".dafare-Einkauf", ".dafare.swp", ".dafare~", ".dafarex"):
        (home / name).write_text("")
    (home / ".dafare-dir").mkdir()
    assert [p.name for p in list_files()] == [".dafare", ".dafare-Einkauf", ".dafare-work"]
    assert new_list_path("  Garten Plan ") == home / ".dafare-Garten-Plan"
    assert new_list_path("Büro") == home / ".dafare-Büro"
    assert new_list_path(" / ") is None


def test_config_save_setting_preserves_booleans(tmp_path, monkeypatch):
    from dafare.config import config_path, load_config, save_setting

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    save_setting("show_done", False)
    save_setting("theme", "nord")
    assert load_config() == {"show_done": False, "theme": "nord"}
    text = config_path().read_text()
    assert "show_done = false" in text
    assert 'theme = "nord"' in text
