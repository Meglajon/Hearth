"""The sync job: what to download from Gmail and in what order. No GUI.

Designed to run on a background thread.  It never touches the database
itself; it hands batches to callbacks so the GUI thread can store them.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Set

from .classify import Classifier, Msg, extract_amount
from .imap_client import GmailClient, since_date

PREVIEW_CATEGORIES = ("insurance", "subscriptions", "bills")


def records_to_msgs(recs: List[dict], classifier: Classifier, with_att: Set[int],
                    promos: Set[int], social: Set[int]) -> List[Msg]:
    out = []
    for r in recs:
        m = Msg(uid=r["uid"], date=r["date"], from_name=r["from_name"], from_email=r["from_email"],
                subject=r["subject"], msgid=r["msgid"], thrid=r["thrid"], size=r["size"],
                has_att=r["uid"] in with_att, promo=r["uid"] in promos, social=r["uid"] in social,
                unsub=r["unsub"])
        m.category = classifier.classify(m.from_name, m.from_email, m.subject)
        m.amount = extract_amount(m.subject)
        out.append(m)
    return out


def run_sync(client: GmailClient, classifier: Classifier, known_uids: Set[int], months: int,
             stored_uidvalidity: str,
             on_messages: Callable[[List[Msg]], None],
             on_previews: Callable[[Dict[int, tuple]], None],
             on_progress: Callable[[str, int, int], None],
             pending_previews: Optional[List[int]] = None,
             preview_limit: int = 800,
             should_stop: Callable[[], bool] = lambda: False) -> dict:
    """Download what's new. Returns a summary dict for the GUI."""
    summary = {"new": 0, "removed_uids": None, "reset": False, "folder": client.folder,
               "uidvalidity": client.uidvalidity, "previews": 0, "stopped": False,
               "gmail_search": True}
    if stored_uidvalidity and client.uidvalidity and stored_uidvalidity != client.uidvalidity:
        known_uids = set()                 # Gmail renumbered the mailbox: start again
        summary["reset"] = True

    since = since_date(months)
    on_progress("Asking Gmail what's in the mailbox…", 0, 0)
    all_uids = client.uids_since(since)
    summary["window_uids"] = set(all_uids)
    new_uids = sorted((u for u in all_uids if u not in known_uids), reverse=True)

    since_q = f"after:{since.year}/{since.month:02d}/{since.day:02d}"
    with_att = client.gmail_query(f"has:attachment {since_q}")
    promos = client.gmail_query(f"category:promotions {since_q}")
    social = client.gmail_query(f"(category:social OR category:forums) {since_q}")
    summary["gmail_search"] = client.gmail_search

    new_doc_uids: List[int] = []

    def got_headers(recs: List[dict], done: int, total: int) -> None:
        msgs = records_to_msgs(recs, classifier, with_att, promos, social)
        for m in msgs:
            if m.category in PREVIEW_CATEGORIES and not m.promo:
                new_doc_uids.append(m.uid)
        on_messages(msgs)
        summary["new"] += len(msgs)
        on_progress("Downloading email headers…", done, total)

    step = 250
    for i in range(0, len(new_uids), step):
        if should_stop():
            summary["stopped"] = True
            return summary
        client.fetch_headers(new_uids[i:i + step], batch=step,
                             on_batch=lambda recs, d, t, base=i: got_headers(
                                 recs, min(base + d, len(new_uids)), len(new_uids)))

    # Second pass: read the opening text of insurance/subscription/bill emails,
    # which is where amounts and renewal dates live.
    want = list(dict.fromkeys(new_doc_uids + list(pending_previews or [])))[:preview_limit]

    def got_previews(texts: Dict[int, str], done: int, total: int) -> None:
        items = {}
        for uid, text in texts.items():
            snippet = " ".join(text.split())[:1500]
            items[uid] = (snippet, extract_amount(snippet))
        on_previews(items)
        summary["previews"] += len(items)
        on_progress("Reading bills, policies and receipts…", done, total)

    step = 20
    for i in range(0, len(want), step):
        if should_stop():
            summary["stopped"] = True
            return summary
        client.fetch_previews(want[i:i + step], batch=step,
                              on_batch=lambda texts, d, t, base=i: got_previews(
                                  texts, min(base + d, len(want)), len(want)))
    return summary
