"""python -m thesmarthome_brain: start the brain.

Settings come from the command line or the environment (the install script
writes them to the launchd file):

    THESMARTHOME_TOKEN    the token Home Assistant uses (required)
    THESMARTHOME_DB       the history file (default ~/Library/Application Support/THEsmartHome/brain.db)
    OLLAMA_URL           default http://localhost:11434
    THESMARTHOME_MODEL    the Ollama model for suggestions (default qwen3:14b)
    THESMARTHOME_PORT     default 8765
    THESMARTHOME_WAKEWORD_TRAIN   the command that trains a new wake word (scripts/train_wake_word.py)
"""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path

from .server import run


def main() -> None:
    default_db = Path.home() / "Library" / "Application Support" / "THEsmartHome" / "brain.db"
    parser = argparse.ArgumentParser(prog="thesmarthome-brain", description="THEsmartHome's brain on the Mac Studio")
    parser.add_argument("--token", default=os.environ.get("THESMARTHOME_TOKEN", ""))
    parser.add_argument("--db", default=os.environ.get("THESMARTHOME_DB", str(default_db)))
    parser.add_argument("--ollama", default=os.environ.get("OLLAMA_URL", "http://localhost:11434"))
    parser.add_argument("--model", default=os.environ.get("THESMARTHOME_MODEL", "qwen3:14b"))
    parser.add_argument("--host", default=os.environ.get("THESMARTHOME_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("THESMARTHOME_PORT", "8765")))
    args = parser.parse_args()
    if not args.token:
        parser.error("a token is required (--token or THESMARTHOME_TOKEN)")
    Path(args.db).parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    run(args.db, args.token, args.ollama, args.model, args.host, args.port)


if __name__ == "__main__":
    main()
