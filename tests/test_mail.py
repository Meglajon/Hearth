from datetime import date, datetime, timedelta
from email.message import EmailMessage

import pytest

from hearth.apps.mail import classify as C
from hearth.apps.mail import imap_client as I
from hearth.apps.mail.classify import Classifier, Msg
from hearth.apps.mail.rules import empty_user_rules, load_user_rules, save_user_rules
from hearth.apps.mail.store import MailStore
from hearth.apps.mail.sync import run_sync


# ------------------------------------------------------------------ classifier

@pytest.mark.parametrize("name,addr,subject,expected", [
    ("Aviva", "noreply@email.aviva.co.uk", "Your car insurance policy documents", "insurance"),
    ("Admiral", "documents@admiral.com", "Your renewal invitation", "insurance"),
    ("Netflix", "info@account.netflix.com", "Your membership has been renewed", "subscriptions"),
    ("Spotify", "no-reply@spotify.com", "Your receipt from Spotify", "subscriptions"),
    ("Amazon.co.uk", "auto-confirm@amazon.co.uk", "Your Amazon.co.uk order of 2 items", "shopping"),
    ("Amazon Prime", "prime@amazon.co.uk", "Your Prime membership is renewing soon", "subscriptions"),
    ("Octopus Energy", "hello@octopus.energy", "Your statement is ready", "bills"),
    ("Anglian Water", "noreply@anglianwater.co.uk", "Your water bill", "bills"),
    ("St Mary's Church Office", "office@stmarys-haverhill.org.uk", "Sunday service rota", "church"),
    ("Jane Smith", "jane.smith@gmail.com", "PCC agenda for Tuesday", "church"),
    ("Samuel Ward Academy", "office@samuelward.co.uk", "Year 9 parents' evening", "school"),
    ("DVLA", "no-reply@dvla.gov.uk", "Vehicle tax reminder", "vehicle"),
    ("HMRC", "no.reply@advice.hmrc.gov.uk", "Your Self Assessment tax return", "government"),
    ("Trainline", "auto-confirm@info.thetrainline.com", "Your booking confirmation", "travel"),
    ("Monzo", "hello@monzo.com", "Your bank statement", "money"),
    ("Claudia Stafford", "claudia.stafford@gmail.com", "Lunch on Friday?", "other"),
    ("Some Shop", "news@someshop.com", "We've updated our privacy policy", "other"),
    ("Honest Burgers", "hello@honestburgers.co.uk", "New menu", "other"),
])
def test_classify(name, addr, subject, expected):
    assert Classifier().classify(name, addr, subject) == expected


def test_user_rules_override_and_extend(tmp_path):
    rules = empty_user_rules()
    rules["sender_overrides"]["jane.smith@gmail.com"] = "church"
    rules["sender_overrides"]["@honestburgers.co.uk"] = "eating-out"
    rules["custom_categories"].append({"id": "eating-out", "name": "Eating out", "icon": "🍔",
                                       "senders": [], "keywords": ["table booking"]})
    rules["extra"]["church"] = {"keywords": ["flower rota"], "senders": []}
    path = tmp_path / "rules.json"
    save_user_rules(path, rules)
    c = Classifier(load_user_rules(path))
    assert c.classify("Jane", "Jane.Smith@gmail.com", "hello") == "church"
    assert c.classify("Honest", "hello@mail.honestburgers.co.uk", "New menu") == "eating-out"
    assert c.classify("X", "x@y.com", "Your table booking") == "eating-out"
    assert c.classify("X", "x@y.com", "Flower rota for May") == "church"
    assert c.names["eating-out"] == "Eating out"
    assert load_user_rules(tmp_path / "missing.json") == empty_user_rules()


def test_sender_helpers():
    assert C.sender_domain("billing@mail.octopus.energy") == "octopus.energy"
    assert C.sender_domain("x@email.aviva.co.uk") == "aviva.co.uk"
    m = Msg(1, datetime(2026, 1, 1), "Jane", "jane@gmail.com")
    assert C.sender_key(m) == "jane@gmail.com"
    msgs = [Msg(i, datetime(2026, 1, 1), "The Netflix Team", "info@netflix.com") for i in range(3)]
    assert C.pretty_sender(msgs) == "Netflix"
    assert C.pretty_sender([Msg(1, datetime(2026, 1, 1), "", "x@octopus.energy")]) == "Octopus"
    assert C.pretty_sender([Msg(1, datetime(2026, 1, 1), "Aviva UK", "x@aviva.co.uk")]) == "Aviva"


# ------------------------------------------------------------------ facts

@pytest.mark.parametrize("text,expected", [
    ("Your payment of £9.99 has been taken", 9.99),
    ("Was £20. Total: £15.49 for this month", 15.49),
    ("Annual premium £1,234.56 due", 1234.56),
    ("Amount: GBP 42.00", 42.0),
    ("Save £5 today! You were charged £12", 12.0),
    ("No money here", None),
    ("", None),
])
def test_extract_amount(text, expected):
    assert C.extract_amount(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("Your policy renews on 12th March 2027.", date(2027, 3, 12)),
    ("Renewal date: 03/04/2027", date(2027, 4, 3)),
    ("Your cover expires 1 Sept 2026 unless you renew", date(2026, 9, 1)),
    ("Sent on 1 January 2026. Thanks for your order.", None),
    ("nothing", None),
])
def test_extract_renewal_date(text, expected):
    assert C.extract_renewal_date(text) == expected


def _m(uid, when, name, addr, subject, **kw):
    m = Msg(uid, when, name, addr, subject, **kw)
    m.category = Classifier().classify(name, addr, subject)
    return m


def test_insurance_overview():
    msgs = [
        _m(1, datetime(2025, 3, 1), "Aviva", "docs@aviva.co.uk", "Your car insurance policy documents",
           has_att=True, snippet="Your policy renews on 1 March 2026. Premium £412.80"),
        _m(2, datetime(2026, 2, 5), "Aviva", "docs@aviva.co.uk", "Your car insurance renewal documents",
           has_att=True, snippet="Your cover renews on 1 March 2027. Your premium will be £455.10"),
        _m(3, datetime(2026, 2, 20), "Aviva", "offers@aviva.co.uk", "Save on car insurance - get a quote",
           promo=True),
        _m(4, datetime(2026, 6, 1), "Aviva", "docs@aviva.co.uk", "Your home insurance schedule", has_att=True),
        _m(5, datetime(2026, 5, 1), "Compare The Market", "x@comparethemarket.com",
           "Your car insurance quote is ready"),
        _m(6, datetime(2026, 5, 2), "Netflix", "info@netflix.com", "Your membership"),
    ]
    rows = C.insurance_overview(msgs)
    assert [(r.provider, r.kind) for r in rows] == [("Aviva", "Home"), ("Aviva", "Car")]
    car = rows[1]
    assert car.latest_doc.uid == 2 and car.renewal == date(2027, 3, 1) and car.amount == 455.10
    assert car.count == 3


def test_subscriptions_overview_and_totals():
    today = date(2026, 11, 13)
    msgs = []
    uid = 0
    for i in range(6):                                   # Netflix monthly, current
        uid += 1
        msgs.append(_m(uid, datetime(2026, 6, 10) + timedelta(days=30 * i), "Netflix",
                       "info@account.netflix.com", "Your Netflix payment receipt",
                       snippet="We charged £10.99 to your card"))
    for y in (2024, 2025, 2026):                         # Ancestry yearly
        uid += 1
        msgs.append(_m(uid, datetime(y, 9, 1), "Ancestry", "billing@ancestry.co.uk",
                       "Your Ancestry subscription renewal", snippet="Total £119.99"))
    for i in range(4):                                   # Disney+ stopped in spring
        uid += 1
        msgs.append(_m(uid, datetime(2026, 1, 5) + timedelta(days=30 * i), "Disney+",
                       "disneyplus@mail.disneyplus.com", "Your Disney+ subscription payment",
                       snippet="Amount £4.99"))
    for i in range(5):                                   # unknown gym: found by its pattern
        uid += 1
        msgs.append(_m(uid, datetime(2026, 6, 1) + timedelta(days=31 * i), "Haverhill Leisure",
                       "accounts@haverhill-leisure.example", "Your monthly payment receipt",
                       snippet="Payment of £32.00 received"))
    uid += 1
    msgs.append(_m(uid, datetime(2026, 11, 1), "Netflix", "info@mailer.netflix.com",
                   "New on Netflix this week", promo=True))
    for i in range(5):                                   # shopping receipts are not subscriptions
        uid += 1
        msgs.append(_m(uid, datetime(2026, 6, 1) + timedelta(days=30 * i), "Amazon.co.uk",
                       "auto-confirm@amazon.co.uk", "Your Amazon.co.uk order confirmation"))

    rows = C.recurring_overview(msgs, today=today)
    by = {r.name: r for r in rows}
    assert set(by) == {"Netflix", "Ancestry", "Disney+", "Haverhill Leisure"}
    assert by["Netflix"].frequency == "Monthly" and by["Netflix"].status == "Active"
    assert by["Netflix"].amount == 10.99 and by["Netflix"].count == 6
    assert by["Netflix"].next_due == date(2026, 12, 7)
    assert by["Ancestry"].frequency == "Yearly" and by["Ancestry"].status == "Active"
    assert by["Ancestry"].next_due == date(2027, 9, 1)
    assert by["Disney+"].status in ("Possibly lapsed", "Lapsed?")
    assert by["Haverhill Leisure"].known_service is False
    assert by["Haverhill Leisure"].yearly_cost == pytest.approx(384.0)
    assert rows[0].status == "Active"
    total, counted, skipped = C.yearly_total(rows)
    assert total == pytest.approx(10.99 * 12 + 119.99 + 384.0) and counted == 3 and skipped == 0
    assert "Haverhill Leisure" not in {r.name for r in C.recurring_overview(msgs, today=today, discover=False)}


def test_search():
    msgs = [Msg(1, datetime(2026, 1, 1), "Aviva", "a@aviva.co.uk", "Car policy", snippet="reg AB12 CDE"),
            Msg(2, datetime(2026, 1, 2), "Bob", "bob@x.com", "Hello")]
    assert [m.uid for m in C.search(msgs, "aviva ab12")] == [1]
    assert len(C.search(msgs, "")) == 2


# ------------------------------------------------------------------ IMAP parsing

def _headers(frm, subject, when="Fri, 13 Nov 2026 10:00:00 +0000", msgid="<abc@x>", extra=""):
    return (f"From: {frm}\r\nSubject: {subject}\r\nDate: {when}\r\nMessage-ID: {msgid}\r\n{extra}\r\n"
            ).encode()


def test_parse_fetch_response():
    data = [
        (b'1 (X-GM-THRID 1849 UID 101 RFC822.SIZE 5120 INTERNALDATE "13-Nov-2026 10:00:01 +0000" '
         b'BODY[HEADER.FIELDS (FROM TO SUBJECT DATE MESSAGE-ID LIST-UNSUBSCRIBE)] {120}',
         _headers('"Aviva" <docs@aviva.co.uk>', "=?utf-8?q?Your_policy_=C2=A3412?=",
                  extra="List-Unsubscribe: <mailto:u@x>\r\n")),
        b")",
        (b'2 (BODY[HEADER.FIELDS (FROM TO SUBJECT DATE MESSAGE-ID LIST-UNSUBSCRIBE)] {80}',
         _headers("bob@example.com", "No date header", when="not a date")),
        b' UID 102 RFC822.SIZE 10 INTERNALDATE "01-Jul-2026 09:30:00 +0100")',
        b"garbage with no tuple before it would be ignored",
    ]
    groups = I.group_fetch_response(data)
    assert len(groups) == 2
    a = I.parse_header_item(*groups[0])
    assert a["uid"] == 101 and a["thrid"] == "1849" and a["size"] == 5120
    assert a["from_name"] == "Aviva" and a["from_email"] == "docs@aviva.co.uk"
    assert a["subject"] == "Your policy £412" and a["msgid"] == "abc@x" and a["unsub"] is True
    b = I.parse_header_item(*groups[1])
    assert b["uid"] == 102 and b["from_email"] == "bob@example.com" and b["unsub"] is False
    assert b["date"].date() == date(2026, 7, 1)
    assert I.parse_header_item(b"1 (FLAGS ())", b"") is None
    assert I.group_fetch_response([b"only bytes"]) == []
    assert I.group_fetch_response(None) == []


def _full_message(with_attachment=True):
    msg = EmailMessage()
    msg["From"] = "Aviva <docs@aviva.co.uk>"
    msg["Subject"] = "Your documents"
    msg.set_content("Hello,\n\nYour premium is £412.80 and renews on 1 March 2027.\n")
    msg.add_alternative("<html><head><style>p{}</style></head><body><p>Hello &amp; welcome</p>"
                        "<p>Premium &pound;412.80</p></body></html>", subtype="html")
    if with_attachment:
        msg.add_attachment(b"%PDF-1.4 fake", maintype="application", subtype="pdf",
                           filename="Policy: schedule/2027.pdf")
    return msg.as_bytes()


def test_text_and_attachments_from_raw():
    raw = _full_message()
    text = I.text_from_raw(raw)
    assert "£412.80" in text and "<" not in text
    assert "£412.80" in I.text_from_raw(raw[:500])                    # truncated message still readable
    atts = I.attachments_from_raw(raw)
    assert atts == [("Policy_ schedule_2027.pdf", b"%PDF-1.4 fake")]
    html_only = EmailMessage()
    html_only.set_content("<p>Total &pound;9.99</p><script>x()</script>", subtype="html")
    assert I.text_from_raw(html_only.as_bytes()).strip() == "Total £9.99"
    assert I.text_from_raw(b"\xff\xfe garbage") is not None


def test_links_and_dates():
    link = I.gmail_link("me@gmail.com", "abc+1@mail.x.com")
    assert link == "https://mail.google.com/mail/?authuser=me%40gmail.com#search/rfc822msgid%3Aabc%2B1%40mail.x.com"
    assert I.gmail_link("me@gmail.com", "", "255").endswith("#all/ff")
    assert I.imap_date(date(2026, 3, 5)) == "05-Mar-2026"
    assert abs((I.since_date(12, datetime(2026, 11, 13)) - date(2025, 11, 13)).days) <= 1
    assert I.since_date(0).year == 1990
    assert I.safe_filename('a/b:c*?.pdf') == "a_b_c_.pdf"


# ------------------------------------------------------------------ store + sync with a fake Gmail

class FakeImap:
    """Just enough of imaplib.IMAP4_SSL, returning data in imaplib's shapes."""

    def __init__(self, messages):
        self.messages = messages          # uid -> (headers_bytes, raw_bytes)
        self.calls = []

    def uid(self, cmd, *args):
        self.calls.append((cmd, args))
        if cmd == "SEARCH":
            if args[0] == "SINCE":
                return "OK", [" ".join(str(u) for u in sorted(self.messages)).encode()]
            q = args[1]
            if "has:attachment" in q:
                return "OK", [b"1"]
            if "category:promotions" in q:
                return "OK", [b"3"]
            return "OK", [b""]
        if cmd == "FETCH":
            uids = [int(u) for u in args[0].split(",")]
            out = []
            for n, u in enumerate(uids, 1):
                hdr, raw = self.messages[u]
                if "HEADER.FIELDS" in args[1]:
                    out.append((f'{n} (X-GM-THRID {9000 + u} UID {u} RFC822.SIZE {len(raw)} '
                                f'INTERNALDATE "13-Nov-2026 10:00:00 +0000" BODY[HEADER.FIELDS (X)] '
                                f'{{{len(hdr)}}}'.encode(), hdr))
                else:
                    out.append((f"{n} (UID {u} BODY[]<0> {{{len(raw)}}}".encode(), raw))
                out.append(b")")
            return "OK", out
        raise AssertionError(cmd)


def test_sync_end_to_end(tmp_path):
    messages = {
        1: (_headers("Aviva <docs@aviva.co.uk>", "Your car insurance policy documents"), _full_message()),
        2: (_headers("Netflix <info@netflix.com>", "Your Netflix payment receipt",
                     when="Tue, 10 Nov 2026 08:00:00 +0000"), _full_message(False)),
        3: (_headers("Shop <news@shop.example>", "Big sale"), _full_message(False)),
    }
    client = I.GmailClient("me@gmail.com", "abcd efgh ijkl mnop")
    assert client.password == "abcdefghijklmnop"
    client.imap = FakeImap(messages)
    client.folder, client.uidvalidity = '"[Google Mail]/All Mail"', "7"

    store = MailStore(tmp_path / "mail.sqlite")
    progress = []
    summary = run_sync(client, Classifier(), store.known_uids(), 24, store.get("uidvalidity"),
                       on_messages=store.upsert, on_previews=store.set_previews,
                       on_progress=lambda *a: progress.append(a))
    assert summary["new"] == 3 and summary["previews"] == 2 and not summary["reset"]
    msgs = {m.uid: m for m in store.all()}
    assert msgs[1].category == "insurance" and msgs[1].has_att and not msgs[1].promo
    assert msgs[1].amount == 412.80 and "renews on 1 March 2027" in msgs[1].snippet
    assert msgs[2].category == "subscriptions" and msgs[3].promo and msgs[3].snippet == ""
    assert [m.uid for m in store.all()][-1] == 2          # newest first; uid 2 is the oldest
    assert progress and store.count() == 3
    store.put("uidvalidity", summary["uidvalidity"])

    # second run: nothing new is downloaded
    client.imap.calls.clear()
    summary2 = run_sync(client, Classifier(), store.known_uids(), 24, store.get("uidvalidity"),
                        on_messages=store.upsert, on_previews=store.set_previews,
                        on_progress=lambda *a: None, pending_previews=store.unpreviewed(
                            ("insurance", "subscriptions", "bills"), 100))
    assert summary2["new"] == 0 and summary2["previews"] == 0
    assert not [c for c in client.imap.calls if c[0] == "FETCH"]

    # Gmail renumbered -> everything is fetched again
    summary3 = run_sync(client, Classifier(), store.known_uids(), 24, "old-validity",
                        on_messages=store.upsert, on_previews=store.set_previews,
                        on_progress=lambda *a: None)
    assert summary3["reset"] and summary3["new"] == 3

    # a message deleted in Gmail disappears locally; reclassifying works
    assert store.remove_missing({1, 2}) == 1 and store.count() == 2
    store.set_categories([(2, "church")])
    assert {m.uid: m.category for m in store.all()}[2] == "church"
    assert client.fetch_raw(1) == messages[1][1]
    store.close()
