"""Temporary: open the real window on each real site and say what it shows."""
import sys, time
sys.path.insert(0, ".")
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from hearth.apps.printing import find_window as F, finds

def window():
    return next(w for w in QApplication.topLevelWidgets() if isinstance(w, F.FindWindow))

def look(number=0):
    find = window().find
    if number:
        site = finds.SITES[number - 1]
        page = find.browser.page
        print("==", site.name, "|", page.title(), "|", find.browser.address(), flush=True)
        page.runJavaScript("document.body ? document.body.innerText.slice(0, 500) : ''", 1,
                           lambda text: print(ascii(text)[:600], flush=True))
    if number < len(finds.SITES):
        find.site_box.setCurrentIndex(number)
        find.search()
        QTimer.singleShot(15000, lambda: look(number + 1))
    else:
        QTimer.singleShot(1500, window().close)

original = F.Doorbell
def bell(*a, **k):
    QTimer.singleShot(1000, look)
    return original(*a, **k)
F.Doorbell = bell
print("exit", F.main(["cable", "clip"]))
