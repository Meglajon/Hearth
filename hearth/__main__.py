"""Start Hearth:  python -m hearth  [photo folder]  |  --selftest"""
import sys


def _missing(name: str) -> int:
    msg = (f"Hearth needs the '{name}' package, which isn't installed.\n"
           "Run 'Install Hearth.bat' (Windows) or 'install_mac_linux.sh' once, "
           "then start Hearth again.")
    print(msg, file=sys.stderr)
    try:                                    # make it visible when started without a console
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, msg, "Hearth", 0x10)
    except Exception:
        pass
    return 1


def run() -> int:
    try:
        import PIL  # noqa: F401
    except ImportError:
        return _missing("Pillow")
    try:
        import PySide6  # noqa: F401
    except ImportError:
        return _missing("PySide6")
    if "--selftest" in sys.argv:
        from .selftest import run_selftest
        return run_selftest()
    from .app import main
    return main()


if __name__ == "__main__":
    sys.exit(run())
