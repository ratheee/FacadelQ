#!/usr/bin/env sh
# Set up (first run) and start FacadeIQ on http://127.0.0.1:8000
# SKIP_AI=1 ./run.sh   skips the AI model (~1 GB with PyTorch) on first setup.
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -r requirements.txt
  if [ "${SKIP_AI:-0}" != "1" ]; then
    echo "Installing AI detection (PyTorch CPU + transformers)..."
    .venv/bin/pip install -r requirements-ai.txt || echo "WARNING: AI install failed - continuing with the classical detector."
  fi
fi
echo "Open http://127.0.0.1:8000 in your browser (Ctrl+C to stop)"
exec .venv/bin/python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
