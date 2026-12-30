"""Mail as an email client: reading, writing, replying, forwarding, drafts, sending,
archiving, the Bin, read marks and stars - against a pretend Gmail (mail/sample.py)."""
from __future__ import annotations

import os
import sqlite3
import time
from datetime import datetime
from email.message import EmailMessage

import pytest

from hearth.apps.mail import compose as C
from hearth.apps.mail import imap_client as I
from hearth.apps.mail import sample as S
from hearth.apps.mail import smtp_client
from hearth.apps.mail.classify import Classifier
from hearth.apps.mail.drafts import DraftStore
from hearth.apps.mail.reading import parse_original, readable, text_to_html
from hearth.apps.mail.store import MailStore
from hearth.apps.mail.sync import run_sync


def _original(**headers) -> bytes:
    msg = EmailMessage()
    msg["From"] = headers.get("frm", "Ann Smith <ann@example.org>")
    msg["To"] = headers.get("to", "me@gmail.com, Bob <bob@example.net>")
    if headers.get("cc"):
        msg["Cc"] = headers["cc"]
    if headers.get("reply_to"):
        msg["Reply-To"] = headers["reply_to"]
    msg["Subject"] = headers.get("subject", "Re: Lunch?")
    msg["Date"] = "Fri, 13 Nov 2026 10:00:00 +0000"
    msg["Message-ID"] = "<a1@example.org>"
    msg["References"] = "<a0@example.org>"
    msg.set_content("See you at 1?\n\nAnn\n")
    msg.add_attachment(b"menu", maintype="text", subtype="plain", filename="menu.txt")
    return msg.as_bytes()


# ---------------------------------------------------------------- replies and forwards

def test_reply_goes_to_the_sender_and_keeps_the_conversation():
    draft = C.reply_draft(parse_original(_original()), "ME@gmail.com", signature="Jo")
    assert draft.to == "Ann Smith <ann@example.org>" and draft.cc == ""
    assert draft.subject == "Re: Lunch?"                         # no "Re: Re:"
    assert draft.in_reply_to == "<a1@example.org>"
    assert draft.references == "<a0@example.org> <a1@example.org>"
    assert "-- \nJo" in draft.body and "> See you at 1?" in draft.body
    assert draft.body.index("Jo") < draft.body.index("wrote:")    # signature above the quote


def test_reply_all_leaves_you_out_and_honours_reply_to():
    raw = _original(cc="Carol <carol@example.com>, me@gmail.com", reply_to="lists@example.org")
    to, cc = C.reply_recipients(parse_original(raw), "me@gmail.com", reply_all=True)
    assert to == "lists@example.org"
    assert cc == "Carol <carol@example.com>, Bob <bob@example.net>"


def test_reply_to_your_own_email_goes_to_the_same_people():
    raw = _original(frm="Me <me@gmail.com>", to="Ann <ann@example.org>")
    to, cc = C.reply_recipients(parse_original(raw), "me@gmail.com", reply_all=False)
    assert to == "Ann <ann@example.org>" and cc == ""


def test_forward_carries_the_details_and_attachments():
    original = parse_original(_original())
    assert original.attachments == [("menu.txt", b"menu")]
    draft = C.forward_draft(original, ["/x/menu.txt"])
    assert draft.subject == "Fwd: Re: Lunch?" and draft.to == ""
    assert "Forwarded message" in draft.body and "From: Ann Smith <ann@example.org>" in draft.body
    assert "See you at 1?" in draft.body and draft.attachments == ["/x/menu.txt"]
    assert C.forward_subject("FW: Photos") == "Fwd: Photos"


def test_subjects_quote_and_signature():
    assert C.reply_subject("Tea") == "Re: Tea" and C.reply_subject("Re: Tea") == "Re: Tea"
    assert C.quote("a\n\nb") == "> a\n>\n> b"
    assert C.with_signature("Hi", "") == "Hi"
    assert C.with_signature("Hi", "Jo\n") == "Hi\n\n-- \nJo"


# ---------------------------------------------------------------- checking and building

def test_addresses_are_checked():
    good, bad = C.check_addresses('Ann <ann@example.org>; bob@example.net\n"Smith, Jo" <jo@x.co.uk>, fred')
    assert good == ["Ann <ann@example.org>", "bob@example.net", '"Smith, Jo" <jo@x.co.uk>']
    assert bad == ["fred"]
    assert C.is_valid_address("a.b+c@mail.example.co.uk") and not C.is_valid_address("a@b")


def test_problems_say_what_to_fix(tmp_path):
    assert C.problems(C.Draft()) == ["Who is it to? Type an email address in To."]
    big = tmp_path / "big.bin"
    with open(big, "wb") as f:
        f.truncate(C.MAX_ATTACHMENTS_BYTES + 1)
    found = C.problems(C.Draft(to="ann@example.org, nonsense", attachments=[str(big), "/gone.pdf"]))
    assert any("nonsense" in p for p in found)
    assert any("gone.pdf" in p for p in found)
    assert any("25 MB" in p for p in found)
    assert C.problems(C.Draft(bcc="ann@example.org")) == []      # Bcc alone is enough


def test_build_message(tmp_path):
    photo = tmp_path / "beach.jpg"
    photo.write_bytes(b"\xff\xd8 not really a jpeg")
    draft = C.Draft(to="Ann <ann@example.org>", cc="bob@example.net", bcc="secret@example.com",
                    subject="Photos", body="Here you go £5", attachments=[str(photo)],
                    in_reply_to="<a1@example.org>")
    msg = C.build_message(draft, "me@gmail.com", "Jo Bloggs", now=datetime(2026, 12, 1, 9, 0))
    assert msg["From"] == "Jo Bloggs <me@gmail.com>" and msg["To"] == "Ann <ann@example.org>"
    assert msg["Cc"] == "bob@example.net" and msg["Bcc"] is None      # Bcc never shows
    assert msg["In-Reply-To"] == "<a1@example.org>" and msg["Message-ID"].endswith("@gmail.com>")
    assert msg.get_body(("plain",)).get_content().strip() == "Here you go £5"
    parts = [p.get_filename() for p in msg.iter_attachments()]
    assert parts == ["beach.jpg"]
    assert C.bcc_addresses(draft) == ["secret@example.com"]
    with pytest.raises(C.ComposeError):
        C.build_message(C.Draft(to="nobody"), "me@gmail.com")


def test_contacts_most_used_first():
    people = [("Ann", "ann@x.com"), ("", "ANN@x.com"), ("Bob", "bob@y.com"),
              ("", "no-reply@shop.com"), ("Junk", "not an address")]
    assert C.contacts(people) == ["Ann <ann@x.com>", "Bob <bob@y.com>"]


# ---------------------------------------------------------------- drafts on disk

def test_drafts_are_saved_listed_and_deleted(tmp_path):
    store = DraftStore(tmp_path / "drafts")
    first = C.Draft(to="ann@x.com", subject="One")
    store.save(first)
    time.sleep(1.05)                                   # 'updated' is kept to the second
    second = C.Draft(subject="Two", attachments=["/a.pdf"])
    store.save(second)
    copies = store.files_dir(second.id)
    (copies / "forwarded.pdf").write_bytes(b"x")
    (tmp_path / "drafts" / "broken.json").write_text("{ not json", encoding="utf-8")
    assert [d.subject for d in store.all()] == ["Two", "One"]
    assert store.load(first.id).to == "ann@x.com"
    store.delete(second.id)
    assert not copies.exists() and [d.subject for d in store.all()] == ["One"]
    assert C.Draft.from_dict({"subject": "x", "added_later": 1}).subject == "x"


# ---------------------------------------------------------------- reading

def test_readable_text_and_attachment_names():
    text, names = readable(_original())
    assert "See you at 1?" in text and names == ["menu.txt"]
    picture_only = EmailMessage()
    picture_only.add_attachment(b"x", maintype="image", subtype="png", filename="a.png")
    assert "no text" in readable(picture_only.as_bytes())[0]


def test_text_to_html_makes_links_and_escapes():
    html = text_to_html("Go to https://example.org/a?b=1. Or www.bbc.co.uk, mail ann@x.com <b>")
    assert '<a href="https://example.org/a?b=1">https://example.org/a?b=1</a>.' in html
    assert '<a href="https://www.bbc.co.uk">' in html and '<a href="mailto:ann@x.com">' in html
    assert "&lt;b&gt;" in html and "<b>" not in html


# ---------------------------------------------------------------- Gmail state

def test_flags_and_labels_are_read():
    data = [b'1 (X-GM-LABELS (\\Inbox "Family stuff") UID 9 FLAGS (\\Seen \\Flagged))',
            (b'2 (X-GM-LABELS (\\Sent {6}', b'Caf\xc3\xa9!'), b') UID 10 FLAGS ())']
    states = I.parse_flag_items(data)
    assert states[9] == (True, True, ("\\Inbox", "Family stuff"))
    assert states[10] == (False, False, ("\\Sent", "Café!"))
    assert I.parse_flags(b"1 (UID 3)") is None


def test_old_mail_file_is_upgraded(tmp_path):
    path = tmp_path / "old.sqlite"
    db = sqlite3.connect(path)
    db.executescript("CREATE TABLE messages(uid INTEGER PRIMARY KEY, date TEXT, from_name TEXT, "
                     "from_email TEXT, subject TEXT, msgid TEXT, thrid TEXT, size INTEGER, "
                     "has_att INTEGER DEFAULT 0, promo INTEGER DEFAULT 0, social INTEGER DEFAULT 0, "
                     "category TEXT DEFAULT 'other', snippet TEXT DEFAULT '', amount REAL, "
                     "unsub INTEGER DEFAULT 0, previewed INTEGER DEFAULT 0);"
                     "INSERT INTO messages(uid, date, subject) VALUES (1, '2026-01-02T10:00:00', 'Hi');")
    db.commit()
    db.close()
    store = MailStore(path)
    msg = store.all()[0]
    assert msg.subject == "Hi" and msg.seen and not msg.starred and msg.labels == ()
    store.close()


def test_store_keeps_state_and_opened_emails(tmp_path):
    store = MailStore(tmp_path / "m.sqlite")
    client = S.fake_client_class(S.FakeImap(S.sample_mailbox()))("me@example.com", "pw")
    client.connect()
    run_sync(client, Classifier(), set(), 24, "", on_messages=store.upsert,
             on_previews=store.set_previews, on_progress=lambda *a: None)
    msgs = {m.uid: m for m in store.all()}
    assert not msgs[903].seen and msgs[903].is_in_inbox and msgs[902].starred
    assert msgs[905].is_sent and msgs[905].to_text == "Ann Smith"
    assert msgs[904].labels == () and not msgs[904].is_in_inbox      # archived
    store.set_seen([903], True)
    store.set_starred([903], True)
    store.set_labels({903: ()})
    store.save_body(903, "Hello", ["a.pdf"])
    again = {m.uid: m for m in store.all()}[903]
    assert again.seen and again.starred and again.labels == ()
    assert store.body(903) == ("Hello", ["a.pdf"]) and store.body(1) is None
    store.forget([903])
    assert 903 not in store.known_uids() and store.body(903) is None
    store.close()


def test_sync_catches_up_with_changes_made_elsewhere(tmp_path):
    imap = S.FakeImap(S.sample_mailbox())
    client = S.fake_client_class(imap)("me@example.com", "pw")
    client.connect()
    store = MailStore(tmp_path / "m.sqlite")
    run_sync(client, Classifier(), set(), 24, "", on_messages=store.upsert,
             on_previews=store.set_previews, on_progress=lambda *a: None)
    imap.messages[903].flags.add(I.SEEN)              # read on the phone
    imap.messages[901].labels.remove(I.INBOX)          # archived in Gmail
    summary = run_sync(client, Classifier(), store.known_uids(), 24, "1",
                       on_messages=store.upsert, on_previews=store.set_previews,
                       on_progress=lambda *a: None, refresh_flags=store.newest_uids(10),
                       on_flags=store.set_flags)
    msgs = {m.uid: m for m in store.all()}
    assert summary["new"] == 0 and summary["flags"] == 5
    assert msgs[903].seen and not msgs[901].is_in_inbox


def test_changes_only_after_allow_changes():
    imap = S.FakeImap(S.sample_mailbox())
    client = S.fake_client_class(imap)("me@example.com", "pw")
    client.connect()
    with pytest.raises(I.MailError):
        client.set_flag([903], I.SEEN, True)          # read-only until asked
    client.allow_changes()
    client.set_flag([903], I.SEEN, True)
    client.set_label([901], I.INBOX, False)
    client.set_label([902], I.TRASH, True)
    assert I.SEEN in imap.messages[903].flags and I.INBOX not in imap.messages[901].labels
    assert 902 in imap.binned and 902 not in imap.messages


# ---------------------------------------------------------------- sending

class _FakeServer:
    instances: list = []

    def __init__(self, host, port, timeout=None, context=None, refuse=False, bad_password=False):
        if refuse:
            raise OSError("blocked")
        self.port, self.bad_password, self.sent = port, bad_password, []
        _FakeServer.instances.append(self)

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        import smtplib
        if self.bad_password:
            raise smtplib.SMTPAuthenticationError(535, b"bad")
        self.user = user

    def send_message(self, message, to_addrs=None):
        self.sent.append((message, to_addrs))

    def quit(self):
        pass


def test_send_message(monkeypatch):
    _FakeServer.instances.clear()
    monkeypatch.setattr(smtp_client.smtplib, "SMTP_SSL", lambda *a, **k: _FakeServer(*a, refuse=True))
    monkeypatch.setattr(smtp_client.smtplib, "SMTP", lambda *a, **k: _FakeServer(*a))
    msg = C.build_message(C.Draft(to="Ann <ann@x.com>", cc="bob@y.com", bcc="c@z.com",
                                  subject="Hi", body="Hello"), "me@gmail.com")
    smtp_client.send_message("me@gmail.com", "abcd efgh", msg, ["c@z.com"])
    server = _FakeServer.instances[-1]
    assert server.port == smtp_client.STARTTLS_PORT          # 465 blocked: 587 tried
    assert server.sent[0][1] == ["ann@x.com", "bob@y.com", "c@z.com"]


def test_send_failures_are_explained(monkeypatch):
    monkeypatch.setattr(smtp_client.smtplib, "SMTP_SSL", lambda *a, **k: _FakeServer(*a, bad_password=True))
    msg = C.build_message(C.Draft(to="ann@x.com"), "me@gmail.com")
    with pytest.raises(I.MailError, match="app password"):
        smtp_client.send_message("me@gmail.com", "x", msg)
    monkeypatch.setattr(smtp_client.smtplib, "SMTP_SSL", lambda *a, **k: _FakeServer(*a, refuse=True))
    monkeypatch.setattr(smtp_client.smtplib, "SMTP", lambda *a, **k: _FakeServer(*a, refuse=True))
    with pytest.raises(I.MailError, match="internet"):
        smtp_client.send_message("me@gmail.com", "x", msg)


# ---------------------------------------------------------------- the Mail screen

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
def mail(app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from hearth.apps.mail import view as view_mod
    from hearth.core.settings import ScopedSettings, Settings
    from hearth.core.subapp import AppContext

    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: told.append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: told.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    imap = S.FakeImap(S.sample_mailbox())
    monkeypatch.setattr(view_mod, "GmailClient", S.fake_client_class(imap))
    smtp = S.FakeSmtpLog()
    monkeypatch.setattr(smtp_client, "send_message", smtp)
    settings = ScopedSettings(Settings(tmp_path / "settings.json"), "mail")
    settings.set("address", S.ME)
    settings.set("your_name", "Jo Bloggs")
    settings.set("signature", "Jo")
    status = []
    widget = view_mod.MailWidget(AppContext("mail", settings, tmp_path / "data", set_status=status.append))
    widget.password = "not-real"
    widget.told, widget.status, widget.imap, widget.smtp = told, status, imap, smtp
    widget._check_timer.stop()
    widget.sync()
    assert _wait(app, lambda: not widget._busy() and widget.msgs)
    yield widget
    widget.shutdown()


def _select(mail, subject):
    for row in range(mail.proxy.rowCount()):
        if mail.proxy.index(row, 3).data() == subject:
            mail.table.selectRow(row)
            return True
    return False


def test_inbox_starred_and_sent(app, mail):
    from hearth.apps.mail.view_client import VIEW_INBOX, VIEW_SENT, VIEW_STARRED

    assert mail.view_id == VIEW_INBOX
    assert mail.views.item(0).text().endswith("(1 unread)")
    assert sorted(m.uid for m in mail.client_messages(VIEW_INBOX)) == [901, 902, 903]
    assert [m.uid for m in mail.client_messages(VIEW_STARRED)] == [902]
    assert [m.uid for m in mail.client_messages(VIEW_SENT)] == [905]
    unread_row = next(r for r in range(mail.model.rowCount()) if mail.model.payload(r).uid == 903)
    assert mail.model.bold[unread_row]
    insurance = mail._received()
    assert 905 not in {m.uid for m in insurance}          # your own email isn't filed


def test_reading_downloads_and_marks_read(app, mail):
    assert _select(mail, "Lunch on Friday?")
    assert _wait(app, lambda: 903 in mail.body_cache)
    assert "Are you free" in mail.body.toPlainText()
    assert "example.org/cafe" in mail.body.toHtml() and "<a href" in mail.body.toHtml()
    assert _wait(app, lambda: I.SEEN in mail.imap.messages[903].flags, 5)    # read after a moment
    assert mail.by_uid[903].seen and mail.store.body(903) is not None      # kept for next time


def test_reply_and_send(app, mail):
    _select(mail, "Lunch on Friday?")
    mail.reply(reply_all=True)
    assert _wait(app, lambda: bool(mail.compose_windows))
    window = next(iter(mail.compose_windows.values()))
    assert window.to.text() == "Ann Smith <ann@example.org>"
    assert window.cc.text() == "Bob <bob@example.net>" and window.cc.isVisibleTo(window)
    window.body.setPlainText("Yes please!\n" + window.body.toPlainText())
    window.send()
    assert _wait(app, lambda: mail.smtp.sent and not mail.sending)
    _address, message, _bcc = mail.smtp.sent[0]
    assert message["From"] == "Jo Bloggs <me@example.com>"
    assert message["In-Reply-To"] == "<sample-903@example.com>"
    assert "Yes please!" in message.get_content() and "> Are you free" in message.get_content()
    assert not mail.compose_windows and mail.drafts.count() == 0


def test_forward_brings_the_attachment(app, mail):
    _select(mail, "Your home insurance policy documents")
    mail.forward()
    assert _wait(app, lambda: bool(mail.compose_windows))
    window = next(iter(mail.compose_windows.values()))
    assert window.subject.text() == "Fwd: Your home insurance policy documents"
    assert [os.path.basename(p) for p in window.draft.attachments] == ["Policy schedule.pdf"]
    window.discard()
    assert mail.drafts.count() == 0


def test_send_failure_keeps_the_draft(app, mail):
    mail.smtp.fail_with = "No internet."
    mail.new_email(to="zed@example.com")
    window = next(iter(mail.compose_windows.values()))
    window.subject.setText("Hello")
    window.send()
    assert _wait(app, lambda: not mail.sending)
    assert mail.told[-1] == "No internet." and window.send_btn.isEnabled()
    assert mail.drafts.load(window.draft.id).subject == "Hello"
    window.close()
    assert mail.drafts.count() == 1
    assert mail.views.item(3).text().endswith("(1)")         # Drafts (1)


def test_drafts_saved_on_close_and_opened_again(app, mail):
    from hearth.apps.mail.view_client import VIEW_DRAFTS

    mail.new_email()
    window = next(iter(mail.compose_windows.values()))
    window.to.setText("ann@example.org")
    window.subject.setText("Party")
    window.close()
    mail.view_id = VIEW_DRAFTS
    mail._show_view()
    assert mail.proxy.rowCount() == 1
    mail.table.selectRow(0)
    mail._row_activated()
    reopened = next(iter(mail.compose_windows.values()))
    assert reopened.subject.text() == "Party" and reopened.to.text() == "ann@example.org"
    reopened.is_done = True
    reopened.close()
    mail.new_email()
    empty = next(iter(mail.compose_windows.values()))
    empty.close()                       # a new email holding only the signature isn't kept
    assert mail.drafts.count() == 1


def test_archive_undo_and_bin(app, mail):
    _select(mail, "Your Spotify payment receipt")
    mail.archive()
    assert _wait(app, lambda: I.INBOX not in mail.imap.messages[902].labels)
    assert 902 not in {m.uid for m in mail.client_messages("inbox")}
    mail.undo()
    assert _wait(app, lambda: I.INBOX in mail.imap.messages[902].labels)
    _select(mail, "Your Spotify payment receipt")
    mail.toggle_star()
    assert _wait(app, lambda: I.FLAGGED not in mail.imap.messages[902].flags)
    mail.move_to_bin()
    assert _wait(app, lambda: 902 in mail.imap.binned)
    assert 902 not in mail.by_uid and 902 not in mail.store.known_uids()


def test_keys_work_in_the_list(app, mail):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    _select(mail, "Lunch on Friday?")
    event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_U, Qt.KeyboardModifier.NoModifier, "u")
    assert mail.eventFilter(mail.table, event)
    assert _wait(app, lambda: I.SEEN in mail.imap.messages[903].flags)
    event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_E, Qt.KeyboardModifier.NoModifier, "e")
    mail.eventFilter(mail.table, event)
    assert _wait(app, lambda: I.INBOX not in mail.imap.messages[903].labels)


def test_mailto_link_starts_an_email(app, mail):
    from PySide6.QtCore import QUrl

    mail._link_clicked(QUrl("mailto:ann@example.org"))
    window = next(iter(mail.compose_windows.values()))
    assert window.to.text() == "ann@example.org" and "-- \nJo" in window.body.toPlainText()
    window.is_done = True
    window.close()


def test_background_check_has_no_pop_ups(app, mail, monkeypatch):
    from hearth.apps.mail import view as view_mod

    monkeypatch.setattr(view_mod, "GmailClient",
                        lambda a, p: I.GmailClient(a, p, host="127.0.0.1", port=9))
    before = len(mail.told)
    mail._check_for_mail()
    assert _wait(app, lambda: not mail._busy() and mail.sync_btn.isEnabled(), 60)
    assert len(mail.told) == before and mail.sync_btn.isEnabled()


def test_no_checking_once_hearth_is_closing(app, mail):
    mail.shutdown_client()
    mail._check_for_mail()                    # a timer set before closing fires late
    assert not mail._busy() and mail.mailbox is None
