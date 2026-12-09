"""Tiny JSON-backed settings store, namespaced per sub-app."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


class Settings:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._data: dict = {}
        try:
            if self.path.exists():
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            # A corrupt settings file must never stop the app starting.
            self._data = {}

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        if self._data.get(key) == value:
            return
        self._data[key] = value
        self.save()

    def scoped(self, prefix: str) -> "ScopedSettings":
        return ScopedSettings(self, prefix)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self._data, f, indent=2, sort_keys=True)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)


class ScopedSettings:
    """View of Settings where every key is prefixed with '<app id>.'"""

    def __init__(self, parent: Settings, prefix: str):
        self._parent = parent
        self._prefix = prefix + "."

    def get(self, key: str, default: Any = None) -> Any:
        return self._parent.get(self._prefix + key, default)

    def set(self, key: str, value: Any) -> None:
        self._parent.set(self._prefix + key, value)
