"""Starts Hearth without a console window: what a taskbar pin runs. Python puts this
file's folder first on its search path, so Hearth starts from wherever it's run."""
import sys

from hearth.__main__ import run

sys.exit(run())
