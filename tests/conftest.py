import os
import sys
import tempfile
from pathlib import Path

# Isolated data directory for the whole test session (must be set before the
# app is imported, since storage reads it at import time).
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="facade-test-")
os.environ.setdefault("DETECTOR", "heuristic")
os.environ.setdefault("SMART_SELECT", "off")      # tests don't download / run SAM
os.environ.setdefault("GROUNDING", "off")         # ... or Grounding DINO
os.environ.setdefault("PRELOAD_MODELS", "0")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
