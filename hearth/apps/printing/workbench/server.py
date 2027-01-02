"""Tronxy Workbench: a small local web server that only this computer can reach, plus the window that shows it."""

import base64
import io
import json
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cards  # noqa: E402
import slicer  # noqa: E402
from library import Library  # noqa: E402
import testmodels  # noqa: E402
from printer import Printer, note  # noqa: E402

VERSION = "1.15"
PORT = int(os.environ.get("WORKBENCH_PORT", "8757"))
TOKEN = os.environ.get("WORKBENCH_TOKEN") or secrets.token_urlsafe(24)
HOME = Path(os.environ.get("WORKBENCH_HOME") or Path.home() / "Documents" / "Tronxy Workbench")
DESIGNS, PRINTS, WORK = HOME / "Designs", HOME / "Print files", HOME / "Working files"
SETTINGS = HOME / "settings.json"
DEFAULTS = {"plate_w": 235, "plate_d": 235, "plate_x": 10, "plate_y": 10, "price_per_kg": 18, "slicer_path": "", "plate_checked": False}
MAX_UPLOAD = 400 << 20
MODEL_TYPES = (".stl", ".3mf", ".obj", ".step", ".stp", ".amf")

printer = Printer()
library = Library(HOME / "Library")
kept = {}  # job id -> (part, version) in the library
jobs = {}  # job id -> path of the G-code
clients = {"n": 0, "last": time.monotonic(), "seen": False}
clients_lock = threading.Lock()
slice_lock = threading.Lock()
install_proc = {"p": None}


class Problem(Exception):
    """Something to tell the user in plain words."""


def load_settings():
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        return {**DEFAULTS, **{k: v for k, v in data.items() if k in DEFAULTS}}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save_settings(new):
    s = load_settings()
    for k in ("plate_w", "plate_d", "plate_x", "plate_y", "price_per_kg"):
        if k in new:
            v = float(new[k])
            top = 1000 if k == "price_per_kg" else 255
            if not 0 <= v <= top or (k in ("plate_w", "plate_d") and v < 50):
                raise Problem("One of those numbers is out of range.")
            s[k] = v
    if s["plate_x"] + s["plate_w"] > 255.01 or s["plate_y"] + s["plate_d"] > 255.01:
        raise Problem("Plate size plus its offset comes to more than the machine's 255 mm.")
    if "slicer_path" in new:
        p = str(new["slicer_path"]).strip().strip('"')
        if p and not (Path(p).is_file() and "prusa-slicer" in Path(p).name.lower()):
            raise Problem("Point this at prusa-slicer-console.exe.")
        s["slicer_path"] = p
    if new.get("plate_checked"):
        s["plate_checked"] = True
    HOME.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(s, indent=2), encoding="utf-8")
    return s


def clean_file_name(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", Path(name.replace("\\", "/")).name).strip(" .")
    return name[:120] or "design.stl"


def free_name(folder, name):
    p = folder / name
    n = 2
    while p.exists():
        p = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"
        n += 1
    return p


def is_stl(path):
    size = path.stat().st_size
    if size < 84:
        return False
    with open(path, "rb") as f:
        head = f.read(84)
    count = int.from_bytes(head[80:84], "little")
    return size >= 84 + 50 * count and count > 0 or head.lstrip().startswith(b"solid")


def as_stl(src):
    """The STL to show for a design. Other formats are converted once and kept in Working files."""
    if src.suffix.lower() == ".stl":
        if not is_stl(src):
            raise Problem("That STL file is empty or damaged.")
        return src
    exe = slicer.find_slicer(load_settings())
    if not exe:
        raise Problem("Opening this file type needs PrusaSlicer. Install it from the Settings page, or export the design as STL.")
    dst = WORK / f"{src.name}.{int(src.stat().st_mtime)}.stl"
    if not dst.is_file():
        slicer.convert_to_stl(exe, src, dst)
    return dst


def unpack_zip(data, only=None):
    """Thingiverse and friends hand out ZIPs. Keep the designs inside, ignore the pictures and text.
    `only` limits it to those files, by their full names in the ZIP."""
    names = []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            items = [i for i in z.infolist() if not i.is_dir() and Path(i.filename).suffix.lower() in MODEL_TYPES
                     and "__MACOSX" not in i.filename and (only is None or i.filename in only)][:60]
            if sum(i.file_size for i in items) > 2 * MAX_UPLOAD:
                raise Problem("The designs in that ZIP are too big to unpack here. Extract it in Windows and open one at a time.")
            for i in items:
                name = clean_file_name(i.filename)  # file name only, so nothing can land outside Designs
                body = z.read(i)
                same = DESIGNS / name
                p = same if same.is_file() and same.read_bytes() == body else free_name(DESIGNS, name)
                p.write_bytes(body)
                names.append(p.name)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as e:
        raise Problem("That ZIP is damaged or locked. Extract it in Windows and open the STL inside.") from e
    if not names:
        raise Problem("There are no 3D designs in that ZIP.")
    return names


def keep_design(name, data):
    """Put a design file in the Designs folder, unless the same one is there. Returns its path."""
    same = DESIGNS / name
    p = same if same.is_file() and same.read_bytes() == data else free_name(DESIGNS, name)
    p.write_bytes(data)
    try:
        as_stl(p)
    except Exception:
        p.unlink(missing_ok=True)
        raise
    return p


def add_downloads(request):
    """Put a file Hearth has downloaded into the parts library. Returns the parts added, and a
    sentence about any that couldn't be."""
    src = Path(request["file"])
    title = str(request.get("name") or src.stem).strip()
    picture = Path(request["picture"]).read_bytes() if request.get("picture") else b""
    if src.suffix.lower() == ".zip":
        names = unpack_zip(src.read_bytes(), request.get("only"))
    elif src.suffix.lower() in MODEL_TYPES:
        names = [keep_design(clean_file_name(src.name), src.read_bytes()).name]
    else:
        raise Problem("That isn't a 3D design. Use STL, 3MF, OBJ, STEP or a ZIP of them.")
    parts, problem = [], ""
    for name in names:
        label = title if len(names) == 1 else f"{title[:50]}: {Path(name).stem}"
        try:
            pid = library.add_design(label, as_stl(DESIGNS / name).read_bytes(), str(request.get("source") or ""), picture)
            parts.append({"id": pid, "name": library.read(pid)["name"]})
        except (Problem, ValueError, RuntimeError, OSError, subprocess.SubprocessError) as e:
            problem = f"{name}: {e}"
    if not parts:
        raise Problem(problem or "Nothing in that download could be used.")
    return {"parts": parts, "problem": problem}


def add_command(request_file):
    """`server.py add <file>`: used by Hearth. The answer is one line of JSON, and no window opens."""
    try:
        answer = add_downloads(json.loads(Path(request_file).read_text(encoding="utf-8")))
    except (Problem, ValueError, RuntimeError, OSError, subprocess.SubprocessError) as e:
        answer = {"parts": [], "problem": str(e)}
    print(json.dumps(answer))


def list_designs():
    if not DESIGNS.is_dir():
        return []
    fs = [p for p in DESIGNS.iterdir() if p.suffix.lower() in MODEL_TYPES and p.is_file()]
    return [{"name": p.name, "size": p.stat().st_size} for p in sorted(fs, key=lambda p: -p.stat().st_mtime)[:300]]


def add_job(path, name):
    jid = secrets.token_hex(6)
    jobs[jid] = Path(path)
    return {"job": jid, "name": name, "card_name": cards.safe_name(name), "size": Path(path).stat().st_size,
            **slicer.check_gcode(path, load_settings())}


def do_slice(stl, job):
    s = load_settings()
    exe = slicer.find_slicer(s)
    if not exe:
        raise Problem("PrusaSlicer is not installed yet. The Settings page can install it.")
    name = cards.safe_name(str(job.get("name", "print")))
    x0, y0, x1, y1 = slicer.print_area(s)
    try:
        ini = slicer.make_ini(job, s)
    except KeyError as e:
        raise Problem("Unknown setting.") from e
    with slice_lock:
        tmp_stl, tmp_ini, out = WORK / "current.stl", WORK / "current.ini", PRINTS / name
        tmp_stl.write_bytes(stl)
        tmp_ini.write_text(ini, encoding="utf-8")
        warnings = slicer.slice_stl(exe, tmp_stl, tmp_ini, out, ((x0 + x1) / 2, (y0 + y1) / 2))
        res = add_job(out, name)
    res["warnings"] = warnings[:4]
    return res


def open_folder(which):
    p = {"designs": DESIGNS, "prints": PRINTS, "library": library.folder}[which]
    p.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(p)  # noqa: S606 - our own folder


def install_slicer():
    if sys.platform != "win32":
        raise Problem("Automatic install works on Windows only.")
    if install_proc["p"] and install_proc["p"].poll() is None:
        raise Problem("The installer is already running. Look for its window.")
    if not shutil.which("winget"):
        raise Problem("Windows' installer tool (winget) is missing. Download PrusaSlicer from prusa3d.com instead.")
    install_proc["p"] = subprocess.Popen(["winget", "install", "-e", "--id", "Prusa3D.PrusaSlicer"],
                                         creationflags=subprocess.CREATE_NEW_CONSOLE)


def open_in_slicer():
    """Hand the current plate and settings to the full PrusaSlicer window."""
    exe = Path(slicer.find_slicer(load_settings()) or "")
    gui = exe.with_name("prusa-slicer.exe") if sys.platform == "win32" else exe
    if not gui.is_file() or not (WORK / "current.stl").is_file():
        raise Problem("Slice the design here first, then open it in PrusaSlicer.")
    subprocess.Popen([str(gui), "--load", str(WORK / "current.ini"), str(WORK / "current.stl")])


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = sys.platform != "win32"  # on Windows this would let two copies share the port


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Workbench"

    def log_message(self, *a):
        pass

    # ---- plumbing ----
    def _allowed(self, post):
        """Only our own page may talk to us: another website open in the browser must not be able to heat the printer."""
        if self.headers.get("Host", "") not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
            return False
        return not post or secrets.compare_digest(self.headers.get("X-Workbench", ""), TOKEN)

    def _send(self, code, body, ctype="application/json", extra=()):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path, ctype=None):
        self._send(200, Path(path).read_bytes(), ctype or mimetypes.guess_type(str(path))[0] or "application/octet-stream")

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_UPLOAD:
            self.close_connection = True
            raise Problem("That file is over 400 MB.")
        return self.rfile.read(n)

    def _json(self):
        data = json.loads(self._body() or b"{}")
        if not isinstance(data, dict):
            raise Problem("Bad request.")
        return data

    def _run(self, fn):
        try:
            fn()
        except (Problem, ValueError) as e:
            self._send(400, {"error": str(e)})
        except FileExistsError as e:
            self._send(409, {"error": f"{e} is already on the card.", "exists": True})
        except subprocess.TimeoutExpired:
            self._send(400, {"error": "That took over 15 minutes, so it was stopped. The model may be too detailed."})
        except (ConnectionError, BrokenPipeError):
            pass
        except (OSError, RuntimeError) as e:
            self._send(500, {"error": str(e)})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self._send(500, {"error": f"Something went wrong: {e}"})

    def do_GET(self):
        if not self._allowed(False):
            self._send(403, {"error": "Not allowed"})
            return
        self._run(self._get)

    def do_POST(self):
        if not self._allowed(True):
            self.close_connection = True
            self._send(403, {"error": "This page is out of date. Close it and start the program again."})
            return
        self._run(self._post)

    # ---- GET ----
    def _get(self):
        path = unquote(self.path.split("?", 1)[0])
        if path == "/":
            html = (HERE / "static" / "index.html").read_text(encoding="utf-8").replace("__TOKEN__", TOKEN).replace("__VERSION__", VERSION)
            self._send(200, html.encode(), "text/html; charset=utf-8")
        elif path == "/api/events":
            self._events()
        elif path == "/api/setup":
            s = load_settings()
            self._send(200, {
                "settings": s, "area": slicer.print_area(s), "plate": slicer.plate_rect(s), "slicer": slicer.find_slicer(s),
                "materials": {k: {x: m[x] for x in ("name", "first", "other", "bed", "note")} for k, m in slicer.MATERIALS.items()},
                "quality": slicer.QUALITY, "strength": slicer.STRENGTH, "pace": slicer.PACE, "home": str(HOME), "designs": list_designs()})
        elif path == "/api/cards":
            self._send(200, cards.list_cards())
        elif path == "/api/library":
            self._send(200, library.parts())
        elif path.startswith("/api/library/") and path.count("/") == 4:
            _, _, _, pid, what = path.split("/")
            files = {"model": ("model.stl", "model/stl"), "picture": ("picture.png", "image/png")}
            if what not in files or not (library.path(pid) / files[what][0]).is_file():
                self._send(404, {"error": "Not in the library."})
                return
            self._file(library.path(pid) / files[what][0], files[what][1])
        elif path == "/api/ports":
            found = printer.ports()
            self._send(200, {"ports": found, "problem": "" if found else printer.usb_problem()})
        elif path.startswith("/api/design/"):
            name = clean_file_name(path[len("/api/design/"):])
            p = DESIGNS / name
            if not p.is_file():
                raise Problem("That design is no longer in the folder.")
            self._file(as_stl(p), "model/stl")
        elif path.startswith("/api/test/"):
            x0, y0, x1, y1 = slicer.print_area(load_settings())
            make = {"first-layer": lambda: testmodels.first_layer(min(x1 - x0, y1 - y0) - 6),
                    "cube": testmodels.cube, "steps": testmodels.step_block,
                    "heart": lambda: (HERE / "models" / "heart.stl").read_bytes(),
                    "celtic": lambda: (HERE / "models" / "celtic-heart.stl").read_bytes()}.get(path[len("/api/test/"):])
            if not make:
                raise Problem("No such test.")
            self._send(200, make(), "model/stl")
        elif path.startswith("/api/gcode/"):
            p = jobs.get(path[len("/api/gcode/"):])
            if not p or not p.is_file():
                raise Problem("That print file is gone. Slice it again.")
            self._file(p, "text/plain; charset=utf-8")
        else:
            f = (HERE / "static" / path.lstrip("/")).resolve()
            if (HERE / "static") not in f.parents or not f.is_file():
                self._send(404, {"error": "Not found"})
                return
            types = {".js": "text/javascript", ".css": "text/css", ".html": "text/html; charset=utf-8"}
            self._file(f, types.get(f.suffix))

    def _events(self):
        """Printer state once a second. The open connection also tells us the window is still there."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.close_connection = True
        with clients_lock:
            clients["n"] += 1
            clients["seen"] = True
        try:
            while True:
                self.wfile.write(b"data: " + json.dumps(printer.state()).encode() + b"\n\n")
                self.wfile.flush()
                time.sleep(1)
        except (OSError, ValueError):
            pass
        finally:
            with clients_lock:
                clients["n"] -= 1
                clients["last"] = time.monotonic()

    # ---- POST ----
    def _post(self):
        path = self.path
        if path == "/api/import":
            name = clean_file_name(unquote(self.headers.get("X-Filename", "design.stl")))
            data, ext = self._body(), Path(name).suffix.lower()
            if ext in (".gcode", ".gco", ".g"):
                p = PRINTS / cards.safe_name(name)
                p.write_bytes(data)
                self._send(200, {"kind": "gcode", **add_job(p, p.name)})
            elif ext == ".zip":
                self._send(200, {"kind": "zip", "names": unpack_zip(data)})
            elif ext in MODEL_TYPES:
                self._send(200, {"kind": "design", "name": keep_design(name, data).name})
            else:
                raise Problem(f"Cannot open {ext or 'that'} files. Use STL, 3MF, OBJ, STEP, ZIP or G-code.")
        elif path == "/api/slice":
            job = json.loads(base64.b64decode(self.headers.get("X-Job", "")))
            self._send(200, do_slice(self._body(), job))
        elif path == "/api/slicer/open":
            open_in_slicer()
            self._send(200, {})
        elif path == "/api/slicer/install":
            install_slicer()
            self._send(200, {})
        elif path == "/api/folder":
            open_folder(self._json().get("which", "designs"))
            self._send(200, {})
        elif path == "/api/settings":
            self._send(200, save_settings(self._json()))
        elif path == "/api/cards/copy":
            d = self._json()
            p = jobs.get(d.get("job"))
            if not p or not p.is_file():
                raise Problem("That print file is gone. Slice it again.")
            chk = slicer.check_gcode(p, load_settings())
            if not chk["ok"]:
                raise Problem("This file failed its checks, so it was not copied.")
            if d.get("self"):
                if not load_settings()["plate_checked"]:
                    raise Problem("Measure the plate first (Settings, Print plate). Levelling needs its real size.")
                name = cards.write_self(d.get("root"), src=p, plate=slicer.plate_rect(load_settings()))
            else:
                name = cards.copy_to_card(p, d.get("root"), d.get("name") or p.name, bool(d.get("replace")))
            if d["job"] in kept:
                library.printed(*kept[d["job"]], "self-starting" if d.get("self") else "card")
            self._send(200, {"name": name})
        elif path == "/api/library/save":
            meta = json.loads(base64.b64decode(self.headers.get("X-Part", "")))
            p = jobs.get(meta.get("job"))
            if not p or not p.is_file():
                raise Problem("That print file is gone. Prepare it again.")
            pid, ver = library.save(p, self._body(), meta, slicer.check_gcode(p, load_settings()))
            kept[meta["job"]] = (pid, ver)
            self._send(200, {"id": pid, "v": ver})
        elif path.startswith("/api/library/picture/"):
            library.picture(path[len("/api/library/picture/"):], self._body())
            self._send(200, {})
        elif path == "/api/library/load":
            d = self._json()
            part = library.read(d.get("id"))
            r = add_job(library.gcode(part["id"], d.get("v")), part["name"])
            kept[r["job"]] = (part["id"], int(d["v"]))
            self._send(200, r)
        elif path == "/api/library/update":
            d = self._json()
            self._send(200, library.update(d.get("id"), d))
        elif path == "/api/library/remove":
            library.remove(self._json().get("id"))
            self._send(200, {})
        elif path == "/api/cards/self":
            d = self._json()
            root, kind = d.get("root"), d.get("kind")
            if kind == "test":
                cards.write_self(root, cards.self_test())
            elif kind == "full":
                cards.write_self(root, cards.self_full())
            elif kind == "measure":
                cards.write_self(root, cards.self_measure())
            elif kind == "load" and d.get("material") in slicer.MATERIALS:
                cards.write_self(root, cards.self_load(slicer.MATERIALS[d["material"]]["first"]))
            elif kind == "remove":
                cards.remove_self(root)
            else:
                raise Problem("Unknown card file.")
            self._send(200, {})
        elif path == "/api/cards/eject":
            cards.eject(self._json().get("root"))
            self._send(200, {})
        elif path.startswith("/api/printer/"):
            self._printer(path.rsplit("/", 1)[1], self._json())
        elif path == "/api/quit":
            self._send(200, {})
            threading.Thread(target=shutdown, daemon=True).start()
        else:
            self._send(404, {"error": "Not found"})

    def _printer(self, what, d):
        res = {}
        if what == "connect":
            printer.connect(str(d["port"]))
        elif what == "disconnect":
            res["safe"] = printer.disconnect()
        elif what == "home":
            axes = d.get("axes", "")
            if axes not in ("", "X", "Y", "Z"):
                raise Problem("Bad axis.")
            printer.home(axes)
        elif what == "jog":
            printer.jog(d["axis"], float(d["mm"]))
        elif what == "temp":
            printer.set_temp(d.get("nozzle"), d.get("bed"))
        elif what == "cool":
            printer.heaters_off()
        elif what == "feed":
            printer.feed(float(d["mm"]))
        elif what == "fan":
            printer.fan(float(d["percent"]))
        elif what == "motors":
            printer.motors_off()
        elif what == "card":
            printer.list_card()
        elif what == "print":
            printer.start_card(str(d["id"]))
        elif what in ("pause", "resume"):
            printer.pause_card(what == "pause")
        elif what == "stopprint":
            printer.stop_card()
        elif what == "level":
            printer.level()
        elif what == "height":
            x0, y0, x1, y1 = slicer.plate_rect(load_settings())
            printer.height_start((x0 + x1) / 2, (y0 + y1) / 2)
        elif what == "setheight":
            res = printer.height_change("paper" if d.get("how") == "paper" else "lower")
        elif what == "stop":
            printer.emergency()
        else:
            raise Problem("Unknown command.")
        self._send(200, res)


def shutdown():
    time.sleep(0.3)
    try:
        if not printer.disconnect():
            print("\n*** The printer did not confirm its heaters are off. Switch it off at its power switch. ***\n")
            time.sleep(20)
    finally:
        os._exit(0)


def watch_window():
    """Close down (heaters first) once the window has been gone for 20 seconds."""
    started = time.monotonic()
    while True:
        time.sleep(2)
        with clients_lock:
            gone = clients["n"] == 0 and time.monotonic() - clients["last"] > 20
            seen = clients["seen"]
        if gone and (seen or time.monotonic() - started > 180):
            shutdown()


def open_window(url):
    if sys.platform == "win32":
        for root in filter(None, (os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"))):
            for sub in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
                exe = Path(root) / sub
                if exe.is_file():
                    subprocess.Popen([str(exe), f"--app={url}", "--window-size=1360,880"])
                    return
    webbrowser.open(url)


def main():
    for p in (DESIGNS, PRINTS, WORK):
        p.mkdir(parents=True, exist_ok=True)
    library.add_starters(HERE / "starter")
    if len(sys.argv) == 3 and sys.argv[1] == "add":
        add_command(sys.argv[2])
        return
    where = sys.argv[1] if len(sys.argv) > 1 and re.fullmatch(r"(library|part=[a-z0-9-]+|again=[a-z0-9-]+)", sys.argv[1]) else ""
    url = f"http://127.0.0.1:{PORT}/" + (f"#{where}" if where else "")
    try:
        srv = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        print("Tronxy Workbench is already running. Opening its window.")
        open_window(url)
        return
    if not os.environ.get("WORKBENCH_NO_WINDOW"):
        threading.Timer(0.6, open_window, [url]).start()
        threading.Thread(target=watch_window, daemon=True).start()
    note(f"---- Workbench {VERSION} started, Python {sys.version.split()[0]}")
    print(f"Tronxy Workbench {VERSION} is running at {url}")
    print("Closing its window switches the heaters off and stops this program.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        shutdown()


if __name__ == "__main__":
    main()
