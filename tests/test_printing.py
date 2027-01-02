"""The 3D printing tool: reading the parts library and starting Workbench."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request

import pytest

from hearth.apps.printing import parts


def make_part(folder, part_id: str, updated: str, versions) -> None:
    (folder / part_id).mkdir(parents=True)
    data = {"id": part_id, "name": part_id.title(), "updated": updated, "model": True, "versions": versions}
    (folder / part_id / "part.json").write_text(json.dumps(data), encoding="utf-8")


def test_the_library_is_read_newest_first(tmp_path):
    make_part(tmp_path, "hook", "2026-01-01T10:00:00", [{"v": 1, "prints": [], "result": ""}])
    make_part(tmp_path, "heart", "2026-02-01T10:00:00", [
        {"v": 1, "prints": [{"when": "2026-01-02T09:00:00"}], "result": "bad"},
        {"v": 2, "prints": [{"when": "2026-01-29T09:00:00"}], "result": "good"}])
    (tmp_path / "heart/picture.png").write_bytes(b"x")
    make_part(tmp_path, "broken", "2026-03-01T10:00:00", [{"v": 1}])
    (tmp_path / "notes").mkdir()
    heart, hook = parts.list_parts(tmp_path)
    assert (heart.name, heart.times_printed, heart.result) == ("Heart", 2, "good")
    assert heart.picture is not None and hook.picture is None
    assert parts.describe(heart) == "Printed twice, last on 29 Jan 2026. Came out well."
    assert parts.describe(hook) == "Not printed yet"
    assert parts.list_parts(tmp_path / "nowhere") == []


def test_a_part_that_was_only_downloaded_says_so(tmp_path):
    make_part(tmp_path, "bowl", "2026-01-01T10:00:00", [])
    bowl, = parts.list_parts(tmp_path)
    assert not bowl.is_prepared and parts.describe(bowl) == "Downloaded, not prepared yet"


def test_the_command_says_which_part():
    assert parts.workbench_command("python3")[-1].endswith("server.py")
    assert parts.workbench_command("python3", "again=heart")[-1] == "again=heart"


def test_the_bundled_workbench_starts_and_brings_its_first_parts(tmp_path):
    port = "8791"
    env = {**os.environ, "WORKBENCH_PORT": port, "WORKBENCH_HOME": str(tmp_path / "home"),
           "WORKBENCH_LOGS": str(tmp_path), "WORKBENCH_NO_WINDOW": "1"}
    running = subprocess.Popen(parts.workbench_command(sys.executable), env=env, stdout=subprocess.DEVNULL)
    try:
        page = b""
        for _ in range(50):
            try:
                page = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2).read()
                break
            except OSError:
                time.sleep(0.2)
        assert b"Workbench" in page
        found = parts.list_parts(tmp_path / "home" / "Library")
        assert [part.name for part in found if part.has_design and part.picture] == [
            "Mac mini M4 power button stand", "Celtic heart"]
    finally:
        running.kill()
        running.wait()


def test_nothing_personal_is_bundled():
    bundled = [path.name for path in parts.SERVER.parent.rglob("*")]
    assert "printer.jpg" not in bundled
    assert not [name for name in bundled if name.endswith("log.txt")]


def test_the_screen_shows_a_card_for_each_part(tmp_path, monkeypatch):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    from hearth.apps.printing.view import PrintingWidget
    from hearth.core.settings import Settings
    from hearth.core.subapp import AppContext

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    make_part(tmp_path / "lib", "hook", "2026-01-01T10:00:00", [{"v": 1, "prints": []}])
    monkeypatch.setattr(parts, "library_dir", lambda: tmp_path / "lib")
    opened = []
    monkeypatch.setattr(parts, "start_workbench", lambda exe, logs, where="": opened.append(where))
    widget = PrintingWidget(AppContext("printing", Settings(tmp_path / "s.json").scoped("printing"), tmp_path))
    widget.refresh()
    widget.job.wait()
    app.processEvents()
    assert widget.flow.count() == 1 and widget.job is None
    buttons = {button.text(): button for button in widget.cards.findChildren(QtWidgets.QPushButton)}
    buttons["Print again"].click()
    buttons["Open"].click()
    widget.open_button.click()
    assert opened == ["again=hook", "part=hook", ""]
    make_part(tmp_path / "lib", "heart", "2026-02-01T10:00:00", [{"v": 1, "prints": []}])
    make_part(tmp_path / "lib", "bowl", "2026-03-01T10:00:00", [])
    widget.refresh()                    # reading it again finds the new ones
    widget.job.wait()
    app.processEvents()
    assert [part.id for part in widget.shown] == ["bowl", "heart", "hook"] and widget.flow.count() == 3
    buttons = {button.text(): button for button in widget.cards.findChildren(QtWidgets.QPushButton)}
    buttons["Get ready to print"].click()
    assert opened[-1] == "part=bowl"
    searched = []
    monkeypatch.setattr(parts, "start_find_window", lambda exe, words="": searched.append(words))
    widget.find_words.setText(" cable clip ")
    widget.find_button.click()
    assert searched == ["cable clip"]
    widget.stop()
