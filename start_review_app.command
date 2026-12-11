#!/bin/bash
# Double-click in Finder to start the review app on this Mac.
# First run creates a local virtualenv (.venv) and installs dependencies.
cd "$(dirname "$0")" || exit 1
if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 not found. Install it from https://www.python.org/downloads/ and run this again."
  read -r -p "Press Enter to close"; exit 1
fi
if [ ! -x .venv/bin/python ]; then
  echo "== First run: creating .venv and installing requirements =="
  python3 -m venv .venv || { read -r -p "venv failed. Press Enter"; exit 1; }
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -r requirements.txt || { read -r -p "pip install failed. Press Enter"; exit 1; }
fi
# Stop an older copy of the app still holding the port, if any.
OLD=$(lsof -ti tcp:5050 2>/dev/null); [ -n "$OLD" ] && kill $OLD 2>/dev/null && sleep 1
echo "== Review app: http://127.0.0.1:5050  (close this window or Ctrl+C to stop) =="
( sleep 2; open "http://127.0.0.1:5050" ) &
exec .venv/bin/python app.py
