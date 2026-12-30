"""Self-test steps for Mail: sorting and overviews from a stored mailbox, then the real
sync, reading, replying, sending, archiving and attachments against a pretend Gmail
(mail/sample.py). Nothing is sent and no real mailbox is touched.

Part of selftest.py (which was too long to take it); uses the same check/pump/shot helpers.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Callable, List


def mail_checks(mail, window, work: str, check: Callable, pump: Callable, wait_for: Callable,
                shot: Callable, expected: List[str]) -> None:
    """Run every Mail step in order."""
    _sorting_checks(mail, window, check, pump, wait_for, shot)
    _dialog_and_drill_checks(mail, check, pump)
    _sync_checks(mail, window, work, check, pump, wait_for, shot, expected)


def _choose(mail, pump: Callable, view_id: str) -> int:
    from PySide6.QtCore import Qt

    for i in range(mail.views.count()):
        if mail.views.item(i).data(Qt.ItemDataRole.UserRole) == view_id:
            mail.views.setCurrentRow(i)
            pump(0.25)
            return mail.proxy.rowCount()
    return -1


def _sorting_checks(mail, window, check, pump, wait_for, shot) -> None:
    """Categories, overviews, search and rules over a mailbox already on disk."""
    from .apps.mail.classify import Msg

    mail.address = "selftest@example.com"
    mail._open_store()
    now = datetime.now().replace(microsecond=0)
    msgs, uid = [], 0

    def add(days_ago, name, addr, subject, **kw):
        nonlocal uid
        uid += 1
        m = Msg(uid, now - timedelta(days=days_ago), name, addr, subject, **kw)
        m.category = mail.classifier.classify(name, addr, subject)
        msgs.append(m)

    for i in range(8):
        add(5 + 30 * i, "Netflix", "info@account.netflix.com", "Your Netflix payment receipt",
            snippet="We charged £10.99 to your card", amount=10.99)
    for i in range(3):
        add(40 + 365 * i, "Ancestry", "billing@ancestry.co.uk", "Your Ancestry subscription renewal",
            snippet="Total £119.99", amount=119.99)
    for i in range(6):
        add(10 + 30 * i, "Octopus Energy", "hello@octopus.energy", "Your statement is ready",
            snippet="Your Direct Debit of £142.00 will be taken", amount=142.0, has_att=True)
    add(20, "Aviva", "docs@aviva.co.uk", "Your car insurance renewal documents", has_att=True,
        snippet="Your cover renews on 1 March 2027. Your premium will be £455.10", amount=455.10)
    add(200, "Aviva", "docs@aviva.co.uk", "Your home insurance policy schedule", has_att=True)
    add(3, "Aviva", "offers@aviva.co.uk", "Save on car insurance - get a quote", promo=True)
    add(2, "St Mary's Church", "office@stmarys.example.org", "Sunday service rota")
    add(1, "Amazon.co.uk", "auto-confirm@amazon.co.uk", "Your Amazon.co.uk order has been dispatched")
    add(1, "A Friend", "friend@gmail.com", "Lunch on Friday?")
    mail.store.upsert(msgs)
    mail._reload()
    pump(0.3)

    visible = len([m for m in msgs if not m.promo])
    check("mail: all mail (marketing hidden)", _choose(mail, pump, "all") == visible,
          f"{mail.proxy.rowCount()} rows")
    rows = _choose(mail, pump, "v:ins")
    check("mail: insurance overview", rows == 2, f"{rows} rows: {mail.summary.text()[:80]}")
    shot(window, "6_mail_insurance.png")
    rows = _choose(mail, pump, "v:subs")
    check("mail: subscriptions overview", rows == 2, f"{rows} rows")
    check("mail: yearly estimate shown", "£251.87" in mail.summary.text(), mail.summary.text()[:160])
    shot(window, "7_mail_subscriptions.png")
    check("mail: regular bills", _choose(mail, pump, "v:bills") == 1)
    check("mail: church category", _choose(mail, pump, "c:church") == 1)
    check("mail: attachments view", _choose(mail, pump, "v:att") == 8, str(mail.proxy.rowCount()))

    _choose(mail, pump, "all")
    mail.table.selectRow(0)
    pump(0.2)
    check("mail: selecting an email shows it", mail.current is not None
          and mail.reply_btn.isVisibleTo(mail), str(mail.current.subject if mail.current else None))
    mail.search.setText("ancestry renewal")
    # the search waits for typing to pause; on a busy PC that can take a moment
    wait_for(lambda: mail.proxy.rowCount() == 3, 5)
    check("mail: search", mail.proxy.rowCount() == 3, str(mail.proxy.rowCount()))
    mail.search.setText("")
    pump(0.4)

    # a user rule re-files existing email
    mail.user_rules.setdefault("sender_overrides", {})["friend@gmail.com"] = "church"
    mail._save_rules()
    pump(0.2)
    check("mail: sender rule re-files email", _choose(mail, pump, "c:church") == 2,
          str(mail.proxy.rowCount()))
    mail.hide_promos.setChecked(False)
    pump(0.3)
    check("mail: show marketing", _choose(mail, pump, "all") == len(msgs), str(mail.proxy.rowCount()))
    shot(window, "8_mail_all.png")


def _dialog_and_drill_checks(mail, check, pump) -> None:
    from .apps.mail.widgets import ConnectDialog, RulesDialog

    d1 = ConnectDialog("someone@gmail.com", 24, True, mail, name="Jo", signature="Jo\nx")
    d2 = RulesDialog("Church", {"keywords": ["flower rota"], "senders": []}, mail)
    check("mail: dialogs build", d1.months.currentData() == 24 and d1.your_name.text() == "Jo"
          and d2.result_rules() == {"keywords": ["flower rota"], "senders": []})
    d1.deleteLater()
    d2.deleteLater()

    # overview row -> the emails behind it -> back
    _choose(mail, pump, "v:subs")
    mail.table.selectRow(0)
    pump(0.1)
    mail._row_activated()
    pump(0.3)
    drilled = mail.proxy.rowCount()
    mail._back()
    pump(0.2)
    check("mail: drill into a subscription and back", drilled == 8 and mail.proxy.rowCount() == 2,
          f"{drilled} emails, then {mail.proxy.rowCount()} rows")


def _sync_checks(mail, window, work, check, pump, wait_for, shot, expected) -> None:
    """The real sync machinery (background thread and all) against a stand-in Gmail."""
    from .apps.mail import sample, smtp_client
    from .apps.mail import view as view_mod
    from .apps.mail.imap_client import INBOX, SEEN, GmailClient

    imap = sample.FakeImap(sample.sample_mailbox())
    smtp = sample.FakeSmtpLog()
    real_client, real_send = view_mod.GmailClient, smtp_client.send_message
    try:
        view_mod.GmailClient = sample.fake_client_class(imap)
        smtp_client.send_message = smtp
        mail.password = "not-a-real-password"
        mail.sync()
        ok = wait_for(lambda: not mail._busy() and 901 in mail.by_uid, 30)
        m = mail.by_uid.get(901)
        check("mail: sync downloads and files new email", ok and m is not None
              and m.category == "insurance" and m.has_att and m.amount == 312.40
              and "renews on 5 January 2027" in m.snippet and mail.by_uid[902].category == "subscriptions",
              f"{m.category if m else None}, amount {m.amount if m else None}")
        check("mail: email deleted in Gmail disappears here", 1 not in mail.by_uid,
              f"{len(mail.by_uid)} left")
        check("mail: sync leaves the screen ready", not mail.progress.isVisible()
              and mail.sync_btn.isEnabled() and "last synced" in mail.account_label.full_text(),
              mail.account_label.full_text())
        if m is None:
            return
        _client_checks(mail, window, imap, smtp, check, pump, wait_for, shot, INBOX, SEEN)
        _attachment_checks(mail, m, work, check, wait_for)
        _storage_checks(mail, check, wait_for, shot)

        # Gmail unreachable: a clear message, and the screen recovers
        view_mod.GmailClient = lambda a, p: GmailClient(a, p, host="127.0.0.1", port=9)
        wait_for(lambda: not mail._busy(), 30)        # the quiet check after sending
        expected.append("Gmail")
        mail.sync()
        wait_for(lambda: not mail._busy(), 90)
        wait_for(lambda: "Gmail" not in expected, 10)
        check("mail: connection failure is reported and recovered from",
              "Gmail" not in expected and mail.sync_btn.isEnabled() and not mail.progress.isVisible())
    finally:
        mail.password = ""              # so a later background check can't try the real Gmail
        view_mod.GmailClient, smtp_client.send_message = real_client, real_send


def _select_subject(mail, pump, subject: str) -> bool:
    for row in range(mail.proxy.rowCount()):
        if mail.proxy.index(row, 3).data() == subject:
            mail.table.selectRow(row)
            pump(0.1)
            return True
    return False


def _client_checks(mail, window, imap, smtp, check, pump, wait_for, shot, INBOX, SEEN) -> None:
    """Inbox, reading, replying, sending and archiving."""
    from .apps.mail.view_client import VIEW_INBOX, VIEW_SENT

    mail.hide_promos.setChecked(True)
    rows = _choose(mail, pump, VIEW_INBOX)
    check("mail: inbox lists what's in the Gmail inbox", rows == 3, f"{rows} rows")
    _select_subject(mail, pump, "Lunch on Friday?")
    ok = wait_for(lambda: 903 in mail.body_cache, 20)
    check("mail: an email opens by itself", ok and "Are you free" in mail.body.toPlainText(),
          mail.body.toPlainText()[:80])
    ok = wait_for(lambda: SEEN in imap.messages[903].flags, 10)
    check("mail: reading marks it read in Gmail", ok and mail.by_uid[903].seen)
    shot(window, "8b_mail_inbox.png")

    mail.reply()
    ok = wait_for(lambda: bool(mail.compose_windows), 20)
    compose = next(iter(mail.compose_windows.values()), None)
    check("mail: reply opens a new email", ok and compose is not None
          and compose.subject.text() == "Re: Lunch on Friday?" and "ann@example.org" in compose.to.text())
    if compose is not None:
        compose.body.setPlainText("Yes please!\n" + compose.body.toPlainText())
        shot(compose, "8c_mail_reply.png")
        compose.send()
        ok = wait_for(lambda: bool(smtp.sent) and not mail.sending, 20)
        check("mail: send", ok and smtp.sent[0][1]["In-Reply-To"] == "<sample-903@example.com>"
              and not mail.compose_windows and mail.drafts.count() == 0)
    check("mail: sent mail listed", _choose(mail, pump, VIEW_SENT) == 1)

    _choose(mail, pump, VIEW_INBOX)
    _select_subject(mail, pump, "Your Spotify payment receipt")
    mail.archive()
    ok = wait_for(lambda: INBOX not in imap.messages[902].labels, 20)
    check("mail: archive", ok and mail.proxy.rowCount() == 2, f"{mail.proxy.rowCount()} rows")
    mail.undo()
    ok = wait_for(lambda: INBOX in imap.messages[902].labels, 20)
    check("mail: undo archive", ok)


def _storage_checks(mail, check, wait_for, shot) -> None:
    """The Free up space window finds emails and shows how full the account is."""
    mail.open_storage()
    window = mail.storage_window
    window.find()
    ok = wait_for(lambda: window.job is None, 20)
    check("mail: free up space finds photo emails", ok and window.model.rowCount() == 1
          and "80%" in window.usage_label.text(), window.status.text())
    window.table.selectAll()
    shot(window, "8d_mail_free_up_space.png")
    window.tabs.setCurrentIndex(1)
    shot(window, "8e_mail_google_photos.png")
    window.tabs.setCurrentIndex(2)
    shot(window, "8f_mail_google_drive.png")
    window.close()


def _attachment_checks(mail, m, work, check, wait_for) -> None:
    mail._set_current(m)
    dest = os.path.join(work, "attachments")
    os.makedirs(dest)
    mail.save_attachments(dest, open_after=False)
    ok = wait_for(lambda: bool(os.listdir(dest)), 20)
    files = os.listdir(dest)
    check("mail: save attachments", ok and len(files) == 1 and files[0].endswith("Policy schedule.pdf"),
          str(files))
