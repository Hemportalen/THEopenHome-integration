#!/usr/bin/env python3
"""Train a new version of the wake word with the Tater WakeWord Trainer on this Mac.

The brain runs this when someone presses "Optimera väckningsordet" on a panel
(set THESMARTHOME_WAKEWORD_TRAIN to the command that starts it). It reads:

    WAKEWORD           hej_huset
    WAKEWORD_SAMPLES   the brain's recordings: personal_samples/ and negative_samples/
    WAKEWORD_OUTPUT    where to leave <word>.json and <word>.tflite

and, if they are set:

    WAKEWORD_CONVERT   a command that turns each person's recordings into many
                       voices first (Satellite1/tools/hej-huset/voices.py convert),
                       writing to WAKEWORD_CONVERT_OUT/{personal,negative}_samples
    TATER_URL          the trainer's local API (default http://127.0.0.1:8789)
    TATER_DATA         the trainer's data folder
                       (default ~/.taterwakewordtrainer/app/current)

It prints what the brain reads:

    progress <0..1> <seconds left>
    result {"recall": ..., "false_accepts_per_hour": ...}

The time left comes from how long the last training on this Mac took (kept
in durations.json next to the output folder), so it gets better each time.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PHRASE = {"hej_huset": "hej huset"}
REJECT = ["hela huset", "hej hugo", "hej husse"]  # the trainer takes at most three
FIRST_GUESS = {"convert": 3 * 3600, "train": 2 * 3600}  # seconds, before anything has been measured


def say(line: str) -> None:
    print(line, flush=True)


def api(base: str, method: str, path: str, body: dict | None = None, timeout: float = 30) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as err:
        try:
            return json.loads(err.read() or b"{}") | {"status": err.code}
        except ValueError:
            return {"ok": False, "status": err.code}
    except (urllib.error.URLError, OSError, ValueError):
        return {}


class Clock:
    """Progress over the stages, weighted by how long each took last time."""

    def __init__(self, file: Path, stages: list[str]) -> None:
        self.file = file
        try:
            self.measured = json.loads(file.read_text())
        except (OSError, ValueError):
            self.measured = {}
        self.stages = stages
        self.length = {s: float(self.measured.get(s) or FIRST_GUESS[s]) for s in stages}
        self.started: dict[str, float] = {}

    def start(self, stage: str) -> None:
        self.started[stage] = time.time()

    def done(self, stage: str) -> None:
        self.measured[stage] = round(time.time() - self.started[stage])
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(json.dumps(self.measured))

    def report(self, stage: str, fraction: float | None = None) -> None:
        """fraction: how far the stage has come, if known; else from the time it took last time."""
        elapsed = time.time() - self.started[stage]
        length = self.length[stage]
        if fraction is None or fraction <= 0:
            fraction = min(0.97, elapsed / length)
        elif fraction > 0.05:
            length = max(length * 0.25, elapsed / fraction)  # what it looks like now
        before = sum(self.length[s] for s in self.stages[: self.stages.index(stage)])
        after = sum(self.length[s] for s in self.stages[self.stages.index(stage) + 1 :])
        total = before + length + after
        left = max(0.0, length - elapsed) + after
        say(f"progress {(before + fraction * length) / total:.4f} {int(left)}")


def wavs(folder: Path) -> list[Path]:
    return sorted(folder.glob("*.wav")) if folder.is_dir() else []


def convert(clock: Clock, command: str, out: Path) -> None:
    clock.start("convert")
    expected = int(os.environ.get("WAKEWORD_CONVERT_TOTAL") or 0)
    process = subprocess.Popen(shlex.split(command), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    while process.poll() is None:
        made = len(wavs(out / "personal_samples")) + len(wavs(out / "negative_samples"))
        clock.report("convert", made / expected if expected else None)
        time.sleep(30)
    if process.returncode != 0:
        raise SystemExit(f"the voice conversion stopped ({process.returncode})")
    clock.done("convert")


def metrics(status: dict) -> dict:
    """Recall and false accepts per hour from the trainer's summary or log, when it says them."""
    training = status.get("training") or {}
    text = json.dumps(training.get("summary") or "") + "\n" + "\n".join(training.get("log_lines") or [])
    found: dict[str, float] = {}
    for key, pattern in (
        ("recall", r"recall[^0-9]{0,20}([0-9]*\.?[0-9]+)"),
        ("false_accepts_per_hour", r"false[ _-]?accepts?[ _-]?per[ _-]?hour[^0-9]{0,20}([0-9]*\.?[0-9]+)"),
    ):
        hits = re.findall(pattern, text, re.I)
        if hits:
            value = float(hits[-1])
            found[key] = value / 100 if key == "recall" and value > 1 else value
    return found


def main() -> None:
    word = os.environ.get("WAKEWORD", "hej_huset")
    samples = Path(os.environ["WAKEWORD_SAMPLES"])
    output = Path(os.environ["WAKEWORD_OUTPUT"])
    base = os.environ.get("TATER_URL", "http://127.0.0.1:8789").rstrip("/")
    data = Path(os.path.expanduser(os.environ.get("TATER_DATA", "~/.taterwakewordtrainer/app/current")))
    command = os.environ.get("WAKEWORD_CONVERT", "")
    converted = Path(os.environ.get("WAKEWORD_CONVERT_OUT", samples / "converted"))
    clock = Clock(output.parent / "durations.json", (["convert"] if command else []) + ["train"])

    if command:
        convert(clock, command, converted)

    clock.start("train")
    clock.report("train", 0.0)
    if not api(base, "GET", "/api/session", timeout=5):
        raise SystemExit(f"the wake word trainer does not answer on {base}")
    api(base, "POST", "/api/stop_session")
    started = api(base, "POST", "/api/start_session", {"phrase": PHRASE.get(word, word.replace("_", " ")), "language": "sv", "tts_mode": "piper"})
    if not started.get("ok") or started.get("language") != "sv":
        raise SystemExit(f"the trainer did not start a Swedish session: {started}")
    for sub in ("personal_samples", "negative_samples"):
        target = data / sub
        target.mkdir(parents=True, exist_ok=True)
        for wav in wavs(samples / sub) + wavs(converted / sub):
            shutil.copy2(wav, target / wav.name)
    api(base, "GET", "/api/samples")
    began = api(base, "POST", "/api/train", {"train_microwakeword": True, "generated_negative_phrases": REJECT})
    if not began.get("ok"):
        raise SystemExit(f"the training did not start: {began}")
    status: dict = {}
    while True:
        time.sleep(30)
        status = api(base, "GET", "/api/train_status")
        training = status.get("training") or {}
        if not training.get("running"):
            break
        clock.report("train")
    if (status.get("training") or {}).get("exit_code") not in (0, None):
        raise SystemExit(f"the training failed: {status['training'].get('exit_code')}")
    trained = data / "trained_wake_words"
    model, manifest = trained / f"{word}.tflite", trained / f"{word}.esphome.json"
    if not model.exists() or not manifest.exists():
        raise SystemExit("the trainer made no model")
    clock.done("train")
    output.mkdir(parents=True, exist_ok=True)
    shutil.copy2(model, output / f"{word}.tflite")
    description = json.loads(manifest.read_text())
    description["model"] = f"{word}.tflite"
    (output / f"{word}.json").write_text(json.dumps(description, indent=2))
    say("progress 1 0")
    say("result " + json.dumps(metrics(status)))


if __name__ == "__main__":
    try:
        main()
    except SystemExit as err:
        if err.code not in (0, None):
            print(err.code, file=sys.stderr, flush=True)
            sys.exit(1)
