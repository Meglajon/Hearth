#!/bin/sh
# Hearth setup for macOS / Linux:  sh install_mac_linux.sh
set -e
cd "$(dirname "$0")"
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip --quiet
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m hearth --selftest || echo "Some self-test checks failed - see selftest_output/selftest_report.txt"
echo "Start Hearth with:  .venv/bin/python -m hearth"
