"""Finding, writing and ejecting the memory card."""

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def _windows_drives():
    import ctypes

    k = ctypes.windll.kernel32
    k.SetErrorMode(1)  # no "insert a disk" boxes for empty card readers
    mask, out = k.GetLogicalDrives(), []
    for i in range(26):
        if not mask >> i & 1:
            continue
        root = f"{chr(65 + i)}:\\"
        if k.GetDriveTypeW(ctypes.c_wchar_p(root)) != 2:  # removable only: never offer the laptop's own disks
            continue
        label, fs = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
        if not k.GetVolumeInformationW(ctypes.c_wchar_p(root), label, 261, None, None, None, fs, 261):
            continue  # reader with no card in it
        out.append((root, label.value, fs.value))
    return out


def _linux_drives():
    """For testing: a folder named in WORKBENCH_FAKE_CARD stands in for a card."""
    p = os.environ.get("WORKBENCH_FAKE_CARD")
    return [(p, "TESTCARD", "FAT32")] if p and Path(p).is_dir() else []


def list_cards():
    cards = []
    for root, label, fs in _windows_drives() if sys.platform == "win32" else _linux_drives():
        try:
            u = shutil.disk_usage(root)
            files = sorted(
                ({"name": p.name, "size": p.stat().st_size, "time": p.stat().st_mtime}
                 for p in Path(root).iterdir() if p.suffix.lower() in (".gcode", ".gco", ".g") and p.is_file()),
                key=lambda f: -f["time"])
        except OSError:
            continue
        cards.append({"root": root, "label": label or "Card", "fs": fs, "free": u.free, "total": u.total, "files": files[:200],
                      "fs_ok": fs.upper() in ("FAT32", "FAT"),
                      "self": any(f["name"].lower() == SELF for f in files)})
    return cards


def safe_name(name):
    """Short, plain name the printer's screen can show and open."""
    stem = re.sub(r"\.(gcode|gco|g|stl|3mf|obj|step|stp|amf)$", "", name, flags=re.I)
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", stem).strip("_-")[:28].strip("_-")
    return (stem or "print") + ".gcode"


def _digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# Files called auto0.g are run by the printer's own firmware (Marlin 2.0.9.2) when it is switched on with the card in.
SELF = "auto0.g"
SELF_HEAD = [
    "; Self-starting file made by Tronxy Workbench",
    "M413 S0 ; no power-cut resume, so switching off really is a stop",
    "M300 S880 P300",
    "G4 S10 ; ten seconds to switch off if this was not wanted",
    "M300 S880 P300",
]


def self_test():
    """Moves only. Never heats."""
    return SELF_HEAD + ["G21", "G90", "G28", "G1 Z20 F360", "G1 X100 F3000", "G1 X160 F3000", "M400",
                        "M300 S880 P200", "G4 P200", "M300 S1175 P200", "G4 P200", "M300 S1480 P400", "M84"]


def _beeps(n):
    return ["M400"] + ["M300 S1175 P200", "G4 P300"] * n


def self_full():
    """Test each part in turn, beeping the stage number after each. Warms the bed to 45 and the nozzle to 100, then cools.
    The firmware halts by itself, heaters off, if homing fails or a heater does not warm up, so silence marks the fault."""
    return SELF_HEAD + ["G21", "G90", "M104 S0", "M140 S0", "M107",
                        "G28"] + _beeps(1) + [
                        "G1 Z20 F360", "G1 X20 Y20 F3000", "G1 X235 F3000", "G1 Y235 F3000", "G1 X20 F3000", "G1 Y20 F3000",
                        "G1 X127.5 Y127.5 F3000", "G1 Z80 F360", "G1 Z30 F360"] + _beeps(2) + [
                        "M106 S255", "G4 S10", "M107"] + _beeps(3) + [
                        "M190 S45", "M140 S0"] + _beeps(4) + [
                        "M109 S100", "M104 S0"] + _beeps(5) + [
                        "G28"] + _beeps(6) + [
                        "G1 Z30 F360", "M400", "M104 S0", "M140 S0", "M107", "M300 S1480 P1500", "M84"]


def self_measure():
    """Hold the nozzle 5 mm above the exact middle of the travel for five minutes, to measure the plate from. Never heats."""
    return SELF_HEAD + ["G21", "G90", "M84 S900", "G28", "G1 Z10 F360", "G1 X127.5 Y127.5 F3000", "G1 Z5 F360", "M400",
                        "M300 S1175 P600", "G4 S300 ; time to measure", "M300 S1480 P600", "G1 Z30 F360", "M400", "M84"]


def _long(n):
    return ["M400"] + ["M300 S1175 P700", "G4 P400"] * n


def self_load(temp):
    """Change filament. Old plastic will only come out hot, so: heat enough to melt PLA or PETG, ease the old filament
    forward and back it out, give five minutes to swap it by hand, then feed the new one through and cool."""
    if not 180 <= temp <= 250:
        raise ValueError("That is not a sensible loading temperature.")
    hot = max(temp, 230)
    return SELF_HEAD + ["M412 S0 ; ignore the filament sensor while loading", "G21", "G90", "M84 S900", "G28", "G1 Z60 F360", "M400",
                        f"M104 S{hot}", f"M109 S{hot}", "G4 S20 ; let the old plastic soften right through"] + _long(1) + [
                        "M83", "G92 E0", "G1 E10 F120", "G1 E-80 F1200", "M400",
                        "M18 E0 ; let the filament be moved by hand"] + _long(2) + [
                        "G4 S300 ; time to pull the old out and push the new in"] + _long(3) + [
                        "G92 E0", "G1 E80 F150", "M400", f"M104 S{temp}", "G92 E0", "G1 E20 F150", "M400", "G92 E0", "M82",
                        "M104 S0", "M140 S0", "M107", "M300 S1480 P2000", "M84"]


def self_level(gcode, plate):
    """Warm the bed, home and measure 16 points, ready for the print that follows. Nothing is saved in the printer."""
    code = [ln.split(";", 1)[0].strip() for ln in gcode.splitlines()]
    if any(re.match(r"G29\b", ln) for ln in code):
        return []  # the file already levels
    bed = next((float(m[1]) for ln in code if (m := re.match(r"M1[49]0\b.*?S(\d+(?:\.\d+)?)", ln)) and float(m[1]) > 0), 0)
    if bed > 100:
        raise ValueError("That bed temperature is too high to level at.")
    # The sensor must stay 20 mm inside the plate, and within what it can reach (it sits 38.5 mm left of the nozzle).
    x0, y0, x1, y1 = plate
    left, right = max(x0 + 20, 20), min(x1 - 20, 216)
    front, back = max(y0 + 20, 20), min(y1 - 20, 235)
    if right - left < 60 or back - front < 60:
        raise ValueError("The plate size in Settings is too small to level.")
    warm = [f"M140 S{bed:g}", f"M190 S{bed:g} ; level with the bed at printing heat"] if bed else []
    return ["; --- home and level ---", "G21", "G90"] + warm + [
        "G28", f"G29 L{left:g} R{right:g} F{front:g} B{back:g}", "G1 Z10 F360", "M400",
        "M300 S1175 P200", "G4 P200", "M300 S1175 P200", "; --- print file ---"]


def write_self(root, lines=None, src=None, plate=None):
    """Put auto0.g on the card, from lines or from a print file with the self-start heading and levelling added."""
    if (lines is None) == (src is None):
        raise ValueError("Nothing to write.")
    if lines:
        body = "\n".join(lines) + "\n"
    else:
        gcode = Path(src).read_text(encoding="utf-8", errors="replace")
        body = "\n".join(SELF_HEAD + self_level(gcode, plate)) + "\n" + gcode
    fd, tmp = tempfile.mkstemp(suffix=".g")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(body)
        return copy_to_card(tmp, root, SELF, True)
    finally:
        os.unlink(tmp)


def remove_self(root):
    if not any(c["root"] == root for c in list_cards()):
        raise ValueError("That card is no longer there.")
    (Path(root) / SELF).unlink(missing_ok=True)


def copy_to_card(src, root, name, replace=False):
    card = next((c for c in list_cards() if c["root"] == root), None)
    if card is None:
        raise ValueError("That card is no longer there. Push it back in and try again.")
    name = SELF if name == SELF else safe_name(name)
    dst = Path(root) / name
    if dst.exists() and not replace:
        raise FileExistsError(name)
    size = Path(src).stat().st_size
    if card["free"] < size + (1 << 20):
        raise ValueError("There is not enough room on the card.")
    tmp = Path(root) / "~copying.tmp"
    try:
        with open(src, "rb") as a, open(tmp, "wb") as b:
            shutil.copyfileobj(a, b, 1 << 20)
            b.flush()
            os.fsync(b.fileno())
        if _digest(src) != _digest(tmp):
            raise OSError("The copy on the card does not match. The card may be failing, so try another one.")
        os.replace(tmp, dst)
    except PermissionError as e:
        raise ValueError("The card is write-protected. Check the lock slider on the SD adapter.") from e
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    return name


def eject(root):
    if not any(c["root"] == root for c in list_cards()):
        raise ValueError("That card is no longer there.")
    if sys.platform != "win32":
        return
    letter = root[0].upper()
    if not letter.isalpha():
        raise ValueError("Not a card.")
    cmd = f"(New-Object -ComObject Shell.Application).Namespace(17).ParseName('{letter}:').InvokeVerb('Eject'); Start-Sleep -Seconds 2"
    subprocess.run(["powershell", "-NoProfile", "-Command", cmd], creationflags=0x08000000, timeout=20)
    if any(c["root"] == root for c in list_cards()):
        raise ValueError("Windows is still using the card. Close any window showing it, then try again.")
