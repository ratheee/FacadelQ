#!/usr/bin/env sh
# Set up (first run) and start the app on http://127.0.0.1:8000
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -r requirements.txt
fi
echo "Open http://127.0.0.1:8000 in your browser (Ctrl+C to stop)"
exec .venv/bin/python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
