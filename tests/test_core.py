import os

from hearth.core import paths


def _fresh(monkeypatch, root):
    monkeypatch.delenv("HEARTH_HOME", raising=False)
    monkeypatch.setattr(paths, "_platform_root", lambda: root)
    monkeypatch.setattr(paths, "_resolved", None)


def test_old_lifetools_folder_is_carried_over(tmp_path, monkeypatch):
    old = tmp_path / "LifeTools"
    (old / "photos").mkdir(parents=True)
    (old / "settings.json").write_text('{"photos.last_root": "C:/x"}')
    _fresh(monkeypatch, tmp_path)
    d = paths.data_dir()
    assert d == tmp_path / "Hearth"
    assert (d / "settings.json").read_text() == '{"photos.last_root": "C:/x"}'
    assert (d / "photos").is_dir() and not old.exists()
    assert paths.data_dir() == d                     # remembered for the rest of the run


def test_fresh_install_and_existing_hearth(tmp_path, monkeypatch):
    _fresh(monkeypatch, tmp_path)
    assert paths.data_dir() == tmp_path / "Hearth" and (tmp_path / "Hearth").is_dir()
    (tmp_path / "LifeTools").mkdir()                 # both exist: Hearth wins, old left alone
    _fresh(monkeypatch, tmp_path)
    assert paths.data_dir() == tmp_path / "Hearth" and (tmp_path / "LifeTools").is_dir()


def test_falls_back_to_old_folder_if_rename_fails(tmp_path, monkeypatch):
    (tmp_path / "LifeTools").mkdir()
    _fresh(monkeypatch, tmp_path)

    def refuse(self, target):
        raise PermissionError("in use")

    monkeypatch.setattr(type(tmp_path), "rename", refuse)
    assert paths.data_dir() == tmp_path / "LifeTools"


def test_override(tmp_path, monkeypatch):
    monkeypatch.setenv("HEARTH_HOME", str(tmp_path / "custom"))
    assert paths.data_dir() == tmp_path / "custom" and os.path.isdir(tmp_path / "custom")
