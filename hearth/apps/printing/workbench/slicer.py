"""Turns a placed STL into G-code for the XY-2 Pro by driving PrusaSlicer, then checks the result."""

import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

BED_X, BED_Y, BED_Z = 255.0, 255.0, 260.0
NOZZLE_LIMIT = 260  # firmware ceiling is 275, but the hot end is PTFE-lined
BED_LIMIT = 110

# Speeds, retraction and the PETG temperatures follow a Cura file (garden_frog.gcode) known to print well on this machine.

MATERIALS = {
    "PLA": dict(name="PLA", first=210, other=205, bed_first=60, bed=60, fan_min=100, fan_max=100, fan_off_layers=1,
                speed=45, density=1.24, retract=4.5,
                note="The easy one. Start here."),
    "PETG": dict(name="PETG", first=230, other=230, bed_first=80, bed=80, fan_min=30, fan_max=50, fan_off_layers=3,
                 speed=45, density=1.27, retract=4.5,
                 note="Tougher and copes with more heat. Strings a little. Let the plate cool before removing."),
    "TPU": dict(name="TPU (flexible)", first=225, other=225, bed_first=45, bed=45, fan_min=50, fan_max=100, fan_off_layers=1,
                speed=20, density=1.21, retract=2.0,
                note="Slow, and awkward through a long feed tube. Pick a firmer grade (95A or harder)."),
    "ABS": dict(name="ABS", first=240, other=240, bed_first=100, bed=100, fan_min=0, fan_max=20, fan_off_layers=5,
                speed=40, density=1.04, retract=4.5,
                note="Warps on an open printer and gives off fumes. Needs an enclosure and ventilation."),
}
# Fast stays inside the printer's own limits (firmware: 150 mm/s, 800 mm/s2) and caps how much plastic the nozzle must melt.
FAST = {
    "PLA": dict(speed=90, flow=8, hotter=5, lift=0),
    "PETG": dict(speed=60, flow=6, hotter=0, lift=0.2),
    "TPU": dict(speed=25, flow=2.5, hotter=0, lift=0.2),
    "ABS": dict(speed=60, flow=7, hotter=0, lift=0.2),
}
PACE = {
    "careful": dict(name="Careful", note="Gentle speeds, as your first heart was printed."),
    "fast": dict(name="Fast", note="About 30% less time. With Draft layers as well, about 40% less."),
}
QUALITY = {
    "draft": dict(name="Draft", layer=0.28),
    "standard": dict(name="Standard", layer=0.20),
    "fine": dict(name="Fine", layer=0.12),
}
STRENGTH = {
    "light": dict(name="Light", walls=2, infill=10),
    "normal": dict(name="Normal", walls=3, infill=20),
    "strong": dict(name="Strong", walls=4, infill=45),
}


def plate_rect(settings):
    """(x0, y0, x1, y1) of the plate that really is on the bed, clamped to the machine's travel."""
    w = min(max(float(settings.get("plate_w", 235)), 50), BED_X)
    d = min(max(float(settings.get("plate_d", 235)), 50), BED_Y)
    x0 = min(max(float(settings.get("plate_x", (BED_X - w) / 2)), 0), BED_X - w)
    y0 = min(max(float(settings.get("plate_y", (BED_Y - d) / 2)), 0), BED_Y - d)
    return x0, y0, x0 + w, y0 + d


def print_area(settings):
    """Where models may go: plate less a 4 mm edge, and 8 mm at the front for the purge line."""
    x0, y0, x1, y1 = plate_rect(settings)
    return x0 + 4, y0 + 8, x1 - 4, y1 - 4


def find_slicer(settings):
    custom = settings.get("slicer_path") or ""
    if custom and Path(custom).is_file():
        return custom
    if sys.platform == "win32":
        roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)", "LOCALAPPDATA")]
        for root in filter(None, roots):
            for sub in ("Prusa3D/PrusaSlicer", "PrusaSlicer", "Programs/PrusaSlicer", "Programs/Prusa3D/PrusaSlicer"):
                exe = Path(root) / sub / "prusa-slicer-console.exe"
                if exe.is_file():
                    return str(exe)
        # portable or unusual installs, e.g. Prusa3D/PrusaSlicer-2.9.x/
        for root in filter(None, roots[:3]):
            for exe in Path(root).glob("Prusa*/**/prusa-slicer-console.exe"):
                return str(exe)
    return shutil.which("prusa-slicer-console") or shutil.which("prusa-slicer") or ""


def start_gcode(x0, y0, x1):
    a, b, y = x0 + 6, min(x0 + 126, x1 - 6), y0 + 3
    return "\n".join([
        "; --- XY-2 Pro start ---",
        "; No G29 here on purpose: the stock firmware applies the levelling saved from its own screen.",
        "G21", "G90", "M82", "M107",
        "M140 S[first_layer_bed_temperature]",
        "M190 S[first_layer_bed_temperature]",
        "G28",
        "G1 Z5 F360",
        f"G1 X{a:.1f} Y{y:.1f} F3600",
        "M104 S[first_layer_temperature]",
        "M109 S[first_layer_temperature]",
        "G92 E0",
        "G1 Z0.3 F360",
        f"G1 X{b:.1f} E12 F1200",
        f"G1 Y{y + 0.5:.1f} F3600",
        f"G1 X{a:.1f} E24 F1200",
        "G92 E0",
        "G1 Z2 F360",
        "; --- model ---",
    ])


def end_gcode(x0, y1):
    return "\n".join([
        "; --- XY-2 Pro end ---",
        "G92 E0",
        "G1 E-3 F2400",
        "G1 Z{min(max_layer_z + 10, 258)} F360",
        "M104 S0", "M140 S0", "M107",
        f"G1 X{x0 + 5:.1f} Y{min(y1, 250):.1f} F3600",
        "M84",
    ])


def make_ini(job, settings):
    """PrusaSlicer configuration for one job. Raises ValueError for settings out of range."""
    m = MATERIALS[job["material"]]
    q = QUALITY[job["quality"]]
    s = STRENGTH[job["strength"]]
    nozzle_shift = int(job.get("nozzle_shift", 0))
    if not -20 <= nozzle_shift <= 20:
        raise ValueError("Temperature adjustment must be within 20 °C.")
    first, other = m["first"] + nozzle_shift, m["other"] + nozzle_shift
    if max(first, other) > NOZZLE_LIMIT:
        raise ValueError(f"Nozzle temperature is limited to {NOZZLE_LIMIT} °C here.")
    infill = int(job.get("infill", s["infill"]))
    if not 0 <= infill <= 100:
        raise ValueError("Infill must be 0 to 100 %.")
    x0, y0, x1, y1 = plate_rect(settings)
    fast = FAST[job["material"]] if job.get("pace", "careful") == "fast" else None
    if job.get("pace", "careful") not in PACE:
        raise ValueError("Unknown speed setting.")
    v = fast["speed"] if fast else m["speed"]
    if fast:
        other += fast["hotter"]
    supports = job.get("supports", "none")
    layer = q["layer"]
    ini = {
        "printer_technology": "FFF",
        "gcode_flavor": "marlin",
        "bed_shape": f"{x0:g}x{y0:g},{x1:g}x{y0:g},{x1:g}x{y1:g},{x0:g}x{y1:g}",
        "max_print_height": f"{BED_Z:g}",
        "nozzle_diameter": "0.4",
        "filament_diameter": "1.75",
        "filament_type": job["material"] if job["material"] != "TPU" else "FLEX",
        "filament_density": m["density"],
        "filament_cost": float(settings.get("price_per_kg", 18)),
        "extrusion_multiplier": 1,
        "temperature": other, "first_layer_temperature": first,
        "bed_temperature": m["bed"], "first_layer_bed_temperature": m["bed_first"],
        "layer_height": layer, "first_layer_height": 0.24 if layer < 0.24 else 0.28,
        "min_layer_height": 0.08, "max_layer_height": 0.3,
        "perimeters": s["walls"],
        "top_solid_layers": max(4, math.ceil(0.8 / layer)), "bottom_solid_layers": max(3, math.ceil(0.6 / layer)),
        "fill_density": f"{infill}%",
        "fill_pattern": "gyroid" if infill < 100 else "rectilinear",
        "extrusion_width": 0.45, "first_layer_extrusion_width": 0.5,
        "external_perimeter_extrusion_width": 0.45, "perimeter_extrusion_width": 0.45,
        "infill_extrusion_width": 0.45, "solid_infill_extrusion_width": 0.45, "top_infill_extrusion_width": 0.4,
        "seam_position": "aligned",
        "perimeter_speed": v, "external_perimeter_speed": round(v * (2 / 3 if fast else 0.6)), "small_perimeter_speed": round(v * 0.5),
        "infill_speed": round(v * (1.2 if fast else 4 / 3)), "solid_infill_speed": v, "top_solid_infill_speed": round(v * 0.6),
        "support_material_speed": v, "support_material_interface_speed": round(v * 0.7),
        "bridge_speed": min(v, 30), "gap_fill_speed": round(v * 0.5),
        "first_layer_speed": min(20 if fast else 15, v), "travel_speed": 150 if fast else 75, "travel_speed_z": 6,
        "max_volumetric_speed": fast["flow"] if fast else 0,
        "default_acceleration": 800 if fast else 0,  # 0 leaves it to the printer's firmware
        "machine_limits_usage": "time_estimate_only",
        "machine_max_acceleration_x": "800,800", "machine_max_acceleration_y": "800,800",
        "machine_max_acceleration_z": "50,50", "machine_max_acceleration_e": "400,400",
        "machine_max_acceleration_extruding": "800,800" if fast else "500,500", "machine_max_acceleration_retracting": "400,400",
        "machine_max_feedrate_x": "150,150", "machine_max_feedrate_y": "150,150",
        "machine_max_feedrate_z": "6,6", "machine_max_feedrate_e": "120,120",
        "machine_max_jerk_x": "10,10", "machine_max_jerk_y": "10,10",
        "machine_max_jerk_z": "0.4,0.4", "machine_max_jerk_e": "5,5",
        "retract_length": m["retract"], "retract_speed": 45, "deretract_speed": 45,
        "retract_before_travel": 2, "retract_lift": fast["lift"] if fast else 0.2, "wipe": 1, "retract_layer_change": 0,
        "cooling": 1, "fan_always_on": 1 if m["fan_min"] else 0,
        "min_fan_speed": m["fan_min"], "max_fan_speed": m["fan_max"],
        "bridge_fan_speed": max(m["fan_max"], 30), "disable_fan_first_layers": m["fan_off_layers"],
        "slowdown_below_layer_time": 8 if fast else 12, "min_print_speed": 10,
        "skirts": 0,
        "brim_width": 6 if job.get("brim") else 0, "brim_separation": 0.1, "brim_type": "outer_only",
        "support_material": 0 if supports == "none" else 1,
        "support_material_auto": 1,
        "support_material_buildplate_only": 1 if supports == "plate" else 0,
        "support_material_threshold": 45,
        "support_material_style": "snug", "support_material_contact_distance": 0.2,
        "support_material_interface_layers": 2, "support_material_spacing": 2.5,
        "elefant_foot_compensation": 0.15,
        "gcode_resolution": 0.0125, "resolution": 0,
        "use_relative_e_distances": 0, "remaining_times": 0, "gcode_comments": 0, "binary_gcode": 0,
        "complete_objects": 0,
        "start_gcode": start_gcode(x0, y0, x1).replace("\n", "\\n"),
        "end_gcode": end_gcode(x0, y1).replace("\n", "\\n"),
        "layer_gcode": ";LAYER:[layer_num]",
    }
    return "".join(f"{k} = {val}\n" for k, val in ini.items())


def _hidden():
    """No console window flashing up on Windows."""
    return {"creationflags": 0x08000000} if sys.platform == "win32" else {}


def run_slicer(exe, args, timeout=900):
    env = dict(os.environ)
    p = subprocess.run([exe, *map(str, args)], capture_output=True, timeout=timeout, env=env, **_hidden())
    return p.returncode, (p.stdout + b"\n" + p.stderr).decode("utf-8", "replace")


def convert_to_stl(exe, src, dst):
    code, out = run_slicer(exe, ["--export-stl", "--dont-arrange", "--output", dst, src], 300)
    if not Path(dst).is_file() or Path(dst).stat().st_size < 100:
        raise RuntimeError("PrusaSlicer could not read that file. It may be empty or damaged. Try exporting it again as STL.")


def friendly_error(out):
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    text = " ".join(lines)
    if "outside of the print volume" in text or "No layers were detected" in text or "Nothing to print" in text:
        return "The model does not fit on the plate, or it has no thickness at this size."
    if "empty layer" in text.lower() or "floating" in text.lower() and not lines:
        return "Part of the model starts in mid-air. Lay it on a flat face or switch supports on."
    keep = [ln for ln in lines if re.search(r"error|fail|cannot|unknown|empty|invalid", ln, re.I)]
    return (keep or lines or ["No message was given."])[-1][:400]


def tidy_gcode(path):
    """Make the file plain enough for an old controller: no settings dump, no long comments,
    and numbers written 0.44 rather than .44."""
    path = Path(path)
    out, dumping = [], False
    keep = re.compile(r";\s*(?:filament|total filament|estimated printing time \(normal|---|TYPE:|LAYER:|No G29)", re.I)
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "prusaslicer_config = begin" in line:
            dumping = True
        if dumping or not line.strip():
            continue
        if line.startswith(";"):
            if keep.match(line):
                out.append(line[:90])
            continue
        code = line.split(";", 1)[0].rstrip()
        out.append(re.sub(r"([A-Z])(-?)\.(\d)", r"\g<1>\g<2>0.\3", code))
    path.write_text("; Made by Tronxy Workbench for the XY-2 Pro\n" + "\n".join(out) + "\n", encoding="ascii", errors="replace", newline="\n")


def slice_stl(exe, stl, ini_path, out_path, centre):
    out_path = Path(out_path)
    out_path.unlink(missing_ok=True)
    code, out = run_slicer(exe, ["--export-gcode", "--load", ini_path, "--center", f"{centre[0]:.3f},{centre[1]:.3f}",
                                 "--output", out_path, stl])
    if code != 0 or not out_path.is_file() or out_path.stat().st_size < 500:
        raise RuntimeError(friendly_error(out))
    tidy_gcode(out_path)
    warnings = [ln.strip() for ln in out.splitlines() if re.search(r"warning|floating|collaps|loose extrusion|low bed", ln, re.I)]
    return warnings


NUM = r"(-?\d*\.?\d+)"
RE_WORD = re.compile(r"([A-Z])\s*" + NUM)
# Commands the stock firmware is known to take in a print file.
KNOWN = {"G0", "G1", "G4", "G21", "G28", "G90", "G91", "G92", "M82", "M83", "M84", "M104", "M106", "M107", "M109", "M140",
         "M190", "M204", "M117", "M105", "M110", "M220", "M221", "T0"}


def check_gcode(path, settings):
    """Read a finished G-code file and report what it will do. Used on our own slices and on files from elsewhere."""
    x0, y0, x1, y1 = plate_rect(settings)
    pos = {"X": 0.0, "Y": 0.0, "Z": 0.0, "E": 0.0}
    rel = erel = False
    lo, hi = {"X": 1e9, "Y": 1e9}, {"X": -1e9, "Y": -1e9}
    tlo, thi = {"X": 0.0, "Y": 0.0, "Z": 0.0}, {"X": 0.0, "Y": 0.0, "Z": 0.0}
    zmax = 0.0
    nozzle_max = bed_max = 0.0
    nozzle_now = bed_now = 0.0
    filament = 0.0
    unknown, layers, homed, cold = {}, set(), False, False
    bare_axes = marks = 0
    end_low = None  # lowest Z after the last printed line
    meta = {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if ";" in line:
                line, c = line.split(";", 1)
                marks += c.startswith("LAYER:")
                m = re.match(r"\s*(estimated printing time \(normal mode\)|total filament used \[g\]|filament used \[g\]"
                             r"|filament used \[mm\]|total filament cost|filament cost|TIME|LAYER_COUNT)\s*[=:]\s*(.+)", c)
                if m:
                    meta[m.group(1)] = m.group(2).strip()
            line = line.strip()
            if not line:
                continue
            cmd = line.split()[0].upper()
            if cmd not in KNOWN:
                unknown[cmd] = unknown.get(cmd, 0) + 1
                if len(unknown) > 50:
                    raise ValueError("That does not look like a G-code file.")
                continue
            w = {k: float(v) for k, v in RE_WORD.findall(line[len(cmd):].upper())}
            if cmd in ("G0", "G1"):
                before = dict(pos)
                for ax in "XYZ":
                    if ax in w:
                        pos[ax] = pos[ax] + w[ax] if rel else w[ax]
                        tlo[ax], thi[ax] = min(tlo[ax], pos[ax]), max(thi[ax], pos[ax])
                if "Z" in w and (end_low is None or pos["Z"] < end_low):
                    end_low = pos["Z"]
                if "E" in w:
                    e = pos["E"] + w["E"] if (erel or rel) else w["E"]
                    d, pos["E"] = e - pos["E"], e
                    if d > 0:
                        filament += d
                        if nozzle_now < 170:
                            cold = True
                        if "X" in w or "Y" in w:
                            for ax in "XY":
                                lo[ax] = min(lo[ax], before[ax], pos[ax])
                                hi[ax] = max(hi[ax], before[ax], pos[ax])
                            zmax = max(zmax, pos["Z"])
                            end_low = None
                            layers.add(round(pos["Z"], 3))
                    else:
                        filament += d
            elif cmd == "G28":
                homed = True
                for ax in "XYZ":
                    pos[ax] = 0.0
                if re.search(r"\b[XYZ](?!\s*-?\d)", line[3:].upper()):
                    bare_axes += 1
            elif cmd == "M84" and re.search(r"[XYZE](?!\s*-?\d)", line[3:].upper()):
                bare_axes += 1
            elif cmd == "G90":
                rel = False
            elif cmd == "G91":
                rel = True
            elif cmd == "M82":
                erel = False
            elif cmd == "M83":
                erel = True
            elif cmd == "G92":
                for ax in w:
                    if ax in pos:
                        pos[ax] = w[ax]
            elif cmd in ("M104", "M109"):
                nozzle_now = w.get("S", w.get("R", nozzle_now))
                nozzle_max = max(nozzle_max, nozzle_now)
            elif cmd in ("M140", "M190"):
                bed_now = w.get("S", w.get("R", bed_now))
                bed_max = max(bed_max, bed_now)
    has_print = hi["X"] > lo["X"]
    checks = []

    def add(ok, good, bad, level="stop"):
        checks.append({"ok": bool(ok), "text": good if ok else bad, "level": "ok" if ok else level})

    add(has_print, "Contains a print", "No printing moves were found in this file.")
    e = 0.3
    in_travel = all(tlo[a] >= -e for a in "XYZ") and thi["X"] <= BED_X + e and thi["Y"] <= BED_Y + e and thi["Z"] <= BED_Z + e
    add(in_travel, "Stays inside the machine's travel (255 × 255 × 260 mm)",
        f"Moves outside the machine: up to X{thi['X']:.0f} Y{thi['Y']:.0f} Z{thi['Z']:.0f} mm. It was made for a bigger printer.")
    if has_print and in_travel:
        on_plate = lo["X"] >= x0 - e and lo["Y"] >= y0 - e and hi["X"] <= x1 + e and hi["Y"] <= y1 + e
        add(on_plate, f"Stays on your {x1 - x0:.0f} × {y1 - y0:.0f} mm plate",
            f"Prints off the edge of your plate (X{lo['X']:.0f} to {hi['X']:.0f}, Y{lo['Y']:.0f} to {hi['Y']:.0f} mm).", "stop")
    add(homed, "Homes before printing", "Never homes (no G28), so the printer will not know where the bed is.")
    add(0 < nozzle_max <= NOZZLE_LIMIT, f"Nozzle {nozzle_max:.0f} °C",
        f"Nozzle temperature {nozzle_max:.0f} °C is not usable. The limit here is {NOZZLE_LIMIT} °C.")
    add(bed_max <= BED_LIMIT, f"Bed {bed_max:.0f} °C", f"Bed temperature {bed_max:.0f} °C is above the {BED_LIMIT} °C limit here.")
    if cold:
        add(False, "", "Tries to push filament before the nozzle is hot.")
    add(nozzle_now == 0 and bed_now == 0, "Switches both heaters off at the end", "Leaves a heater on at the end of the file.", "warn")
    if end_low is not None and end_low < zmax - 1:
        add(False, "", f"At the end the head drops to {end_low:.0f} mm in the parking corner. Keep tall parts away from there.", "warn")
    if unknown:
        names = ", ".join(sorted(unknown)[:8])
        add(False, "", f"Uses commands this printer may ignore or reject: {names}.", "warn")
    if bare_axes:
        add(False, "", "Has a G28 or M84 with an axis letter but no number, which this firmware rejects.", "warn")
    secs = meta.get("TIME", "")
    if secs.isdigit() and int(secs) > 60:  # Cura writes seconds
        secs = f"{int(secs) // 3600}h {int(secs) % 3600 // 60}m"
    else:
        secs = ""
    return {
        "checks": checks, "ok": not any(c["level"] == "stop" for c in checks),
        "nozzle": nozzle_max, "bed": bed_max, "height": round(zmax, 2), "layers": marks or len(layers),
        "filament_m": round(max(filament, 0) / 1000, 2),
        "time": meta.get("estimated printing time (normal mode)") or secs,
        "grams": meta.get("total filament used [g]") or meta.get("filament used [g]") or "",
        "cost": meta.get("total filament cost") or meta.get("filament cost") or "",
        "bounds": [lo["X"], lo["Y"], hi["X"], hi["Y"]] if has_print else None,
    }
