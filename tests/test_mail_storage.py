"""Freeing up space: finding big and photo emails, saving what's in them, and moving them to
Gmail's Bin - against a pretend Gmail (mail/sample.py)."""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime
from email.message import EmailMessage

import pytest

from hearth.apps.mail import imap_client as I
from hearth.apps.mail import sample as S
from hearth.apps.mail import storage as T

PHOTO = b"\xff\xd8" + b"p" * 30_000
LOGO = b"\x89PNG" + b"l" * 500


def _photo_email(subject="Beach", inline=False, name="IMG_1.jpg", extra=0) -> S.FakeMessage:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = "Ann <ann@example.org>", S.ME, subject
    msg["Date"] = "Fri, 13 Nov 2020 10:00:00 +0000"
    msg.set_content("Look!")
    msg.add_attachment(PHOTO + b"x" * extra, maintype="image", subtype="jpeg", filename=name,
                       disposition="inline" if inline else "attachment")
    msg.add_attachment(LOGO, maintype="image", subtype="png", filename="logo.png",
                       disposition="inline")
    return S.FakeMessage(msg.as_bytes(), set(), [I.INBOX], True)


@pytest.fixture
def imap():
    messages = S.sample_mailbox()
    del messages[905]                        # it has a photo too; these tests bring their own
    messages[1] = _photo_email("Beach", extra=50)
    messages[2] = _photo_email("Big beach", inline=True, extra=9000)
    return S.FakeImap(messages)


@pytest.fixture
def client(imap):
    with S.fake_client_class(imap)("me@example.com", "x") as c:
        yield c


def _quiet(*_args):
    pass


def _photos(client):
    return T.scan(client, T.SEARCHES[0][2], _quiet)


# ---------------------------------------------------------------- the rules

def test_quota_is_read_from_gmails_answer(client):
    assert I.parse_quota([[b'"INBOX" ""'], [b'"" (STORAGE 10 40)']]) == (10240, 40960)
    assert I.parse_quota([[b'"INBOX" ""'], [None]]) is None
    assert I.parse_quota([b'"" (STORAGE 10 0)']) is None          # never divide by nothing
    assert T.usage_text(*client.quota()) == "12.0 GB of 15.0 GB used (80%)"


def test_no_quota_is_not_an_error(client, monkeypatch):
    def refuse(_folder):
        raise I.imaplib.IMAP4.error("no such command")
    monkeypatch.setattr(client.imap, "getquotaroot", refuse)
    assert client.quota() is None


def test_scan_finds_photo_emails_biggest_first_and_changes_nothing(client, imap):
    result = _photos(client)
    assert [i.subject for i in result.items] == ["Big beach", "Beach"] and result.is_complete
    assert result.items[0].who == "Ann" and result.items[0].size > result.items[1].size
    assert T.total_size(result.items) == sum(i.size for i in result.items)
    assert imap.readonly and not any(c[0] == "STORE" for c in imap.calls)


def test_a_failed_search_is_not_reported_as_nothing_found(client, monkeypatch):
    monkeypatch.setattr(client.imap, "uid", lambda *a: ("NO", [b"busy"]))
    with pytest.raises(I.MailError):
        _photos(client)


def test_scan_can_be_stopped(client):
    assert T.scan(client, T.SEARCHES[0][2], _quiet, lambda: True).is_complete is False


def test_phone_photos_inside_the_text_are_saved_but_logos_are_not(client, imap, tmp_path):
    raw = imap.messages[2].raw
    assert I.attachments_from_raw(raw) == []                        # as it always was
    found, saved = _photos(client), []
    result = T.save_attachments(client, found.items, "1", str(tmp_path), saved.append, _quiet)
    assert sorted(os.listdir(tmp_path)) == ["2020-11-13 IMG_1 (2).jpg", "2020-11-13 IMG_1.jpg"]
    assert result.files == 2 and saved == [2, 1] and not result.failed
    assert (tmp_path / "2020-11-13 IMG_1.jpg").read_bytes().startswith(PHOTO)


def test_an_email_that_has_gone_is_reported_and_not_marked_saved(client, imap, tmp_path):
    found, saved = _photos(client), []
    del imap.messages[2]
    result = T.save_attachments(client, found.items, "1", str(tmp_path), saved.append, _quiet)
    assert result.failed == ["Big beach"] and saved == [1]


def test_a_full_drive_stops_saving_and_leaves_no_half_photo(client, tmp_path, monkeypatch):
    found, saved = _photos(client), []

    def full(*_args):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(T.os, "replace", full)
    with pytest.raises(I.MailError, match="No space left"):
        T.save_attachments(client, found.items, "1", str(tmp_path), saved.append, _quiet)
    assert saved == [] and os.listdir(tmp_path) == []


def test_move_to_bin_goes_in_batches_and_can_stop(client, imap, monkeypatch):
    monkeypatch.setattr(T, "MOVE_STEP", 1)
    moved = []
    assert T.move_to_bin(client, [1, 2], "1", moved.append, _quiet, lambda: len(moved) == 1) == 1
    assert moved == [[1]] and set(imap.binned) == {1} and 2 in imap.messages


def test_nothing_moves_if_gmail_renumbered_the_mailbox(client, imap, tmp_path):
    with pytest.raises(I.MailError, match="rearranged"):
        T.move_to_bin(client, [1], "an older numbering", _quiet, _quiet)
    with pytest.raises(I.MailError, match="rearranged"):
        T.save_attachments(client, [], "an older numbering", str(tmp_path), _quiet, _quiet)
    assert not imap.binned


def test_google_pages_open_for_the_right_account():
    assert T.google_page(T.DRIVE, "a+b@x.com") == \
        "https://drive.google.com/drive/quota?authuser=a%2Bb%40x.com"
    assert T.google_page(T.GMAIL_BIN, "a@x.com").endswith("#trash")


# ---------------------------------------------------------------- the window

@pytest.fixture(scope="module")
def app():
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _wait(app, until, seconds=10.0):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if until():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def mail(app, imap, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from hearth.apps.mail import view as view_mod
    from hearth.core.settings import ScopedSettings, Settings
    from hearth.core.subapp import AppContext

    asked = []

    def question(*args, **_kw):
        asked.append(args[2])
        return QMessageBox.StandardButton.Yes
    monkeypatch.setattr(QMessageBox, "question", question)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]))
    monkeypatch.setattr(view_mod, "GmailClient", S.fake_client_class(imap))
    settings = ScopedSettings(Settings(tmp_path / "settings.json"), "mail")
    settings.set("address", S.ME)
    widget = view_mod.MailWidget(AppContext("mail", settings, tmp_path / "data",
                                            set_status=lambda *_: None))
    widget.password, widget.asked = "not-real", asked
    widget._check_timer.stop()
    widget.sync()
    assert _wait(app, lambda: not widget._busy() and widget.msgs)
    yield widget
    widget.shutdown()


def _found(app, mail):
    mail.open_storage()
    window = mail.storage_window
    window.find()
    assert _wait(app, lambda: window.job is None)
    return window


def test_find_save_and_move_from_the_window(app, mail, imap, tmp_path):
    window = _found(app, mail)
    assert "80%" in window.usage_label.text() and window.model.rowCount() == 2
    assert not window.bin_btn.isEnabled()                      # nothing is picked for you
    window.table.selectRow(0)
    folder = tmp_path / "photos"
    folder.mkdir()
    window.save(str(folder))
    assert _wait(app, lambda: window.job is None)
    assert window.saved == {2} and len(os.listdir(folder)) == 1
    window.table.selectAll()
    window.move_to_bin()
    assert _wait(app, lambda: window.job is None)
    assert "2 emails" in mail.asked[-1] and "from 1 email of these" in mail.asked[-1]
    assert set(imap.binned) == {1, 2} and window.items == []
    assert not {1, 2} & set(mail.by_uid) and 903 in mail.by_uid
    assert not {1, 2} & mail.store.known_uids()


def test_saying_no_moves_nothing(app, mail, imap, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    window = _found(app, mail)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    window.table.selectAll()
    window.move_to_bin()
    assert window.job is None and not imap.binned


def test_results_arrive_on_the_windows_own_thread(app, mail, monkeypatch):
    mail.open_storage()
    window, threads = mail.storage_window, []
    real = window._found
    monkeypatch.setattr(window, "_found", lambda r: (threads.append(threading.current_thread()), real(r)))
    window.find()
    assert _wait(app, lambda: bool(threads))
    assert threads == [threading.main_thread()]


def test_changing_account_drops_the_old_list(app, mail):
    window = _found(app, mail)
    mail._drop_storage_window()
    before = len(mail.by_uid)
    window.moved.emit([1])                                    # late news from the old account
    assert len(mail.by_uid) == before and mail.storage_window is None
