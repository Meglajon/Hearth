"""Sorting emails into categories and pulling out the useful facts. No GUI, no network."""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from statistics import median
from typing import Dict, Iterable, List, Optional, Tuple

from .imap_client import DRAFT, INBOX, SENT

from .rules import NEGATIVE_PHRASES, merged_categories


@dataclass
class Msg:
    uid: int
    date: datetime                      # naive local time
    from_name: str = ""
    from_email: str = ""
    subject: str = ""
    msgid: str = ""
    thrid: str = ""
    size: int = 0
    has_att: bool = False
    promo: bool = False
    social: bool = False
    category: str = "other"
    snippet: str = ""
    amount: Optional[float] = None
    unsub: bool = False
    seen: bool = True                   # read
    starred: bool = False
    labels: Tuple[str, ...] = ()        # Gmail labels, e.g. ("\\Inbox", "\\Important")
    to_text: str = ""                   # who it was sent to, names where known

    @property
    def sender_label(self) -> str:
        return self.from_name or self.from_email

    @property
    def is_in_inbox(self) -> bool:
        return INBOX in self.labels

    @property
    def is_sent(self) -> bool:
        """Sent by you (and not also received, as a note to yourself would be)."""
        return SENT in self.labels and INBOX not in self.labels

    @property
    def is_draft(self) -> bool:
        """An unsent draft written in Gmail."""
        return DRAFT in self.labels


# ------------------------------------------------------------------ senders

_TWO_PART_TLDS = {"co.uk", "org.uk", "gov.uk", "ac.uk", "me.uk", "ltd.uk", "plc.uk", "nhs.uk",
                  "sch.uk", "com.au", "co.nz", "co.jp", "com.br", "co.in", "co.za"}
_GENERIC_MAILERS = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "hotmail.co.uk",
                    "yahoo.com", "yahoo.co.uk", "icloud.com", "live.co.uk", "live.com", "me.com",
                    "btinternet.com", "aol.com", "sky.com", "msn.com", "protonmail.com"}


def sender_domain(email: str) -> str:
    """Registrable domain: 'billing@mail.octopus.energy' -> 'octopus.energy'."""
    host = email.rsplit("@", 1)[-1].lower().strip(" >")
    parts = host.split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in _TWO_PART_TLDS:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def sender_key(m: Msg) -> str:
    """What to group by: the company domain, or the full address for personal mailboxes."""
    dom = sender_domain(m.from_email)
    return m.from_email.lower() if dom in _GENERIC_MAILERS else dom


def pretty_sender(msgs: Iterable[Msg]) -> str:
    """Most common display name among a group's emails, tidied up."""
    msgs = list(msgs)
    names = Counter(m.from_name.strip() for m in msgs if m.from_name.strip())
    if names:
        name = names.most_common(1)[0][0]
        name = re.sub(r"\s*(<.*>|\(.*\))\s*$", "", name).strip(" -|,\"'")
        while True:
            shorter = _NAME_NOISE.sub("", name).strip(" -|,")
            if not shorter or shorter == name:
                break
            name = shorter
        if name:
            return name
    if msgs:
        return sender_domain(msgs[0].from_email).split(".")[0].title()
    return ""


_NAME_NOISE = re.compile(r"(?i)(^the\s+(?=\S+\s+team)|\s+(team|billing|customer services?|support|"
                         r"no[- ]?reply|notifications?|accounts?|online|uk|ltd|limited|plc|info)$)")


# ------------------------------------------------------------------ classifier

def _word_re(phrase: str) -> "re.Pattern":
    return re.compile(r"(?<![a-z0-9])" + re.escape(phrase.lower()) + r"(?![a-z0-9])")


def _sender_re(token: str) -> "re.Pattern":
    """'octopus' matches at the start of a word or domain part; '*church' matches anywhere."""
    token = token.lower().strip()
    if token.startswith("*"):
        return re.compile(re.escape(token[1:]))
    return re.compile(r"(?<![a-z0-9])" + re.escape(token))


class Classifier:
    def __init__(self, user_rules: Optional[dict] = None):
        self.user_rules = user_rules or {}
        self.categories = merged_categories(self.user_rules)
        self.overrides: Dict[str, str] = {k.lower(): v for k, v in
                                          self.user_rules.get("sender_overrides", {}).items()}
        self._compiled = [
            (c["id"], [_sender_re(s) for s in c["senders"]], [_word_re(k) for k in c["keywords"]])
            for c in self.categories]
        self._negative = [_word_re(p) for p in NEGATIVE_PHRASES]
        self.names = {c["id"]: c["name"] for c in self.categories}
        self.icons = {c["id"]: c["icon"] for c in self.categories}
        self.names["other"] = "Everything else"
        self.icons["other"] = "✉"

    def classify(self, from_name: str, from_email: str, subject: str) -> str:
        email = (from_email or "").lower()
        domain = sender_domain(email)
        for key in (email, "@" + domain, domain):
            if key in self.overrides:
                return self.overrides[key]

        subj = (subject or "").lower()
        for neg in self._negative:
            subj = neg.sub(" ", subj)
        # the part of the address that identifies the company, plus the display name
        who = f"{email} {(from_name or '').lower()}"
        best, best_score = "other", 0
        for cat_id, senders, keywords in self._compiled:
            score = 0
            if any(s.search(who) for s in senders):
                score += 3
            hits = sum(1 for k in keywords if k.search(subj))
            score += min(hits, 2) * 2
            if score > best_score:
                best, best_score = cat_id, score
        return best if best_score >= 2 else "other"


# ------------------------------------------------------------------ facts in the text

_AMOUNT = re.compile(r"(?:£|GBP\s?)\s?(\d{1,3}(?:,\d{3})+(?:\.\d{2})?|\d+(?:\.\d{2})?)")
_AMOUNT_CUE = re.compile(r"(?i)(total|amount|charged|charge of|paid|payment of|price|"
                         r"you'?ll pay|we'?ll take|direct debit|premium|cost|billed|renew\w* (at|for))")


def extract_amount(text: str) -> Optional[float]:
    """Best guess at the amount of money an email is about (GBP only)."""
    if not text:
        return None
    found: List[Tuple[int, float]] = []
    for m in _AMOUNT.finditer(text):
        try:
            value = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        if 0 < value < 100000:
            found.append((m.start(), value))
    if not found:
        return None
    for pos, value in found:                       # prefer an amount just after a cue word
        if _AMOUNT_CUE.search(text[max(0, pos - 60):pos]):
            return value
    return found[0][1]


_MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september",
     "october", "november", "december"])}
_MONTHS.update({k[:3]: v for k, v in list(_MONTHS.items())})
_MONTHS["sept"] = 9
_DATE_WORDS = re.compile(
    r"(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(sorted(_MONTHS, key=len, reverse=True)) +
    r")[a-z]*\.?,?\s+(\d{4})", re.I)
_DATE_NUM = re.compile(r"(?<!\d)(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})(?!\d)")
_RENEW = re.compile(r"(?i)\b(renew\w*|expir\w*|due|ends?|cover (starts|begins|ends))\b")


def find_dates(text: str) -> List[Tuple[int, date]]:
    out: List[Tuple[int, date]] = []
    for m in _DATE_WORDS.finditer(text):
        word = m.group(2).lower()
        month = _MONTHS.get(word) or _MONTHS.get(word[:3])
        try:
            out.append((m.start(), date(int(m.group(3)), month, int(m.group(1)))))
        except (ValueError, TypeError):
            pass
    for m in _DATE_NUM.finditer(text):               # UK order: day/month/year
        try:
            y = int(m.group(3))
            y += 2000 if y < 100 else 0
            out.append((m.start(), date(y, int(m.group(2)), int(m.group(1)))))
        except ValueError:
            pass
    out.sort()
    return out


def extract_renewal_date(text: str) -> Optional[date]:
    """A date mentioned shortly after a word like 'renews', 'expires' or 'due'."""
    if not text:
        return None
    dates = find_dates(text)
    if not dates:
        return None
    for cue in _RENEW.finditer(text):
        for pos, d in dates:
            if cue.start() <= pos <= cue.end() + 80:
                return d
    return None


# ------------------------------------------------------------------ overviews

_INSURANCE_TYPES = [
    ("Car", r"\b(car|motor|vehicle)\b"), ("Van", r"\bvan\b"),
    ("Home", r"\b(home|house|buildings?|contents)\b"), ("Pet", r"\b(pet|dog|cat)\b"),
    ("Travel", r"\btravel\b"), ("Life", r"\b(life|critical illness)\b"),
    ("Breakdown", r"\b(breakdown|roadside)\b"), ("Health", r"\b(health|dental|medical)\b"),
    ("Appliance", r"\b(appliance|boiler|washing machine|plan protect)\b"),
    ("Caravan", r"\b(caravan|motorhome)\b"), ("Bike", r"\b(bike|bicycle|cycle)\b"),
    ("Phone/gadget", r"\b(phone|gadget|mobile)\b"),
]
_DOC_WORDS = re.compile(r"(?i)(documents?|schedule|certificate|policy (booklet|wording|number)|"
                        r"renewal|your policy|cover (starts|confirmed)|welcome to|confirmation)")
_QUOTE_WORDS = re.compile(r"(?i)(quote|save up to|compare|offer|% off|deal|win |prize)")


def insurance_type(text: str) -> str:
    low = text.lower()
    for label, pattern in _INSURANCE_TYPES:
        if re.search(pattern, low):
            return label
    return ""


@dataclass
class InsuranceRow:
    provider: str
    kind: str
    latest_doc: Optional[Msg]
    latest: Msg
    renewal: Optional[date]
    amount: Optional[float]
    count: int
    key: str


def insurance_overview(msgs: Iterable[Msg]) -> List[InsuranceRow]:
    """One row per insurer (and type of cover), pointing at the latest real document."""
    groups: Dict[Tuple[str, str], List[Msg]] = defaultdict(list)
    for m in msgs:
        if m.category != "insurance":
            continue
        kind = insurance_type(m.subject) or insurance_type(m.snippet[:400])
        groups[(sender_key(m), kind)].append(m)
    rows: List[InsuranceRow] = []
    for (key, kind), g in groups.items():
        g.sort(key=lambda m: m.date, reverse=True)
        docs = [m for m in g if not m.promo and not _QUOTE_WORDS.search(m.subject)
                and (m.has_att or _DOC_WORDS.search(m.subject))]
        if not docs:
            continue                               # only marketing/quotes from this sender
        with_att = [m for m in docs if m.has_att]
        latest_doc = (with_att or docs)[0]
        renewal = None
        amount = None
        for m in docs[:6]:
            text = f"{m.subject}. {m.snippet}"
            renewal = renewal or extract_renewal_date(text)
            amount = amount if amount is not None else (m.amount or extract_amount(text))
        rows.append(InsuranceRow(pretty_sender(g), kind, latest_doc, g[0], renewal, amount,
                                 len(g), key))
    rows.sort(key=lambda r: r.latest_doc.date if r.latest_doc else r.latest.date, reverse=True)
    return rows


_BILLING = re.compile(r"(?i)(receipt|invoice|payment|subscription|renew|membership|billing|"
                      r"direct debit|statement|your bill|charged|order confirmation|your plan|"
                      r"thanks for (your )?(purchase|order)|trial)")


def describe_interval(days: float) -> Tuple[str, float]:
    """(label, payments per year). 0 per year means 'can't tell'."""
    if 5 <= days <= 9:
        return "Weekly", 52.0
    if 12 <= days <= 16:
        return "Fortnightly", 26.0
    if 25 <= days <= 35:
        return "Monthly", 12.0
    if 80 <= days <= 100:
        return "Quarterly", 4.0
    if 170 <= days <= 195:
        return "Every 6 months", 2.0
    if 330 <= days <= 400:
        return "Yearly", 1.0
    return "Irregular", 0.0


@dataclass
class RecurringRow:
    name: str
    key: str
    category: str
    frequency: str
    per_year: float
    amount: Optional[float]
    last: Msg
    next_due: Optional[date]
    status: str                       # Active | Possibly lapsed | Lapsed?
    count: int
    known_service: bool
    msgs: List[Msg] = field(default_factory=list)

    @property
    def yearly_cost(self) -> Optional[float]:
        if self.amount is None or not self.per_year:
            return None
        return self.amount * self.per_year


def recurring_overview(msgs: Iterable[Msg], categories=("subscriptions",), today: Optional[date] = None,
                       discover: bool = True) -> List[RecurringRow]:
    """Find things you appear to be paying for regularly.

    Uses billing-style emails (receipts, renewals, statements), ignoring marketing.
    With discover=True, senders outside the given categories are included too when
    they send billing emails on a regular beat (that's how unknown subscriptions
    are spotted).
    """
    today = today or date.today()
    groups: Dict[str, List[Msg]] = defaultdict(list)
    for m in msgs:
        if m.promo or m.social:
            continue
        if not _BILLING.search(m.subject) and not (m.category in categories and m.amount):
            continue
        if _QUOTE_WORDS.search(m.subject):
            continue
        groups[sender_key(m)].append(m)

    rows: List[RecurringRow] = []
    for key, g in groups.items():
        g.sort(key=lambda m: m.date)
        cats = Counter(m.category for m in g)
        category = cats.most_common(1)[0][0]
        known = category in categories
        if not known and not discover:
            continue
        # collapse several emails about the same payment (within 3 days) into one event
        events: List[Msg] = []
        for m in g:
            if events and (m.date - events[-1].date) < timedelta(days=3):
                if m.amount is not None and events[-1].amount is None:
                    events[-1] = m
                continue
            events.append(m)
        gaps = [(b.date - a.date).days for a, b in zip(events, events[1:])]
        if gaps:
            freq, per_year = describe_interval(median(gaps))
            typical = median(gaps)
        else:
            freq, per_year, typical = "Seen once", 0.0, 0.0
        if not known:
            # discovered senders must look properly regular to count
            if len(events) < 3 or per_year == 0.0:
                continue
            if category in ("shopping", "travel", "money", "bills", "insurance"):
                continue
        last = events[-1]
        amount = next((m.amount for m in reversed(events) if m.amount is not None), None)
        if amount is None:
            for m in reversed(events[-4:]):
                amount = extract_amount(f"{m.subject}. {m.snippet}")
                if amount is not None:
                    break
        days_since = (today - last.date.date()).days
        next_due = None
        if per_year:
            next_due = last.date.date() + timedelta(days=round(typical))
            limit = typical * 1.6 + 5
            status = "Active" if days_since <= limit else (
                "Possibly lapsed" if days_since <= typical * 3 else "Lapsed?")
            if next_due < today and status == "Active":
                next_due = None
        else:
            status = "Active" if days_since <= 45 else ("Possibly lapsed" if days_since <= 120 else "Lapsed?")
        cancelled = re.search(r"(?i)(cancel(led|lation)|has ended|membership ended|sorry to see you go)",
                              last.subject)
        if cancelled:
            status, next_due = "Cancelled", None
        rows.append(RecurringRow(pretty_sender(g), key, category, freq, per_year, amount, last,
                                 next_due, status, len(events), known, g))
    order = {"Active": 0, "Possibly lapsed": 1, "Lapsed?": 2, "Cancelled": 3}
    rows.sort(key=lambda r: (order.get(r.status, 9), -(r.yearly_cost or 0), r.name.lower()))
    return rows


def yearly_total(rows: Iterable[RecurringRow]) -> Tuple[float, int, int]:
    """(estimated yearly spend of Active rows with a known amount, rows counted, rows skipped)."""
    total, counted, skipped = 0.0, 0, 0
    for r in rows:
        if r.status != "Active":
            continue
        if r.yearly_cost is None:
            skipped += 1
        else:
            total += r.yearly_cost
            counted += 1
    return total, counted, skipped


def safe_name(text: str) -> str:
    """A string that is safe to use as a folder name on Windows, macOS and Linux."""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", text or "").strip(" .")
    return re.sub(r"\s+", " ", cleaned)[:60] or "Other"


def search(msgs: Iterable[Msg], query: str) -> List[Msg]:
    """Every word must appear somewhere in sender, subject or preview text."""
    tokens = query.lower().split()
    if not tokens:
        return list(msgs)
    out = []
    for m in msgs:
        hay = f"{m.from_name} {m.from_email} {m.subject} {m.snippet}".lower()
        if all(t in hay for t in tokens):
            out.append(m)
    return out
