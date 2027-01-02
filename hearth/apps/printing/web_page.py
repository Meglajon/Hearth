"""A design site shown in the Find designs window, with its downloads caught for the parts library.

Import this only once webengine.is_ready(): it needs the web browser part. The site is shown
as it is: the user browses, signs in and presses its own Download button.
"""
from __future__ import annotations

import json
import logging
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

from PySide6.QtCore import QTimer, QUrl, Signal
from PySide6.QtWebEngineCore import (QWebEngineDownloadRequest, QWebEnginePage, QWebEngineProfile,
                                     QWebEngineSettings)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QVBoxLayout, QWidget
from shiboken6 import delete

from ...core.text import human_size, safe_filename
from . import finds
from .finds import Download

log = logging.getLogger("hearth.printing")

PICTURE_WAIT_MS = 8000              # the design matters more than its picture
OWN_WORLD = 1                       # QWebEngineScript.ApplicationWorld: out of the page's reach
WEB_SCHEMES = ("http", "https", "about", "blob", "data")
# What a page says about itself for link previews: its plain title and main picture
ABOUT_PAGE = """(() => { const say = (name) =>
  (document.querySelector(`meta[property="og:${name}"]`) || {}).content || "";
  return JSON.stringify({title: say("title"), picture: say("image")}); })()"""


@dataclass
class _Catch:
    """One download under way, until its page's title and picture have been found too."""

    folder: Path
    file: Path
    title: str
    source: str
    picture_url: str = ""
    picture: Optional[Path] = None
    has_file: bool = False
    is_described: bool = False
    is_done: bool = False


class _Page(QWebEnginePage):
    """A page that keeps to the web, and opens 'new window' links in the same place."""

    left_the_web = Signal()

    def acceptNavigationRequest(self, url: QUrl, kind: QWebEnginePage.NavigationType,
                                is_main_frame: bool) -> bool:
        if url.scheme().lower() in WEB_SCHEMES:
            return True
        if is_main_frame:
            self.left_the_web.emit()
        return False

    def createWindow(self, kind: QWebEnginePage.WebWindowType) -> QWebEnginePage:
        # the address isn't known yet, so a stand-in page waits for it and passes it on
        stand_in = QWebEnginePage(self.profile(), self)

        def pass_on(url: QUrl) -> None:
            if url.scheme().lower() in ("http", "https"):
                self.setUrl(url)
            stand_in.deleteLater()
        stand_in.urlChanged.connect(pass_on)
        return stand_in


class SiteBrowser(QWidget):
    """The web page itself. Emits `caught` with each design downloaded."""

    caught = Signal(object)             # a finds.Download
    told = Signal(str)                  # something to tell the user; "" for the usual tip

    def __init__(self, data_dir: Path, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._pictures: Dict[str, _Catch] = {}
        self._was_checking = False
        # a profile of Hearth's own, so that signing in to a site lasts
        self.profile = QWebEngineProfile("design-sites", self)
        self.profile.setPersistentStoragePath(str(data_dir / "sites"))
        self.profile.setCachePath(str(data_dir / "sites cache"))
        self.profile.downloadRequested.connect(self._download_asked)
        self.view = QWebEngineView(self)
        self.page = _Page(self.profile, self.view)
        self.page.left_the_web.connect(lambda: self.told.emit(
            "That button opens another program. Look for the site's plain Download button instead."))
        # every such link is asked about, and _Page turns them all down with a word of advice
        self.page.settings().setUnknownUrlSchemePolicy(
            QWebEngineSettings.UnknownUrlSchemePolicy.AllowAllUnknownUrlSchemes)
        self.page.titleChanged.connect(self._title_changed)
        self.view.setPage(self.page)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self.view)

    def go(self, address: str) -> None:
        """Show a web address."""
        self.view.setUrl(QUrl(address))

    def address(self) -> str:
        """The web address showing now."""
        return self.view.url().toString()

    def _title_changed(self, title: str) -> None:
        if finds.is_checking_visitor(title):
            self.told.emit("This site is checking that you're a person. If that doesn't clear in a few "
                           "seconds, press Open in my browser, or choose Thingiverse.")
            self._was_checking = True
        elif self._was_checking:
            self._was_checking = False
            self.told.emit("")

    # ===== catching downloads
    def _download_asked(self, request: QWebEngineDownloadRequest) -> None:
        catch = self._pictures.pop(request.url().toString(), None)
        if catch is not None:
            self._fetch_picture(request, catch)
            return
        name = safe_filename(request.downloadFileName() or request.suggestedFileName())
        refusal = finds.refusal(name)
        if refusal:
            request.cancel()
            self.told.emit(refusal)
            return
        folder = Path(tempfile.mkdtemp(prefix="hearth-design-"))
        catch = _Catch(folder, folder / name, finds.name_from_title(self.page.title()) or Path(name).stem,
                       self.address())
        request.setDownloadDirectory(str(folder))
        request.setDownloadFileName(name)
        request.receivedBytesChanged.connect(lambda: self._say_progress(request, catch))
        request.isFinishedChanged.connect(lambda: self._file_ended(request, catch))
        request.accept()
        self.told.emit(f"Downloading {catch.title}…")
        self.page.runJavaScript(ABOUT_PAGE, OWN_WORLD, lambda answer: self._described(catch, answer))

    def _say_progress(self, request: QWebEngineDownloadRequest, catch: _Catch) -> None:
        if not request.isFinished():
            self.told.emit(f"Downloading {catch.title}… {human_size(request.receivedBytes())}")

    def _described(self, catch: _Catch, answer: object) -> None:
        try:
            about = json.loads(str(answer))
            catch.title = finds.name_from_title(str(about["title"])) or catch.title
            if str(about["picture"]).startswith(("https://", "http://")):
                catch.picture_url = str(about["picture"])
        except (ValueError, KeyError, TypeError):
            log.info("The page at %s doesn't describe itself", catch.source)
        catch.is_described = True
        self._next_step(catch)

    def _file_ended(self, request: QWebEngineDownloadRequest, catch: _Catch) -> None:
        if request.state() != QWebEngineDownloadRequest.DownloadState.DownloadCompleted:
            log.error("Download of %s stopped: %s", catch.file.name, request.interruptReasonString())
            self._forget(catch)
            self.told.emit(f"{catch.title} didn't finish downloading. Try again.")
            return
        catch.has_file = True
        self._next_step(catch)

    def _next_step(self, catch: _Catch) -> None:
        if not (catch.has_file and catch.is_described):
            return
        if not catch.picture_url:
            self._hand_over(catch)
            return
        address = QUrl(catch.picture_url)
        self._pictures[address.toString()] = catch
        QTimer.singleShot(PICTURE_WAIT_MS, self, lambda: self._hand_over(catch))
        self.page.download(address, "picture")

    def _fetch_picture(self, request: QWebEngineDownloadRequest, catch: _Catch) -> None:
        if catch.is_done:
            request.cancel()
            return
        request.setDownloadDirectory(str(catch.folder))
        request.setDownloadFileName("picture-from-site")

        def ended() -> None:
            if request.state() == QWebEngineDownloadRequest.DownloadState.DownloadCompleted:
                catch.picture = catch.folder / "picture-from-site"
            self._hand_over(catch)
        request.isFinishedChanged.connect(ended)
        request.accept()

    def _hand_over(self, catch: _Catch) -> None:
        if catch.is_done:                   # the picture and its time limit both lead here
            return
        catch.is_done = True
        self._pictures.pop(QUrl(catch.picture_url).toString(), None)
        self.caught.emit(Download(catch.file, catch.title, catch.source, catch.picture))

    def _forget(self, catch: _Catch) -> None:
        catch.is_done = True
        shutil.rmtree(catch.folder, ignore_errors=True)     # Hearth's own temporary folder

    def stop(self) -> None:
        """The window is closing. The page has to go before the profile it belongs to."""
        self.profile.downloadRequested.disconnect(self._download_asked)
        self.view.stop()
        delete(self.view)                   # and its page, now rather than when Qt gets round to it
