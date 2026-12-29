"""Settings the serial link needs (from tronxy-usb, trimmed to the XY-2 Pro)."""

from dataclasses import dataclass, field


@dataclass
class Config:
    # Printer
    profile: str = "xy-2-pro"
    bed_size_mm: dict[str, float] = field(default_factory=dict)  # optional override of the profile, e.g. {"z": 380}
    language: str = "auto"  # "auto" | "en" | "de"

    # Connection
    port: str = "auto"  # "auto" = prefer CH340 (VID 1a86)
    baudrate: int = 115200
    allow_untested_firmware: bool = False  # allow printing on non-Chitu firmware (protocol not verified)

    # Manual control
    feedrate_mm_min: dict[str, float] = field(default_factory=lambda: {"xy": 3000, "z": 600, "e": 300})
    jog_steps_mm: list[float] = field(default_factory=lambda: [0.1, 1, 10, 50])
    extrude_mm: float = 5.0
    min_extrude_temp: int = 170
    presets: dict[str, dict[str, int]] = field(
        default_factory=lambda: {
            "PLA": {"nozzle": 200, "bed": 60},
            "PETG": {"nozzle": 235, "bed": 75},
            "ABS": {"nozzle": 240, "bed": 100},
        }
    )

    # Protocol (tuned for the Chitu firmware, see docs/chitu-protocol.md)
    poll_interval_s: float = 2.0  # temperature query while idle
    poll_interval_printing_s: float = 5.0  # temperature query while printing
    manual_ok_timeout_s: float = 2.5  # silence until a manual command is repeated
    # missing ack of a print line -> first M27 query. Measured on a long print: median ack 22 ms,
    # 96 % within 0.5 s; slower acks still arrive (full buffer), only 15 of 9000 were really lost.
    print_ok_timeout_s: float = 0.5
    probe_repeat_s: float = 0.4  # interval of further queries
    long_cmd_timeout_s: float = 5.0  # G28/M109/M190 ...: wait this long before querying
    reconnect_timeout_s: float = 300.0  # keep trying to reconnect after a USB drop-out
    # complete silence this long = link problem (only a message; pausing follows auto_resume_window_s).
    # Measured: with a full buffer during a long move Chitu stays silent for > 3 s.
    stall_after_s: float = 10.0
    auto_resume_window_s: float = 120.0  # link back within this time -> resume automatically
    raw_log: bool = False  # always write a diagnostic serial log (also switchable in the GUI)

    # Printing
    pause_lift_z_mm: float = 5.0
    # After a stop. The heaters are switched off first by the stop itself (M104 S0, M140 S0, checked with M105).
    # {z+N}: current height + N, dropped if the height is unknown.
    # Chitu rejects axis letters without value ("M84 X Y E", "G28 X") -> use "M84" / "G28 X0".
    stop_gcode: list[str] = field(default_factory=lambda: ["M107", "G90", "G1 Z{z+10} F600", "M84"])
    inhibit_sleep_while_printing: bool = True

    @property
    def bed(self) -> dict[str, float]:
        """Build volume in mm: profile values, overridden by bed_size_mm."""
        x, y, z = (255, 255, 260)
        return {"x": x, "y": y, "z": z, **self.bed_size_mm}
