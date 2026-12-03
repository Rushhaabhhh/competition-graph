"""Configuration, paths and local environment settings."""

import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = Path(os.environ.get("COMPETE_CONFIG", ROOT / "config" / "pipeline.json"))

# Every file-system location used by the system (see docs/data-schema.md).
DATA = ROOT / "data"
REFERENCE = DATA / "reference"        # versioned inputs: directory, offerings, profiles
CATALOG = REFERENCE / "catalog"       # researched offering catalog and comparison sources
BENCHMARKS = DATA / "benchmarks"      # evaluation references (never used as features)
RAW = DATA / "raw"                    # raw company exports (Ziplabs/LinkedIn JSON, JSONL, CSV)
MODELS = DATA / "models"              # downloaded ONNX models (git-ignored)
RUNTIME = DATA / "runtime"            # SQLite store and caches (git-ignored)
REPORTS = DATA / "reports"            # evaluation outputs (git-ignored)
FRONTEND = ROOT / "frontend"
DB_PATH = Path(os.environ.get("COMPETE_DB", RUNTIME / "compete.sqlite"))


def load(path=None):
    with open(path or CONFIG_PATH, encoding="utf-8") as handle:
        return json.load(handle)


def fingerprint(value):
    """Stable short hash of any JSON-serializable value."""
    text = json.dumps(value, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]


def environment(path=None):
    """Read KEY=VALUE pairs from .env; real environment variables take precedence."""
    values = {}
    env_file = Path(path) if path else ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    for key, value in os.environ.items():
        if value:
            values[key] = value
    return {key: value for key, value in values.items() if value}
