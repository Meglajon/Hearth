"""The organiser half of the Mail screen: the insurance, subscriptions and bills
overviews, and your own rules for filing email into categories.

A mixin for MailWidget (view.py), which owns the widgets used here. The rules live in
classify.py and rules.py.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QInputDialog, QMessageBox

from . import classify as C
from .classify import Classifier
from .rules import save_user_rules
from .widgets import RulesDialog, fmt_date, money


VIEW_ALL, VIEW_INSURANCE, VIEW_SUBS, VIEW_BILLS, VIEW_ATTACH = "all", "v:ins", "v:subs", "v:bills", "v:att"
SMART_VIEWS = [
    (VIEW_INSURANCE, "🛡   Insurance documents"),
    (VIEW_SUBS, "🔁   Subscriptions"),
    (VIEW_BILLS, "💡   Regular bills"),
    (VIEW_ATTACH, "📎   With attachments"),
]


class SortingMixin:
    """Overviews and category rules of the Mail screen."""

    # ================================================================ overviews
    def _show_insurance(self) -> None:
        rows_in = C.insurance_overview(self._received())
        rows, payloads, colours = [], [], []
        today = datetime.now().date()
        for r in rows_in:
            doc = r.latest_doc
            soon = r.renewal is not None and 0 <= (r.renewal - today).days <= 45
            rows.append([
                (r.provider, r.provider.lower()),
                (r.kind, r.kind),
                (fmt_date(doc.date), doc.date.timestamp()),
                (doc.subject, doc.subject.lower()),
                ("📎" if doc.has_att else "", 1 if doc.has_att else 0),
                (fmt_date(r.renewal), r.renewal.toordinal() if r.renewal else 0),
                (money(r.amount), r.amount if r.amount is not None else -1.0),
                (str(r.count), r.count),
            ])
            payloads.append(("row", r.key, doc))
            colours.append(QColor("#e0a030") if soon else None)
        self._set_table(["Insurer", "Cover", "Latest document", "Subject", "📎", "Renewal mentioned",
                         "Amount mentioned", "Emails"], rows, payloads, colours,
                        widths=[170, 90, 120, 430, 40, 140, 130, 60],
                        sort=(2, Qt.SortOrder.DescendingOrder))
        self.heading.setText("Insurance documents - the latest from each insurer")
        self.summary.setText(
            f"{len(rows_in)} policies found (quotes and marketing left out). Select a row to read "
            "the latest document email; 'Save attachments' saves the PDFs; double-click a row for "
            "every email from that insurer. Renewal dates and amounts are read from the email "
            "text, so check them against the document. Amber = renewal within 45 days.")

    def _show_recurring(self, subscriptions: bool) -> None:
        cats = ("subscriptions",) if subscriptions else ("bills",)
        rows_in = C.recurring_overview(self._received(), categories=cats, discover=subscriptions)
        rows, payloads, colours = [], [], []
        status_colour = {"Active": None, "Possibly lapsed": QColor("#e0a030"),
                         "Lapsed?": QColor("#7d838c"), "Cancelled": QColor("#7d838c")}
        for r in rows_in:
            yearly = r.yearly_cost
            rows.append([
                (r.name, r.name.lower()),
                (r.status, r.status),
                (r.frequency, r.per_year),
                (money(r.amount), r.amount if r.amount is not None else -1.0),
                (money(yearly), yearly if yearly is not None else -1.0),
                (fmt_date(r.last.date), r.last.date.timestamp()),
                (fmt_date(r.next_due), r.next_due.toordinal() if r.next_due else 0),
                (str(r.count), r.count),
                ("" if r.known_service else "spotted by pattern", 0 if r.known_service else 1),
            ])
            payloads.append(("row", r.key, r.last))
            colours.append(status_colour.get(r.status))
        self._set_table(["Service", "Status", "How often", "Last amount", "Per year", "Last email",
                         "Next expected", "Payments seen", "Note"], rows, payloads, colours,
                        widths=[210, 120, 120, 100, 100, 110, 120, 110, 140], sort=None)
        total, counted, skipped = C.yearly_total(rows_in)
        what = "Subscriptions" if subscriptions else "Regular bills"
        self.heading.setText(f"{what} - worked out from receipts and billing emails")
        text = (f"{len(rows_in)} found. Active ones with a price: about {money(total)} a year "
                f"({money(total / 12)} a month) across {counted}.")
        if skipped:
            text += f" {skipped} more are active but no price was found in the emails."
        text += (" These are estimates read from email text - a guide to what to check, not an "
                 "exact figure. Double-click a row to see the emails behind it.")
        self.summary.setText(text)

    # ================================================================ rules
    def _save_rules(self) -> None:
        save_user_rules(self.rules_path, self.user_rules)
        self.classifier = Classifier(self.user_rules)
        if self.store is not None:
            changed = []
            for m in self.msgs:
                cat = self.classifier.classify(m.from_name, m.from_email, m.subject)
                if cat != m.category:
                    m.category = cat
                    changed.append((m.uid, cat))
            if changed:
                self.store.set_categories(changed)
            self.ctx.set_status(f"Rules saved. {len(changed):,} emails re-filed.")
        self._rebuild_views()
        self._show_view()

    def file_sender(self) -> None:
        m = self.current
        if m is None:
            return
        names = [c["name"] for c in self.classifier.categories] + ["Everything else"]
        ids = [c["id"] for c in self.classifier.categories] + ["other"]
        current = ids.index(m.category) if m.category in ids else 0
        choice, ok = QInputDialog.getItem(
            self, "File this sender", f"Always file email from {m.from_email} under:",
            names, current, False)
        if not ok:
            return
        domain = C.sender_domain(m.from_email)
        key = m.from_email.lower()
        if C.sender_key(m) == domain:
            whole = QMessageBox.question(
                self, "File this sender",
                f"Apply to every address at {domain}?\n\n"
                f"Yes = everything from {domain}\nNo = only {m.from_email}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if whole == QMessageBox.StandardButton.Yes:
                key = "@" + domain
        self.user_rules.setdefault("sender_overrides", {})[key] = ids[names.index(choice)]
        self._save_rules()

    def _selected_category(self) -> Optional[dict]:
        if not self.view_id.startswith("c:"):
            return None
        cid = self.view_id[2:]
        return next((c for c in self.classifier.categories if c["id"] == cid), None)

    def new_category(self) -> None:
        name, ok = QInputDialog.getText(self, "New category", "Name (e.g. Scouts, Allotment, Car club):")
        name = (name or "").strip()
        if not ok or not name:
            return
        cid = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "custom"
        existing = {c["id"] for c in self.classifier.categories} | {"other"}
        base, n = cid, 2
        while cid in existing:
            cid, n = f"{base}-{n}", n + 1
        dlg = RulesDialog(name, {}, self)
        if not dlg.exec():
            return
        rules = dlg.result_rules()
        self.user_rules.setdefault("custom_categories", []).append(
            {"id": cid, "name": name, "icon": "📁", "senders": rules["senders"],
             "keywords": rules["keywords"]})
        self.view_id = "c:" + cid
        self._save_rules()

    def edit_category(self) -> None:
        cat = self._selected_category()
        if cat is None:
            QMessageBox.information(self, "Categories", "Select a category in the list on the "
                                    "left first.")
            return
        custom = next((c for c in self.user_rules.get("custom_categories", [])
                       if c["id"] == cat["id"]), None)
        extra = custom if custom is not None else self.user_rules.setdefault("extra", {}).get(cat["id"], {})
        dlg = RulesDialog(cat["name"], extra, self)
        if not dlg.exec():
            return
        rules = dlg.result_rules()
        if custom is not None:
            custom["keywords"], custom["senders"] = rules["keywords"], rules["senders"]
        else:
            self.user_rules.setdefault("extra", {})[cat["id"]] = rules
        self._save_rules()

    def delete_category(self) -> None:
        cat = self._selected_category()
        customs = self.user_rules.get("custom_categories", [])
        if cat is None or not any(c["id"] == cat["id"] for c in customs):
            QMessageBox.information(self, "Categories", "Select one of your own categories first. "
                                    "Built-in categories can't be deleted.")
            return
        self.user_rules["custom_categories"] = [c for c in customs if c["id"] != cat["id"]]
        self.user_rules["sender_overrides"] = {k: v for k, v in self.user_rules.get(
            "sender_overrides", {}).items() if v != cat["id"]}
        self.view_id = VIEW_ALL
        self._save_rules()
