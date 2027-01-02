"""The parts library: every part printed or saved, with its picture, design, settings and history.

One folder per part inside Library, so the files can be browsed or backed up in Windows:
part.json (everything known about it), model.stl (the design), v1.gcode, v2.gcode ... (one per set of settings), picture.png.
A design that has only been downloaded so far has no v1.gcode, and an empty list of versions.
"""

import hashlib
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

lock = threading.RLock()
ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")
SETTINGS = ("material", "quality", "pace", "strength", "supports", "brim", "nozzle_shift")
PLACEMENT = ("quat", "scale", "copies")
FACTS = ("time", "grams", "height", "layers", "cost")


class Library:
    def __init__(self, folder):
        self.folder = Path(folder)

    # ---- reading ----
    def path(self, pid):
        if not ID.match(str(pid)):
            raise ValueError("That part is not in the library.")
        p = self.folder / pid
        if not (p / "part.json").is_file():
            raise ValueError("That part is not in the library.")
        return p

    def read(self, pid):
        return json.loads((self.path(pid) / "part.json").read_text(encoding="utf-8"))

    def parts(self):
        """Every part, the most recently used first. A damaged entry is skipped, not fatal."""
        out = []
        if self.folder.is_dir():
            for d in self.folder.iterdir():
                if ID.match(d.name) and (d / "part.json").is_file():
                    try:
                        out.append(json.loads((d / "part.json").read_text(encoding="utf-8")))
                    except (OSError, ValueError):
                        continue
        return sorted(out, key=lambda p: p.get("updated", ""), reverse=True)

    def gcode(self, pid, v):
        name = self._version(self.read(pid), v)["gcode"]
        p = self.path(pid) / Path(name).name
        if not p.is_file():
            raise ValueError("The saved print file for that part is missing. Open the design and prepare it again.")
        return p

    @staticmethod
    def _version(part, v):
        for x in part["versions"]:
            if x["v"] == int(v):
                return x
        raise ValueError("That set of settings is not in the library.")

    def _find(self, mark):
        return next((p for p in self.parts() if p.get("mark") == mark), None)

    # ---- writing ----
    def _new(self, name, mark, model):
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-") or "part"
        pid, n = slug, 2
        while (self.folder / pid).exists() or (self.folder / "Removed" / pid).exists():
            pid, n = f"{slug}-{n}", n + 1
        (self.folder / pid).mkdir(parents=True)
        if model:
            (self.folder / pid / "model.stl").write_bytes(model)
        return {"id": pid, "name": name, "mark": mark, "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "notes": "", "source": "", "model": bool(model), "versions": []}

    def add_design(self, name, model, source="", picture=b""):
        """Keep a design that hasn't been prepared yet: a part with no versions. One that's already
        here is brought to the front instead of being added twice. Returns its id."""
        with lock:
            mark = hashlib.sha256(model).hexdigest()[:16]
            part = self._find(mark) or self._new(str(name).strip()[:80] or "Part", mark, model)
            if not part["source"] and re.match(r"https?://", source):
                part["source"] = source[:500]
            if picture and not (self.folder / part["id"] / "picture.png").exists():
                (self.folder / part["id"] / "picture.png").write_bytes(picture)
            self._write(part)
            return part["id"]

    def _write(self, part):
        part["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        f = self.folder / part["id"] / "part.json"
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(part, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, f)
        return part

    def save(self, gcode_path, model, meta, facts):
        """Keep a prepared print. The same design goes in the same part; the same settings in the same version."""
        with lock:
            name = str(meta.get("name") or "Part").strip()[:80] or "Part"
            gcode = Path(gcode_path).read_bytes()
            mark = hashlib.sha256(model or gcode).hexdigest()[:16]
            part = self._find(mark) or self._new(name, mark, model)
            settings = {k: meta.get("settings", {}).get(k) for k in SETTINGS if k in meta.get("settings", {})}
            placement = {k: meta.get("placement", {}).get(k) for k in PLACEMENT if k in meta.get("placement", {})}
            same = next((x for x in part["versions"] if x["settings"] == settings and x["placement"] == placement), None)
            if not same:
                v = max((x["v"] for x in part["versions"]), default=0) + 1
                same = {"v": v, "settings": settings, "placement": placement, "gcode": f"v{v}.gcode", "prints": [], "result": ""}
                part["versions"].append(same)
            same["facts"] = {k: facts.get(k) for k in FACTS if facts.get(k) is not None}
            f = self.folder / part["id"] / same["gcode"]
            tmp = f.with_suffix(".tmp")
            tmp.write_bytes(gcode)
            os.replace(tmp, f)
            self._write(part)
            return part["id"], same["v"]

    def picture(self, pid, data):
        if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) > 4 << 20:
            raise ValueError("That picture could not be saved.")
        (self.path(pid) / "picture.png").write_bytes(data)

    def printed(self, pid, v, how):
        with lock:
            part = self.read(pid)
            self._version(part, v)["prints"].append({"when": time.strftime("%Y-%m-%dT%H:%M:%S"), "how": how})
            self._write(part)

    def update(self, pid, new):
        with lock:
            part = self.read(pid)
            if "name" in new and str(new["name"]).strip():
                part["name"] = str(new["name"]).strip()[:80]
            if "notes" in new:
                part["notes"] = str(new["notes"])[:4000]
            if "source" in new:
                link = str(new["source"]).strip()[:500]
                if link and not re.match(r"https?://", link):
                    raise ValueError("The web link should start with https://")
                part["source"] = link
            if "result" in new:
                if new["result"] not in ("", "good", "bad"):
                    raise ValueError("Unknown result.")
                self._version(part, new.get("v", 0))["result"] = new["result"]
            return self._write(part)

    def remove(self, pid):
        """Nothing is deleted: the folder moves into Library/Removed, where it can be dragged back."""
        with lock:
            src, bin_ = self.path(pid), self.folder / "Removed"
            bin_.mkdir(exist_ok=True)
            dst, n = bin_ / pid, 2
            while dst.exists():
                dst, n = bin_ / f"{pid}-{n}", n + 1
            shutil.move(str(src), str(dst))

    def add_starters(self, folder):
        """Parts that come with Workbench. Each is added once, and stays away if it has been removed."""
        if not Path(folder).is_dir():
            return
        with lock:
            seen_file = self.folder / "starters.json"
            try:
                seen = set(json.loads(seen_file.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                seen = set()
            for d in sorted(Path(folder).iterdir()):
                if d.name in seen or not (d / "part.json").is_file():
                    continue
                self.folder.mkdir(parents=True, exist_ok=True)
                if not (self.folder / d.name).exists():
                    shutil.copytree(d, self.folder / d.name)
                seen.add(d.name)
                seen_file.write_text(json.dumps(sorted(seen)), encoding="utf-8")
