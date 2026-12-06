"""Drive the TUI headless, like pressing keys."""

import asyncio
import shutil

import pytest
from textual.widgets import Static
from pathlib import Path

from dafare.tui import DafareApp, usable_themes

REAL = Path(__file__).parent / "fixtures" / "2do.md"


def run(path, keys, size=(120, 40)):
    async def go():
        app = DafareApp(path)
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            for k in keys:
                await pilot.press(k)
                await pilot.pause()
            return app

    return asyncio.run(go())


def todo(tmp_path):
    p = tmp_path / "2do.md"
    shutil.copy(REAL, p)
    return p


def test_starts_on_most_important(tmp_path):
    p = todo(tmp_path)
    app = run(p, [])
    assert app.current_task.text == "CNAME at DNS provider (!!) check"
    xs = [t.region.x for t in app.tiles]
    assert len(set(xs)) == 1  # all cards stacked in one column


def test_x_marks_done(tmp_path):
    p = todo(tmp_path)
    app = run(p, ["down", "space"])
    assert "        [x] OpenClaw\n" in p.read_text()
    assert app.current_task.text.startswith("Vaultwarden")


def test_undo(tmp_path):
    p = todo(tmp_path)
    run(p, ["space", "u"])
    assert p.read_text() == REAL.read_text()


def test_bang_cycles_importance(tmp_path):
    p = todo(tmp_path)
    app = run(p, ["down", "exclamation_mark"])
    assert "        OpenClaw (!)\n" in p.read_text()
    assert app.current_task.text == "OpenClaw (!)"


def test_add_task(tmp_path):
    p = todo(tmp_path)
    run(p, ["n", *"Backup", "space", "exclamation_mark", "enter"])
    assert "        Backup (!)\n" in p.read_text()


def test_search_filters(tmp_path):
    p = todo(tmp_path)
    app = run(p, ["slash", *"ikea", "enter"])
    assert [g.name for g, _ in app.view] == ["HA"]
    assert app.current_task.text == "6. IKEA batteries"
    # typing a space in the search box must not mark anything done
    app = run(p, ["slash", "space", "escape"])
    assert p.read_text() == REAL.read_text()


def test_right_and_down_navigation(tmp_path):
    p = todo(tmp_path)
    app = run(p, ["right"])
    assert app.current_group.name == "PASSWORDS"
    app = run(p, ["down", "down", "down"])  # past the last task → card below
    assert app.current_group.name == "PASSWORDS"


def test_g_adds_group(tmp_path):
    p = todo(tmp_path)
    app = run(p, ["N", *"Garten", "enter", "n", *"Hecke", "enter"])
    assert p.read_text().endswith("\n\n- Garten\n    Hecke\n")
    assert app.current_group.name == "Garten"
    # existing name: nothing added
    before = p.read_text()
    run(p, ["N", *"garten", "enter"])
    assert p.read_text() == before


def test_delete_and_undo(tmp_path):
    p = todo(tmp_path)
    app = run(p, ["down", "d"])
    assert "OpenClaw" not in p.read_text()
    assert app.current_task.text.startswith("Vaultwarden")
    run(p, ["down", "d", "u"])
    assert p.read_text() == REAL.read_text().replace("        OpenClaw\n", "")  # first run's delete stays


def test_delete_undo_restores_exact_file(tmp_path):
    p = todo(tmp_path)
    run(p, ["right", "d", "u"])
    assert p.read_text() == REAL.read_text()


def test_theme_is_remembered(tmp_path):
    p = todo(tmp_path)

    async def go():
        app = DafareApp(p)
        async with app.run_test() as pilot:
            app.theme = "nord"
            await pilot.pause()
        app2 = DafareApp(p)
        async with app2.run_test() as pilot:
            await pilot.pause()
            return app2.theme

    assert asyncio.run(go()) == "nord"


def test_delete_group_asks_first(tmp_path):
    p = todo(tmp_path)
    app = run(p, ["right", "D", "n"])  # PASSWORDS, answer no
    assert p.read_text() == REAL.read_text()
    app = run(p, ["right", "D", "y"])
    text = p.read_text()
    assert "PASSWORDS" not in text and "health check" not in text
    assert text.endswith("    test it\n")
    assert all(g.name != "PASSWORDS" for g, _ in app.view)


def test_delete_group_undo(tmp_path):
    p = todo(tmp_path)
    run(p, ["right", "right", "D", "y", "u"])
    assert p.read_text() == REAL.read_text()


def test_delete_empty_group_without_question(tmp_path):
    p = todo(tmp_path)
    run(p, ["N", *"Leer", "enter", "D"])
    assert p.read_text() == REAL.read_text()


def test_done_tasks_stay_visible_and_toggle(tmp_path):
    p = todo(tmp_path)
    app = run(p, ["down", "space"])
    mini = app.view[0][1]
    assert [t.text for t in mini][-1] == "OpenClaw" and mini[-1].done  # moved to the bottom
    run(p, ["down", "down", "space"])  # space on the done task makes it open again
    assert p.read_text() == REAL.read_text()


def test_h_hides_done_and_is_remembered(tmp_path):
    p = todo(tmp_path)
    app = run(p, ["down", "space", "h"])
    assert all(not t.done for _, tasks in app.view for t in tasks)
    app = run(p, [])
    assert all(not t.done for _, tasks in app.view for t in tasks)
    app = run(p, ["h"])
    assert any(t.done for _, tasks in app.view for t in tasks)


def test_e_edits_task(tmp_path):
    p = todo(tmp_path)
    app = run(p, ["down", "e", *" bauen", "enter"])
    assert "        OpenClaw bauen\n" in p.read_text()
    assert app.current_task.text == "OpenClaw bauen"
    run(p, ["down", "e", *"!!", "enter", "u"])
    assert "        OpenClaw bauen\n" in p.read_text()


def test_shift_e_renames_group(tmp_path):
    p = todo(tmp_path)
    app = run(p, ["right", "E", "ctrl+a", "ctrl+k", *"Passwords", "enter"])
    assert "\n- Passwords\n" in p.read_text()
    assert app.current_group.name == "Passwords"


def test_key_bar_fits_and_menu_quit_right_aligned(tmp_path):
    from dafare.tui import KeyBar

    p = todo(tmp_path)

    async def go(width):
        app = DafareApp(p)
        async with app.run_test(size=(width, 20)) as pilot:
            await pilot.pause()
            before = app.query_one(KeyBar).plain_lines()
            await pilot.press("h")
            await pilot.pause()
            return before, app.query_one(KeyBar).plain_lines()

    for width in (80, 140):
        before, after = asyncio.run(go(width))
        assert len(before) == 2
        assert before[0].rstrip().endswith("^p menu") and before[1].rstrip().endswith("q quit")
        assert before[0].index("│") == before[1].index("│")  # separators line up
        assert "…" not in "".join(before)  # nothing cut off
        assert ("hide" in before[1]) != ("hide" in after[1])  # h flips hide/show


def test_start_does_not_rewrite_config(tmp_path):
    from dafare.config import config_path, save_setting

    p = todo(tmp_path)
    save_setting("theme", "nord")
    before = config_path().stat().st_mtime_ns
    run(p, [])
    assert config_path().stat().st_mtime_ns == before


def test_keys_panel_lists_only_our_keys(tmp_path):
    from rich.console import Console

    from dafare.tui import HelpPanel

    p = todo(tmp_path)

    async def go():
        app = DafareApp(p)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            app.action_show_help_panel()
            await pilot.pause()
            panel = app.screen.query_one(HelpPanel)
            console = Console(width=40, record=True, file=open("/dev/null", "w"))
            console.print(panel.table)
            text = console.export_text()
            app.action_hide_help_panel()
            await pilot.pause()
            return text, len(app.screen.query(HelpPanel))

    text, left = asyncio.run(go())
    assert "^p menu" in text and "space done" in text
    assert "palette" not in text and "Focus" not in text and "tab" not in text
    assert left == 0


def test_menu_has_names_only(tmp_path):
    p = todo(tmp_path)

    async def go():
        app = DafareApp(p)
        async with app.run_test() as pilot:
            await pilot.pause()
            first = list(app.get_system_commands(app.screen))
            app.action_show_help_panel()
            await pilot.pause()
            second = list(app.get_system_commands(app.screen))
            return first, second

    first, second = asyncio.run(go())
    assert [c.title for c in first] == ["Lists", "Theme", "Show keys", "Screenshot", "Help", "Quit"]
    assert all(c.help == "" for c in first)
    assert second[2].title == "Hide keys"


def test_k_toggles_keys_panel(tmp_path):
    from dafare.tui import HelpPanel

    p = todo(tmp_path)

    async def go():
        app = DafareApp(p)
        async with app.run_test() as pilot:
            await pilot.pause()
            counts = []
            for _ in range(2):
                await pilot.press("k")
                await pilot.pause()
                counts.append(len(app.screen.query(HelpPanel)))
            return counts

    assert asyncio.run(go()) == [1, 0]


def test_c_copies_selected_task(tmp_path, monkeypatch):
    import dafare.tui as tui

    copied = []
    monkeypatch.setattr(tui, "copy_text", lambda text: copied.append(text) or True)
    run(todo(tmp_path), ["down", "c"])
    assert copied == ["OpenClaw"]


def test_theme_preview_and_escape(tmp_path):
    from dafare.config import load_config, save_setting

    p = todo(tmp_path)
    save_setting("theme", "nord")

    async def go(confirm):
        app = DafareApp(p)
        async with app.run_test() as pilot:
            await pilot.pause()
            app.action_change_theme()
            await pilot.pause()
            await pilot.press("down")
            await pilot.pause()
            preview = app.theme
            await pilot.press(confirm)
            await pilot.pause()
            return preview, app.theme

    preview, after = asyncio.run(go("escape"))
    assert preview != "nord"  # theme switched while moving through the list
    assert after == "nord" and load_config()["theme"] == "nord"  # Esc: back, nothing saved
    preview, after = asyncio.run(go("enter"))
    assert after == preview and load_config()["theme"] == preview  # Enter: kept and saved


def test_screenshot_png_and_svg_fallback(tmp_path, monkeypatch):
    import dafare.tui as tui

    pics = tmp_path / "pics"
    monkeypatch.setattr(tui, "pictures_dir", lambda: pics)

    def shoot():
        async def go():
            app = DafareApp(todo(tmp_path))
            async with app.run_test() as pilot:
                await pilot.pause()
                app.save_png_screenshot()
                await app.workers.wait_for_complete()
                await pilot.pause()

        asyncio.run(go())

    monkeypatch.setattr(tui, "svg_to_png", lambda svg, out: out.write_bytes(b"PNG") or out)
    shoot()
    shoot()
    assert sorted(f.suffix for f in pics.iterdir()) == [".png", ".png"]  # second one got "-2"
    monkeypatch.setattr(tui, "svg_to_png", lambda svg, out: None)  # no ImageMagick
    shoot()
    assert any(f.suffix == ".svg" and "<svg" in f.read_text() for f in pics.iterdir())


def test_multi_select_done_and_undo(tmp_path):
    p = todo(tmp_path)
    app = run(p, ["shift+down", "shift+down", "space"])
    text = p.read_text()
    for line in ("[x] CNAME at DNS provider (!!) check", "[x] OpenClaw", "[x] Vaultwarden"):
        assert line in text
    assert app.anchor is None  # selection ends after the action
    run(p, ["u"])  # a fresh app has no undo step …
    assert "[x] OpenClaw" in p.read_text()
    p.write_text(REAL.read_text())
    run(p, ["shift+down", "shift+down", "space", "u"])  # … the same app does
    assert p.read_text() == REAL.read_text()


def test_multi_select_stays_in_card_delete_and_undo(tmp_path):
    p = todo(tmp_path)
    app = run(p, ["shift+down"] * 4)  # card has 3 tasks: stops at the last one
    assert app.current_group.name == "mini PC homelab"
    assert len(app.selected_tasks) == 3
    run(p, ["shift+down"] * 4 + ["d"])
    text = p.read_text()
    for gone in ("CNAME", "OpenClaw", "Vaultwarden"):
        assert gone not in text
    assert "health check (!)" in text  # next card untouched
    assert "- mini PC homelab\n" in text  # group stays
    p.write_text(REAL.read_text())
    run(p, ["shift+down"] * 4 + ["d", "u"])
    assert p.read_text() == REAL.read_text()


def test_multi_select_prio_same_level(tmp_path):
    p = todo(tmp_path)
    run(p, ["down", "shift+down", "exclamation_mark"])  # OpenClaw + Vaultwarden
    text = p.read_text()
    assert "        OpenClaw (!)\n" in text
    assert "test ONGOING (!)\n" in text


def test_multi_select_copy_and_shift_up(tmp_path, monkeypatch):
    import dafare.tui as tui

    copied = []
    monkeypatch.setattr(tui, "copy_text", lambda text: copied.append(text) or True)
    run(todo(tmp_path), ["down", "down", "shift+up", "c"])
    assert copied == ["OpenClaw\nVaultwarden (try Bitwarden first, see if I like it) test ONGOING"]


def test_arrow_or_esc_ends_selection(tmp_path):
    p = todo(tmp_path)
    app = run(p, ["shift+down", "down"])
    assert app.anchor is None and len(app.selected_tasks) == 1
    app = run(p, ["shift+down", "escape"])
    assert app.anchor is None
    app = run(p, ["shift+down", "space"])  # only after Esc/arrow it's single again
    assert app.anchor is None


def test_banner_counts_follow_changes(tmp_path):
    from dafare.tui import Banner

    p = todo(tmp_path)

    async def go():
        app = DafareApp(p)
        async with app.run_test() as pilot:
            await pilot.pause()
            first = str(app.query_one(Banner).info[1])
            await pilot.press("space")
            await pilot.pause()
            return first, str(app.query_one(Banner).info[1]), str(app.query_one(Banner).info[0])

    first, after, name = asyncio.run(go())
    assert first.startswith("20 open") and first.endswith("0 done · 0%")
    assert after.startswith("19 open") and after.endswith("1 done · 5%")
    assert "▰▱▱▱▱▱▱▱" not in first and "▱▱▱▱▱▱▱▱" in first
    assert name.startswith("dafare")


def test_banner_counts_important(tmp_path):
    from dafare.tui import Banner

    p = todo(tmp_path)

    async def go():
        app = DafareApp(p)
        async with app.run_test() as pilot:
            await pilot.pause()
            return str(app.query_one(Banner).info[2])

    assert asyncio.run(go()).startswith("2 important · ")  # CNAME (!!) and health check (!)


def test_ansi_themes_not_offered_or_loaded(tmp_path):
    from dafare.config import save_setting
    from dafare.tui import ThemePicker

    p = todo(tmp_path)
    save_setting("theme", "ansi-dark")  # e.g. chosen in an older version

    async def go():
        app = DafareApp(p)
        async with app.run_test() as pilot:
            await pilot.pause()
            app.action_change_theme()
            await pilot.pause()
            return app.theme, app.screen.names

    theme, names = asyncio.run(go())
    assert theme != "ansi-dark"
    assert names and not any(n.startswith("ansi") for n in names)
    assert "gruvbox" in names


def _home_lists():
    home = Path.home()  # a temp folder (conftest)
    main = home / ".dafare"
    shutil.copy(REAL, main)
    (home / ".dafare-einkauf").write_text("- Markt\n    Brot\n")
    return main


def test_switch_list_and_remember(tmp_path):
    from dafare.config import load_config, todo_path

    main = _home_lists()

    async def go(keys):
        app = DafareApp(todo_path())
        async with app.run_test() as pilot:
            await pilot.pause()
            app.action_switch_list()
            await pilot.pause()
            for k in keys:
                await pilot.press(k)
                await pilot.pause()
            return app

    app = asyncio.run(go(["down", "enter"]))  # second entry: ~/.dafare-einkauf
    assert app.path.name == ".dafare-einkauf"
    assert [g.name for g in app.doc.groups] == ["Markt"]
    assert todo_path().name == ".dafare-einkauf"  # remembered for the next start
    app = asyncio.run(go(["up", "enter"]))  # back to the main list
    assert app.path.resolve() == main.resolve()
    assert "file" not in load_config()  # main list = no entry needed


def test_new_list_from_menu(tmp_path):
    from dafare.config import todo_path

    _home_lists()

    async def go():
        app = DafareApp(todo_path())
        async with app.run_test() as pilot:
            await pilot.pause()
            app.action_switch_list()
            await pilot.pause()
            for k in ["down", "down", "enter", *"Garten", "enter"]:  # "+ New list…" is last
                await pilot.press(k)
                await pilot.pause()
            return app, [c.title for c in app.get_system_commands(app.screen)]

    app, menu = asyncio.run(go())
    new = Path.home() / ".dafare-Garten"
    assert new.exists() and new.read_text() == ""
    assert app.path == new and todo_path() == new
    assert "Lists" in menu


def _picker_run(keys, setup=None):
    """Open the list picker and press keys; returns the app."""
    from dafare.config import todo_path

    async def go():
        app = DafareApp(todo_path())
        async with app.run_test() as pilot:
            await pilot.pause()
            app.action_switch_list()
            await pilot.pause()
            for k in keys:
                await pilot.press(k)
                await pilot.pause()
            return app

    return asyncio.run(go())


@pytest.fixture
def fake_trash(monkeypatch):
    import dafare.tui as tui

    trashed = []
    monkeypatch.setattr(tui, "to_trash", lambda p: trashed.append(p.name) or p.unlink() or True)
    return trashed


def test_rename_list(tmp_path):
    from dafare.config import todo_path

    _home_lists()
    _picker_run(["down", "enter"])  # open ~/.dafare-einkauf (now the default)
    app = _picker_run(["r", "ctrl+a", "ctrl+k", *"markt", "enter"])  # rename the open list
    home = Path.home()
    assert not (home / ".dafare-einkauf").exists() and (home / ".dafare-markt").exists()
    assert app.path.name == ".dafare-markt"
    assert todo_path().name == ".dafare-markt"  # the default follows the rename


def test_main_list_cannot_be_renamed_or_deleted(tmp_path, fake_trash):
    _home_lists()
    _picker_run(["r", "enter"])
    _picker_run(["d", "y"])
    assert (Path.home() / ".dafare").exists() and fake_trash == []


def test_delete_list_asks_and_falls_back_to_main(tmp_path, fake_trash):
    from dafare.config import load_config

    _home_lists()
    _picker_run(["down", "enter"])  # open ~/.dafare-einkauf
    _picker_run(["d", "n"])  # the open list is highlighted; answer no
    assert (Path.home() / ".dafare-einkauf").exists()
    app = _picker_run(["d", "y"])
    assert fake_trash == [".dafare-einkauf"]
    assert app.path.name == ".dafare"  # back on the main list
    assert "file" not in load_config()


def test_board_keys_quiet_while_dialog_open(tmp_path):
    main = _home_lists()
    before = main.read_text()
    _picker_run(["space", "u", "exclamation_mark"])
    assert main.read_text() == before


def test_menu_keeps_our_order(tmp_path):
    from dafare.tui import MenuCommands

    p = todo(tmp_path)

    async def go():
        app = DafareApp(p)
        async with app.run_test() as pilot:
            await pilot.pause()
            provider = MenuCommands(app.screen)
            return [hit.display for hit in [h async for h in provider.discover()]]

    assert [str(t) for t in asyncio.run(go())] == ["Lists", "Theme", "Show keys", "Screenshot", "Help", "Quit"]


def test_help_screen(tmp_path):
    from rich.console import Console

    from dafare.tui import HelpScreen

    p = todo(tmp_path)

    async def go():
        app = DafareApp(p)
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            app.push_screen(HelpScreen())
            await pilot.pause()
            with open("/dev/null", "w") as devnull:
                console = Console(width=80, record=True, file=devnull)
                for w in app.screen.query(Static):
                    console.print(w.content if hasattr(w, "content") else w.render())
                text = console.export_text()
            await pilot.press("escape")
            await pilot.pause()
            return text, isinstance(app.screen, HelpScreen)

    text, still_open = asyncio.run(go())
    assert "GPL-3.0-or-later" in text and "p45q" in text and "github.com/pasqone/dafare" in text
    assert "things can be replaced" in text and "Data" not in text
    assert "shows all keys" not in text
    assert "dafare" in text and "Textual" in text
    assert not still_open


def test_to_trash_fallback(monkeypatch, tmp_path):
    from dafare.tui import to_trash
    import subprocess
    import shutil

    called = []

    def fake_which(cmd):
        return "/usr/bin/trash-put" if cmd == "trash-put" else None

    def fake_run(cmd, **kwargs):
        called.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(shutil, "which", fake_which)
    monkeypatch.setattr(subprocess, "run", fake_run)

    dummy = tmp_path / "test.md"
    dummy.write_text("dummy")
    assert to_trash(dummy) is True
    assert called == [["trash-put", str(dummy)]]


def test_1bit_theme_is_available_and_remembered(tmp_path):
    f = tmp_path / "todo.md"
    f.write_text("# a\n- [ ] one\n")
    from dafare.config import save_setting

    save_setting("theme", "1bit_of_p45q")

    async def run():
        app = DafareApp(f)
        async with app.run_test():
            return app.theme, "1bit_of_p45q" in usable_themes(app)

    assert asyncio.run(run()) == ("1bit_of_p45q", True)
