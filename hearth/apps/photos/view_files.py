"""Changing files from the Photos screen: rotating, straightening, deleting rejected
photos (to the Recycle Bin) and moving photos to another folder.

A mixin for PhotosWidget (view.py), which owns the widgets used here.
"""
from __future__ import annotations

import logging
import os
from typing import List, Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QTransform
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from ...core.progress import run_chunked
from ...core.text import human_size
from . import edit, imaging, ops
from .meta import PhotoMeta, read_meta
from .straighten import StraightenDialog
from .thumbs import pil_to_qimage

log = logging.getLogger("hearth.photos")


class FilesMixin:
    """Rotating, straightening, deleting and moving photos from the Photos screen."""

    # ================================================================ rotate & straighten
    def _after_edit(self, m: PhotoMeta, stand_in: Optional[QImage] = None) -> None:
        """A photo's file has changed: re-read it and redraw its thumbnail.

        stand_in is shown until the new thumbnail is made (for a rotation: the old
        one turned round, so the change shows at once even on a slow external drive).
        """
        for cp in (imaging.thumb_cache_path(self.thumbs.cache_dir, m.path, m.size, m.mtime),
                   imaging.legacy_cache_path(self.thumbs.cache_dir, m.path, m.size, m.mtime)):
            try:
                cp.unlink()                         # kept under the old size: no longer true
            except OSError:
                pass
        self.delegate.drop(m.path)
        fresh = read_meta(m.path)
        flag = m.flag
        for field in ("size", "mtime", "taken", "date_source", "time_known", "width", "height",
                      "make", "model", "lat", "lon", "kind", "origin"):
            setattr(m, field, getattr(fresh, field))
        m.flag, m.sharp, m.dhash = flag, None, None
        self.thumbs.refresh(m, stand_in)
        self.catalog.upsert_many([m])
        self._repaint(m.path)

    def _rotate(self, metas: List[PhotoMeta], clockwise: bool) -> bool:
        if self._needs_drive("rotate photos"):
            return False
        photos = [m for m in metas if m.kind == "image"]
        if not photos:
            self.ctx.set_status("Videos can't be rotated here - only photos.")
            return False
        failed: List[Tuple[str, str]] = []
        redrawn = 0
        turn = QTransform().rotate(90 if clockwise else -90)

        def step(chunk: List[PhotoMeta]) -> None:
            nonlocal redrawn
            for m in chunk:
                old = self.thumbs.peek(m.path)
                try:
                    if edit.rotate(m.path, clockwise) == "redrawn":
                        redrawn += 1
                except (edit.EditError, OSError) as e:
                    log.warning("Rotate failed for %s: %s", m.path, e)
                    failed.append((m.name, str(e)))
                    continue
                except Exception as e:              # never fail silently
                    log.exception("Rotate failed for %s", m.path)
                    failed.append((m.name, f"unexpected problem: {e}"))
                    continue
                try:
                    self._after_edit(m, old.transformed(turn) if old is not None else None)
                except Exception:
                    log.exception("Redrawing %s after rotating it failed", m.path)

        run_chunked(self, f"Rotating {len(photos):,} photos…", photos, step, chunk=4)
        done = len(photos) - len(failed)
        way = "right" if clockwise else "left"
        msg = f"{done:,} photo{'s' if done != 1 else ''} rotated {way}."
        if redrawn:
            msg += f" {redrawn} had to be saved again (the originals are in the Recycle Bin)."
        self.ctx.set_status(msg)
        if failed:
            QMessageBox.warning(self, "Rotate", "Some photos couldn't be rotated:\n" +
                                "\n".join(f"{n}: {e}" for n, e in failed[:8]))
        self._update_info()
        return done > 0

    def rotate_selected(self, clockwise: bool = True) -> None:
        metas = self._selected()
        if not metas:
            self.ctx.set_status("Select one or more photos first.")
            return
        self._rotate(metas, clockwise)

    def straighten_current(self, m: Optional[PhotoMeta] = None, angle: Optional[float] = None) -> bool:
        """Open the Straighten window for one photo (or apply `angle` directly)."""
        m = m or self._current()
        if m is None:
            self.ctx.set_status("Select a photo first.")
            return False
        if self._needs_drive("straighten photos"):
            return False
        if m.kind != "image":
            self.ctx.set_status("Only photos can be straightened, not videos.")
            return False
        if angle is None:
            try:
                preview = pil_to_qimage(imaging.load_scaled(m.path, 1600))
            except Exception as e:
                QMessageBox.warning(self, "Straighten", f"Couldn't open {m.name}: {e}")
                return False
            dlg = StraightenDialog(preview, m.name, self)
            if not dlg.exec():
                return False
            angle = dlg.angle()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            where = edit.straighten(m.path, angle)
            self._after_edit(m)
        except (edit.EditError, OSError) as e:
            QMessageBox.warning(self, "Straighten", f"Couldn't straighten {m.name}:\n{e}")
            return False
        except Exception as e:
            log.exception("Straighten failed for %s", m.path)
            QMessageBox.warning(self, "Straighten", f"Couldn't straighten {m.name}:\n{e}")
            return False
        finally:
            QApplication.restoreOverrideCursor()
        self.ctx.set_status(f"{m.name} straightened by {angle:+.1f}°. The original is in {where}.")
        self._update_info()
        return True

    # ================================================================ deleting
    def release_videos(self) -> None:
        """Let go of any video file being shown, so it can be moved or deleted."""
        self._side_video_timer.stop()
        for player in (self.side_player, self.viewer.player):
            if player is not None:
                player.release()

    def _forget(self, paths: List[str]) -> None:
        for p in paths:
            self.items.pop(p, None)
            self.thumbs.forget(p)
            self.delegate.drop(p)
            self.book_sources.discard(p)
        self.catalog.remove(paths)
        self.faces_gone(paths)

    def delete_rejected(self, confirm: bool = True) -> int:
        """Move everything marked Reject to the Recycle Bin. Returns how many were removed."""
        rejected = [m for m in self.items.values() if m.flag == -1]
        if not rejected:
            if confirm:
                QMessageBox.information(self, "Photos", "Nothing is marked Reject.")
            return 0
        if self._needs_drive("delete photos"):
            return 0
        self.release_videos()
        size = human_size(sum(m.size for m in rejected))
        use_bin = ops.recycle_bin_available()
        where = ("the Recycle Bin, where you can restore them if you change your mind" if use_bin
                 else f"a '{ops.TRASH_DIR_NAME}' folder inside this library (the Recycle Bin "
                      "helper isn't installed), where you can check them before deleting for good")
        if confirm:
            answer = QMessageBox.question(
                self, "Delete rejected photos",
                f"Move {len(rejected):,} rejected files ({size}) to {where}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return 0
        removed: List[str] = []
        failed: List[Tuple[str, str]] = []
        went = {"where": ""}
        fallback_dir = ops.new_trash_dir(self.root)

        def step(chunk: List[PhotoMeta]) -> None:
            r, f, w = ops.trash([m.path for m in chunk], use_recycle_bin=use_bin,
                                fallback_dir=fallback_dir)
            removed.extend(r)
            failed.extend(f)
            went["where"] = w

        run_chunked(self, f"Removing {len(rejected):,} files…", rejected, step)
        self._forget(removed)
        self._refresh(keep_view=True)
        self._library_changed(keep_view=True)
        msg = f"{len(removed):,} files moved to {went['where'] or 'the Recycle Bin'}."
        if failed:
            msg += f"\n\n{len(failed)} could not be removed (they are still marked Reject):\n"
            msg += "\n".join(f"{os.path.basename(p)}: {e}" for p, e in failed[:8])
        if confirm:
            QMessageBox.information(self, "Photos", msg)
        self.ctx.set_status(msg.splitlines()[0])
        self.last_delete_report = (removed, failed, went["where"])
        return len(removed)

    # ================================================================ moving
    def move_selected(self, dest: str = "") -> None:
        metas = self._selected()
        if not metas:
            self.ctx.set_status("Select one or more photos first.")
            return
        if self._needs_drive("move photos"):
            return
        if not dest:
            dest = QFileDialog.getExistingDirectory(self, f"Move {len(metas):,} files to…",
                                                    self.settings.get("last_move", self.root))
        if not dest:
            return
        dest = os.path.normpath(dest)
        self.settings.set("last_move", dest)
        self.release_videos()
        moved: List[Tuple[str, str]] = []
        failed: List[Tuple[str, str]] = []

        def step(chunk: List[PhotoMeta]) -> None:
            d, f = ops.move_to([m.path for m in chunk], dest)
            moved.extend(d)
            failed.extend(f)

        run_chunked(self, f"Moving {len(metas):,} files…", metas, step)
        root_prefix = self.root.rstrip(os.sep) + os.sep
        for old, new in moved:
            m = self.items.pop(old, None)
            self.thumbs.forget(old)
            self.delegate.drop(old)
            self.catalog.rename(old, new)
            self.faces_moved([(old, new)])
            if old in self.book_sources:
                self.book_sources.discard(old)
                self.book_sources.add(new)
            inside = new.startswith(root_prefix) and (
                self.subfolders.isChecked() or os.path.dirname(new) == self.root)
            if m is not None and inside:
                m.path = new
                try:
                    m.mtime = os.path.getmtime(new)
                except OSError:
                    pass
                self.items[new] = m
        if moved:
            new_paths = {n for _, n in moved}
            self.catalog.upsert_many([m for m in self.items.values() if m.path in new_paths])
        self._refresh(keep_view=True)
        msg = f"{len(moved):,} files moved to {dest}."
        if failed:
            msg += f" {len(failed)} failed."
            QMessageBox.warning(self, "Photos", "Some files couldn't be moved:\n" +
                                "\n".join(f"{os.path.basename(p)}: {e}" for p, e in failed[:8]))
        self.ctx.set_status(msg)
