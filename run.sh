#!/bin/bash
# Launch the FAMC Liquid Router A-16 — USB Direct Editor (http://localhost:5005)
set -e
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
echo "Open http://localhost:5005"
exec .venv/bin/python app.py
