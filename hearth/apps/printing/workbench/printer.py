"""Control of the printer over USB: move, heat, feed, level, and start prints that are on the memory card.

Uses the serial link from tronxy-usb (MIT), written for Chitu firmware. Link adds what Tronxy's newer,
Marlin-based firmware (such as XY2PRO-2T1) needs.
"""

import os
import re
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "vendor"))
from tronxy_usb import link as tl  # noqa: E402
from tronxy_usb.config import Config  # noqa: E402
from tronxy_usb.sysutil import SleepInhibitor  # noqa: E402

LOG = Path(os.environ.get("WORKBENCH_LOGS") or Path(__file__).resolve().parent.parent) / "printer-log.txt"


def note(text):
    """Plain log beside the program, for working out what went wrong. Never allowed to get in the way."""
    try:
        if LOG.exists() and LOG.stat().st_size > 1_000_000:
            LOG.unlink()
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(text) + "\n")
    except OSError:
        pass


def usb_devices():
    """What Windows itself sees on USB, for when no serial port turns up."""
    if sys.platform != "win32":
        return []
    cmd = ("Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like 'USB\\*' } | "
           "ForEach-Object { $_.Status + ' | ' + $_.Class + ' | ' + $_.FriendlyName + ' | ' + $_.InstanceId }")
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, timeout=25, creationflags=0x08000000)
        return [ln.strip() for ln in p.stdout.decode("utf-8", "replace").splitlines() if ln.strip()]
    except (OSError, subprocess.SubprocessError):
        return []


_PlainSerial = tl.serial.Serial


class SteadySerial(_PlainSerial):
    """Uses the port the way Pronterface does: opened once, straight at the right speed, read a byte at a time with a
    0.25 s wait, nothing purged afterwards, and no Windows write timeout.
    Some CH340 chips refuse a speed the port already has ("not functioning"), so then go in by way of another speed."""

    def __init__(self, port, baudrate=9600, **kw):
        kw["timeout"], kw["write_timeout"] = 0.25, None
        problem = None
        for first in (baudrate, 9600, 57600):
            try:
                super().__init__(port, first, **kw)
                if first != baudrate:
                    self.baudrate = baudrate
                return
            except tl.serial.SerialException as e:
                problem = e
                try:
                    self.close()
                except Exception:  # noqa: BLE001 - it never opened properly
                    pass
                if "not functioning" not in str(e) and "31)" not in str(e):
                    raise
                time.sleep(0.3)
        raise problem

    @property
    def in_waiting(self):
        return 1

    def reset_input_buffer(self):
        pass

    def write(self, data):
        # A stalled chip would block this for ever, and Stop with it, so give up after five seconds.
        stuck = threading.Event()

        def give_up():
            stuck.set()
            self.cancel_write()

        t = threading.Timer(5.0, give_up)
        t.daemon = True
        t.start()
        try:
            n = super().write(data)
        finally:
            t.cancel()
        if stuck.is_set():
            raise tl.serial.SerialTimeoutException("Write timeout")
        return n


tl.serial.Serial = SteadySerial
tl.LONG_CMDS = (*tl.LONG_CMDS, "M20", "M21", "M23", "M24", "M25", "M500", "M524", "M851", "M420")

LIMITS = {"X": 255.0, "Y": 255.0, "Z": 260.0}
NOZZLE_MAX, BED_MAX = 260, 110
MIN_FEED_TEMP = 180
IDLE_OFF_S = 30 * 60  # heaters go off after this long with nobody touching the controls


RE_FILE = re.compile(r"^(\S+\.(?:GCO\w*|GCODE|G))(?:\s+(\d+))?\s*(.*)$", re.I)
RE_BYTES = re.compile(r"SD printing byte (\d+)/(\d+)")
RE_OFFSET = re.compile(r"(?:M851|Probe[ _-]*(?:Z[ _-]*)?Offset).*?Z\s*:?\s*(-?\d+(?:\.\d+)?)", re.I)
RE_GRID = re.compile(r"^\s*\d+((?:\s+[+-]?\d+\.\d+){2,})\s*$")
PAPER = 0.1  # mm, ordinary printer paper


class Link(tl.PrinterLink):
    """Marlin habits: 'busy' lines while working, M114 answered on two lines, a bare ok after M115."""

    hook = staticmethod(lambda line: None)
    busy_until = 0.0
    _swallow = _pos_seen = False
    asked = 0.0  # when the printer was first asked something it has not answered yet, or 0
    since = heard = 0.0

    def quiet_for(self):
        """How long the printer has left something unanswered. Silence with nothing asked is normal."""
        return time.monotonic() - self.asked if self.asked and time.monotonic() > self.busy_until else 0.0

    def _write(self, line):
        # Pronterface never sends M115, and on this printer its long reply has twice been the last thing heard.
        # A temperature question proves the printer is there just as well.
        super()._write("M105" if line == "M115" else line)
        self.asked = self.asked or time.monotonic()

    def _reconnect(self):
        if self.heard:
            note(f"the link had been answering for {self.heard - self.since:.0f} s when it was lost")
        self.since = self.heard = self.asked = 0.0
        return super()._reconnect()

    def _handle_rx(self, line):
        self.heard = time.monotonic()
        self.since = self.since or self.heard
        try:
            self._handle_line(line)
        finally:
            self.asked = 0.0 if self.pending is None else time.monotonic()

    def _handle_line(self, line):
        p = self.pending
        if p is not None and p.kind == "ident" and tl.RE_TEMP.search(line):
            self._on_ident("FIRMWARE_NAME:Marlin (found by its temperature reply)")
            super()._handle_rx(line)
            return
        if "busy:" in line:
            self.busy_until = time.monotonic() + 4
            if p is not None and time.monotonic() - p.first < tl.LONG_MAX_S:
                p.t = time.monotonic()
            return
        if "FIRMWARE_NAME" in line:
            self._swallow = True
        elif line == "ok" and self._swallow:
            self._swallow = False
            return
        self.hook(line)
        m114 = p is not None and p.kind == "manual" and tl.first_cmd(p.cmd) == "M114"
        if m114 and tl.RE_POS.search(line) and not line.startswith("ok"):
            self._pos_seen = True
        super()._handle_rx(line)
        if m114 and line == "ok" and self._pos_seen and self.pending is p:
            self.pending, self._pos_seen = None, False

    def _send_next(self, last_poll):
        # Pronterface asks for temperatures every 30 s. Do the same when cold, sooner with a heater on or a reply missing.
        self.cfg.poll_interval_s = 5.0 if self.heat_maybe_on or self.asked else 30.0
        if time.monotonic() < self.busy_until and self.prio.empty() and self.heat_state != "pending":
            return False  # do not stack temperature queries on a printer that is waiting for heat
        return super()._send_next(last_poll)


class Printer:
    def __init__(self):
        self.lock = threading.RLock()
        self.awake = SleepInhibitor()
        self.log = deque(maxlen=200)
        self.log_n = 0
        self.temps = None
        self.temp_time = 0.0
        self.pos = None
        self.homed = False
        self.want = {"nozzle": 0, "bed": 0}
        self.last_touch = time.monotonic()
        self._ports_seen, self._usb_seen, self._usb_time = None, [], 0.0
        self._reset_card()
        self.link = Link(Config(), on_log=self._on_log, on_temp=self._on_temp, on_pos=self._on_pos,
                                   on_state=self._on_state)
        self.link.hook = self._on_line
        threading.Thread(target=self._watch, daemon=True).start()

    def _reset_card(self):
        self.files, self._listing = None, None
        self.opened = threading.Event()
        self.listed = threading.Event()
        self.open_ok = False
        self.no_card = False
        self.job = {"printing": False, "paused": False, "done": 0, "total": 0, "file": "", "ended": ""}
        self.offset, self.grid = None, []
        self._asked_job = False
        self._last_m27 = 0.0

    # ---- callbacks from the link's thread ----
    def _on_line(self, line):
        """Every line from the printer, before the link interprets it."""
        if "Begin file list" in line:
            self._listing = []
        elif "End file list" in line:
            self.files, self._listing = self._listing or [], None
            self.listed.set()
        elif self._listing is not None:
            m = RE_FILE.match(line)
            if m:
                self._listing.append({"id": m[1], "size": int(m[2] or 0), "name": m[3].strip() or m[1]})
        elif re.search(r"no media|no sd|sd init fail|volume.init failed", line, re.I):
            self.no_card = True
            self.listed.set()
        elif "open failed" in line:
            self.open_ok = False
            self.opened.set()
        elif "File selected" in line:
            self.open_ok = True
            self.opened.set()
        m = RE_BYTES.search(line)
        if m:
            self.job.update(printing=True, done=int(m[1]), total=int(m[2]))
        elif ("Not SD printing" in line and not self.job["paused"]) or "Done printing file" in line:
            if self.job["printing"]:
                self.job.update(printing=False, ended="finished")
                self.last_touch = time.monotonic()
                self._on_log("The print from the card has finished.", "info")
        m = RE_OFFSET.search(line)
        if m:
            self.offset = float(m[1])
        if "Bilinear" in line and "Grid" in line:
            self.grid = []
        m = RE_GRID.match(line)
        if m:
            self.grid.append([float(v) for v in m[1].split()])
        if re.search(r"probing failed|homing failed|kill|halted|thermal|mintemp|maxtemp", line, re.I):
            self._on_log(line, "err")

    def _on_log(self, text, kind):
        if kind == "tx" and text == "M27":
            return
        if str(text).startswith(("Firmware: Marlin", "Firmware unknown")):
            text, kind = "Connected. The printer is answering: " + (self.link.firmware_info or "")[:120], "info"
        self.log_n += 1
        note(f"{kind}: {text}")
        self.log.append({"n": self.log_n, "text": str(text)[:300], "kind": kind})

    def _on_temp(self, t, tt, b, bt):
        self.temps = {"nozzle": t, "nozzle_target": tt, "bed": b, "bed_target": bt}
        self.temp_time = time.monotonic()

    def _on_pos(self, x, y, z):
        self.pos = {"X": x, "Y": y, "Z": z}

    def _on_state(self, connected, printing, paused):
        if not connected or self.link.reconnecting or self.link.estopped:
            self.homed = False
            self.pos = None

    def _watch(self):
        while True:
            time.sleep(2)
            try:
                live = self.link.connected and self.link.firmware and not self.link.estopped and not self.link.reconnecting
                if live and self.link.idle and time.monotonic() > self.link.busy_until:
                    every = 5 if self.job["printing"] else 1e9
                    if not self._asked_job or time.monotonic() - self._last_m27 > every:
                        self._asked_job, self._last_m27 = True, time.monotonic()
                        self.link.send("M27")
                running = self.link.connected and self.job["printing"]
                hot = self.link.connected and any(self.want.values()) and not running
                self.awake.start("3D printer working") if hot or running else self.awake.stop()
                if hot and time.monotonic() - self.last_touch > IDLE_OFF_S:
                    self._on_log("Nobody has touched the controls for 30 minutes, so the heaters are going off.", "err")
                    self.heaters_off()
            except Exception as e:  # noqa: BLE001 - the watchdog must keep running
                self._on_log(f"Watchdog: {e}", "err")

    # ---- actions ----
    def ports(self):
        found = [{"port": p, "name": d, "likely": i == 0 and ("CH340" in d.upper() or "1A86" in d.upper())}
                for i, (p, d) in enumerate(tl.find_ports())]
        names = [p["name"] for p in found]
        if names != self._ports_seen:
            self._ports_seen = names
            note(f"serial ports: {names}")
        if not found and time.monotonic() - self._usb_time > 12:
            self._usb_time = time.monotonic()
            usb = usb_devices()
            if usb != self._usb_seen:
                self._usb_seen = usb
                note("no serial port. Windows' USB list:\n    " + "\n    ".join(usb or ["(nothing)"]))
        return found

    def usb_problem(self):
        """A USB device that is there but not working, in plain words, or an empty string."""
        for d in self._usb_seen:
            if "VID_1A86" in d.upper():
                return "Windows can see the printer but its CH340 driver is missing or stopped. Install CH341SER.EXE again."
            if "VID_0000" in d.upper() or "unknown usb device" in d.lower():
                return "Windows can see something on USB but cannot read it. Try another cable or another USB socket."
        return ""

    def connect(self, port):
        with self.lock:
            if self.link.connected:
                raise ValueError("Already connected.")
            self.temps, self.pos, self.homed, self.want = None, None, False, {"nozzle": 0, "bed": 0}
            self._reset_card()
            try:
                note(f"connecting to {port}")
                self.link.since = self.link.heard = self.link.asked = 0.0
                self.link.connect(port, 115200, LOG.with_name("printer-raw-log.txt"))
            except Exception as e:
                note(f"connect failed: {e!r}")
                if "Access is denied" in str(e):
                    raise ValueError(f"Another program is using {port}. Close Pronterface (or Cura), then press Connect.") from e
                if "not functioning" in str(e):
                    raise ValueError(f"Windows' USB driver would not start {port}. Unplug the USB cable, wait 5 seconds, plug it "
                                     "back in, press Look again, then Connect.") from e
                raise ValueError(f"Could not open {port}. Another program (Cura, for one) may be holding it. {e}") from e

    def disconnect(self):
        """Heaters off first. Returns False if the printer never confirmed it."""
        with self.lock:
            if not self.link.connected:
                return True
            if self.job["printing"]:  # the card print runs by itself: leave the heaters alone
                self.link.disconnect()
                self.awake.stop()
                return True
            must = self.link.heat_maybe_on or any(self.want.values())
            if must:
                self.link.switch_heaters_off()
            done = self.link.disconnect(10.0)
            self.want = {"nozzle": 0, "bed": 0}
            self.awake.stop()
            return done or not must

    def _ready(self, during_print=False):
        self.last_touch = time.monotonic()
        if not self.link.connected:
            raise ValueError("The printer is not connected.")
        if self.link.estopped:
            raise ValueError("Emergency stop is active. Switch the printer off and on, then reconnect.")
        if self.link.reconnecting:
            raise ValueError("The USB connection dropped. Waiting for it to come back.")
        if not self.link.firmware:
            raise ValueError("Still waiting for the printer to answer. Is it switched on?")
        if self.link.quiet_for() > 6:
            raise ValueError("The printer has stopped answering, so nothing was sent. If it does not come back, switch it off and on.")
        if self.job["printing"] and not during_print:
            raise ValueError("A print is running from the card. Stop it first.")

    def _send(self, *cmds):
        if not self.link.send(*cmds):
            raise ValueError("The printer is busy. Wait for the last command to finish.")

    def home(self, axes=""):
        with self.lock:
            self._ready()
            self._send("G28" if not axes else f"G28 {axes}0", "G90", "M114")
            if not axes:
                self.homed = True

    def jog(self, axis, mm):
        with self.lock:
            self._ready()
            if axis not in LIMITS or not -100 <= mm <= 100:
                raise ValueError("Not a valid move.")
            if not self.homed:
                raise ValueError("Home the printer first, so it knows where it is.")
            if self.pos is None:
                self._send("M114")
                raise ValueError("Still finding its position. Try again in a moment.")
            target = min(max(self.pos[axis] + mm, 0.0), LIMITS[axis])
            if axis == "Z" and mm < -1 and target < 5:  # no big steps towards the plate
                if self.pos["Z"] <= 5.01:
                    raise ValueError("The nozzle is close to the plate. Use steps of 1 mm or less from here.")
                target = 5.0
            if not self.link.move_to(axis, target, 360 if axis == "Z" else 3000):
                raise ValueError("The printer is busy. Wait for the last move to finish.")
            self.pos[axis] = target

    def set_temp(self, nozzle=None, bed=None):
        with self.lock:
            self._ready()
            if nozzle is not None:
                if not 0 <= nozzle <= NOZZLE_MAX:
                    raise ValueError(f"The nozzle can be set from 0 to {NOZZLE_MAX} °C.")
                self._send(f"M104 S{int(nozzle)}")
                self.want["nozzle"] = int(nozzle)
            if bed is not None:
                if not 0 <= bed <= BED_MAX:
                    raise ValueError(f"The bed can be set from 0 to {BED_MAX} °C.")
                self._send(f"M140 S{int(bed)}")
                self.want["bed"] = int(bed)

    def heaters_off(self):
        with self.lock:
            self.last_touch = time.monotonic()
            if not self.link.connected:
                raise ValueError("The printer is not connected. Use its own power switch.")
            if self.job["printing"]:
                raise ValueError("A print is running. Use Stop print, which switches the heaters off too.")
            if not self.link.switch_heaters_off():
                raise ValueError("Could not send that. Switch the printer off at its power switch.")
            self.want = {"nozzle": 0, "bed": 0}

    def feed(self, mm):
        with self.lock:
            self._ready()
            if not -100 <= mm <= 100:
                raise ValueError("Feed up to 100 mm at a time.")
            fresh = self.temps and time.monotonic() - self.temp_time < 15
            if not fresh or self.temps["nozzle"] < MIN_FEED_TEMP:
                raise ValueError(f"The nozzle must be at least {MIN_FEED_TEMP} °C before feeding filament.")
            self._send("M82", "G92 E0", f"G1 E{mm:g} F180")

    def fan(self, percent):
        with self.lock:
            self._ready()
            self._send(f"M106 S{round(min(max(percent, 0), 100) * 2.55)}" if percent > 0 else "M107")

    def motors_off(self):
        with self.lock:
            self._ready()
            self._send("M84")
            self.homed = False

    # ---- running the printer without its touchscreen ----
    def list_card(self):
        with self.lock:
            self._ready()
            self.no_card = False
            self.listed.clear()
            self._send("M21", "M20 L")
        if not self.listed.wait(20):
            raise ValueError("The printer did not answer about its card. Try again, or switch it off and on.")
        if self.no_card:
            raise ValueError("The printer cannot see a card. Push it fully in, then try again.")

    def start_card(self, fid):
        with self.lock:
            self._ready()
            f = next((f for f in self.files or [] if f["id"] == fid), None)
            if f is None:
                raise ValueError("Read the card again first.")
            self.opened.clear()
            self.open_ok = False
            self._send(f"M23 {fid}")
            if not self.opened.wait(8) or not self.open_ok:
                raise ValueError("The printer could not open that file, so nothing was started.")
            self.want = {"nozzle": 0, "bed": 0}
            self.homed = False
            self._send("M24")
            self.job.update(printing=True, paused=False, done=0, total=f["size"], file=f["name"], ended="")
            self._last_m27 = time.monotonic() + 10

    def pause_card(self, pause):
        with self.lock:
            self._ready(True)
            if not self.job["printing"]:
                raise ValueError("Nothing is printing from the card.")
            self._send("M25" if pause else "M24")
            self.job["paused"] = pause

    def stop_card(self):
        with self.lock:
            self._ready(True)
            if not self.job["printing"]:
                raise ValueError("Nothing is printing from the card.")
            self._send("M524")
            time.sleep(1.5)
            self.job.update(printing=False, paused=False, ended="stopped")
            self.link.switch_heaters_off()
            self.homed = False

    def level(self):
        with self.lock:
            self._ready()
            if not self.temps or self.temps["bed"] < 45:
                raise ValueError("Warm the bed first: set it to 60 °C and wait until it gets there.")
            self.grid = []
            self._send("G28", "G29", "M500", "M420 V", "G90", "G1 Z10 F360", "M114")
            self.homed = True

    def height_start(self, x, y):
        with self.lock:
            self._ready()
            self.offset = None
            self._send("M851", "G28", "G90", "G1 Z5 F360", f"G1 X{x:.1f} Y{y:.1f} F3000", "G1 Z3 F360", "M114")
            self.homed = True

    def height_change(self, how):
        with self.lock:
            self._ready()
            if not self.homed or self.pos is None or not self.link.idle:
                raise ValueError("Press Go to the middle first, and wait for it to stop.")
            if self.offset is None:
                raise ValueError("This printer did not report its height setting, so Workbench cannot change it.")
            h = self.pos["Z"]
            if how == "paper":
                if h > 2:
                    raise ValueError("Lower the nozzle until the paper just drags, then press this.")
                change = h - PAPER  # nozzle touches paper at h, so it sits that much too low
            else:
                if h > 0.001:
                    raise ValueError("Lower it to Z 0 first. Only use this if the paper is still loose there.")
                change = -0.2
            new = round(self.offset + change, 2)
            if not -10 < new < 10:
                raise ValueError("That setting would be out of range.")
            old = self.offset
            self.offset = None
            self._send("G1 Z5 F360", f"M851 Z{new:.2f}", "M500", "M851")
            self.homed = False
            return {"old": old, "new": new}

    def emergency(self):
        self.job.update(printing=False, paused=False)
        self.link.emergency()
        self.want = {"nozzle": 0, "bed": 0}

    def state(self):
        k = self.link
        return {
            "connected": k.connected, "firmware": k.firmware, "firmware_info": k.firmware_info[:200], "port": k.port,
            "silent": bool(k.connected and k.firmware and (k.reconnecting or k.quiet_for() > 6)),
            "estopped": k.estopped, "reconnecting": k.reconnecting, "heat_state": k.heat_state,
            "temps": self.temps, "temps_fresh": bool(self.temps) and time.monotonic() - self.temp_time < 40,
            "want": self.want, "pos": self.pos, "homed": self.homed, "busy": not k.idle,
            "files": self.files, "job": self.job, "offset": self.offset, "grid": self.grid,
            "log": list(self.log)[-60:],
        }
