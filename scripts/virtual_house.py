"""A virtual house: a real Home Assistant and a real THEaiBrain, with four weeks of habits.

The nearest thing to trying THEsmartHome at home. The house has a kitchen with a ceiling light and a
presence sensor (tests/virtual_house). The light has gone off at the same time every day for four
weeks; today it is still on an hour later and nobody is in the kitchen. THEaiBrain must notice, a
suggestion must be written, and Home Assistant must show it. Two ways:

    brain   THEaiBrain writes with Ollama (a stand-in Ollama that answers like one; no model is run)
    cloud   Home Assistant's AI task writes (OpenAI's ChatGPT with OPENAI_API_KEY, otherwise a stand-in),
            and THEaiBrain's own AI must not be asked

    python scripts/virtual_house.py [brain|cloud ...] [--keep DIR]

The house's time zone is chosen so it is afternoon there whenever this runs.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
# Home Assistant and the brain run in the house's folder: started from the repository, Python would find its
# custom_components/ first and never see the virtual house.
TOKEN = "virtuellt-hus"
BRAIN_PORT = 18765
OLLAMA_PORT = 18434
LIGHT = "light.kok_tak"
SENSOR = "binary_sensor.kok_narvaro"
WAIT = 180  # seconds for the suggestion to show


def afternoon_zone() -> str:
    """An Etc/GMT zone where it is about 16:00 now (Etc/GMT-2 is two hours ahead of UTC)."""
    offset = ((16 - datetime.now(timezone.utc).hour + 12) % 24) - 12
    return "Etc/GMT" + (f"-{offset}" if offset > 0 else f"+{-offset}" if offset < 0 else "")


def seed_brain(db: Path, zone: str) -> str:
    """Four weeks: the light on at 07:00 and off an hour before now, every day. Today it is still on."""
    from theaibrain.engine import Brain  # noqa: PLC0415
    from theaibrain.store import Store  # noqa: PLC0415

    tz = ZoneInfo(zone)
    now = datetime.now(tz)
    off = (now - timedelta(hours=1)).replace(second=0, microsecond=0)
    events = []
    for n in range(28, 0, -1):
        day = now - timedelta(days=n)
        at = lambda hour, minute, d=day: d.replace(hour=hour, minute=minute, second=0, microsecond=0).timestamp()  # noqa: E731
        events += [
            (at(6, 50), SENSOR, "on"),
            (at(7, 0), LIGHT, "on"),
            (at(8, 0), SENSOR, "off"),
            (at(off.hour, off.minute), LIGHT, "off"),
        ]
    today = lambda hour, minute: now.replace(hour=hour, minute=minute, second=0, microsecond=0).timestamp()  # noqa: E731
    events += [(today(6, 50), SENSOR, "on"), (today(7, 0), LIGHT, "on"), (today(8, 0), SENSOR, "off")]
    brain = Brain(Store(db), None)
    brain.update_house(
        {
            "entities": [
                {"entity_id": LIGHT, "name": "Kök tak", "area": "Kök"},
                {"entity_id": SENSOR, "name": "Kök närvaro", "area": "Kök", "device_class": "occupancy"},
            ],
            "time_zone": zone,
        }
    )
    brain.store.add_events(sorted(events))
    habits = brain.count_habits(time.time())
    if not any(h.kind == "off" and h.entity_id == LIGHT for h in habits):
        raise SystemExit(f"The seeded history gave no habit for the light: {habits}")
    return off.strftime("%H:%M")


class FakeOllama(BaseHTTPRequestHandler):
    """Answers /api/chat like Ollama does, choosing the light if the brain offers it."""

    calls: list[dict] = []
    log: Path | None = None

    def do_POST(self) -> None:  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeOllama.calls.append(body)
        if FakeOllama.log is not None:
            with FakeOllama.log.open("a", encoding="utf-8") as out:
                out.write(json.dumps(body, ensure_ascii=False) + "\n")
        user = body["messages"][-1]["content"]
        answer = (
            {
                "suggest": True,
                "key": f"[off:{LIGHT}]",
                "text": "Ingen är i köket och taklampan är tänd. Släcka?",
                "why": "Den brukar släckas vid den här tiden.",
                "button": "Släck",
                "service": "light.turn_off",
                "entity_id": [LIGHT],
            }
            if LIGHT in user
            else {"suggest": False, "key": "", "text": "", "why": "", "button": "", "service": "", "entity_id": []}
        )
        reply = json.dumps({"model": body["model"], "message": {"role": "assistant", "content": json.dumps(answer)}, "done": True})
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(reply.encode())

    def log_message(self, *args) -> None:
        pass


def entry(entry_id: str, domain: str, options: dict, unique_id: str) -> dict:
    return {
        "entry_id": entry_id,
        "version": 1,
        "minor_version": 1,
        "domain": domain,
        "title": domain,
        "data": {},
        "options": options,
        "pref_disable_new_entities": False,
        "pref_disable_polling": False,
        "source": "user",
        "unique_id": unique_id,
        "disabled_by": None,
        "discovery_keys": {},
        "subentries": [],
        "created_at": "2026-01-01T00:00:00+00:00",
        "modified_at": "2026-01-01T00:00:00+00:00",
    }


def make_config(config: Path, zone: str, mode: str) -> None:
    (config / "custom_components").mkdir(parents=True, exist_ok=True)
    for name, src in (("thesmarthome", ROOT / "custom_components/thesmarthome"), ("virtual_house", ROOT / "tests/virtual_house/virtual_house")):
        link = config / "custom_components" / name
        if not link.exists():
            os.symlink(src, link)
    (config / "configuration.yaml").write_text(
        "homeassistant:\n"
        "  name: Virtuellt hus\n"
        f"  time_zone: {zone}\n"
        "  country: SE\n  language: sv\n  latitude: 59.33\n  longitude: 18.06\n  unit_system: metric\n"
        "frontend:\nconfig:\nhttp:\n  server_port: 18123\nconversation:\nvirtual_house:\n"
        "logger:\n  default: warning\n  logs:\n    custom_components.thesmarthome: debug\n    homeassistant.bootstrap: info\n"
    )
    options = {
        "modules": [],
        "brain_url": f"http://127.0.0.1:{BRAIN_PORT}",
        "brain_token": TOKEN,
        "suggestions": True,
        "speak_suggestions": False,
        "quiet_start": 0,
        "quiet_end": 0,
        "voice_id": False,
        "suggest_ai": "home_assistant" if mode == "cloud" else "brain",
    }
    if mode == "cloud":
        options["ai_task"] = "ai_task.moln_ai"
    storage = config / ".storage"
    storage.mkdir(exist_ok=True)
    (storage / "core.config_entries").write_text(
        json.dumps(
            {
                "version": 1,
                "minor_version": 5,
                "key": "core.config_entries",
                "data": {
                    "entries": [
                        entry("01VIRTUALTHESMARTHOME00000", "thesmarthome", options, "house"),
                    ]
                },
            }
        )
    )
    # As after onboarding: new devices are exposed to the assistant.
    (storage / "homeassistant.exposed_entities").write_text(
        json.dumps({"version": 1, "minor_version": 1, "key": "homeassistant.exposed_entities",
                    "data": {"assistants": {"conversation": {"expose_new": True}}, "exposed_entities": {}}})
    )
    (storage / "onboarding").write_text(
        json.dumps({"version": 4, "minor_version": 1, "key": "onboarding", "data": {"done": ["user", "core_config", "analytics", "integration"]}})
    )


def lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def started(log: Path, proc: subprocess.Popen, limit: float = 300) -> None:
    end = time.time() + limit
    while time.time() < end and proc.poll() is None:
        if "Home Assistant initialized in" in log.read_text(errors="replace"):
            return
        time.sleep(2)


def stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(60)
        except subprocess.TimeoutExpired:
            proc.kill()


def run(mode: str, folder: Path) -> list[str]:
    if folder.exists():
        shutil.rmtree(folder)
    config = folder / "homeassistant"
    config.mkdir(parents=True)
    zone = afternoon_zone()
    usual = seed_brain(folder / "brain.db", zone)
    print(f"[{mode}] the house is in {zone}; the light usually goes off at {usual}", flush=True)
    make_config(config, zone, mode)
    FakeOllama.calls = []
    FakeOllama.log = folder / "ollama.jsonl"
    ollama = ThreadingHTTPServer(("127.0.0.1", OLLAMA_PORT), FakeOllama)
    threading.Thread(target=ollama.serve_forever, daemon=True).start()
    brain_log = (folder / "brain.log").open("w")
    brain = subprocess.Popen(
        [sys.executable, "-m", "theaibrain", "--config", str(folder / "none.json"), "--token", TOKEN, "--db", str(folder / "brain.db"),
         "--ollama", f"http://127.0.0.1:{OLLAMA_PORT}", "--model", "stand-in", "--host", "127.0.0.1", "--port", str(BRAIN_PORT)],
        stdout=brain_log,
        stderr=subprocess.STDOUT,
        cwd=folder,
    )
    ha_log = (folder / "homeassistant.log").open("w")
    ha = None
    problems: list[str] = []
    try:
        # A first start installs THEsmartHome's files, as in a new house; the house is tried on the second.
        first = subprocess.Popen([sys.executable, "-m", "homeassistant", "-c", str(config), "--log-no-color"], stdout=ha_log, stderr=subprocess.STDOUT, cwd=folder)
        started(folder / "homeassistant.log", first)
        stop(first)
        (config / "virtual_house_seen.jsonl").unlink(missing_ok=True)  # shown after the restart too
        # The brain and the stand-in Ollama keep running, as on the computer while Home Assistant restarts.
        ha = subprocess.Popen([sys.executable, "-m", "homeassistant", "-c", str(config), "--log-no-color"], stdout=ha_log, stderr=subprocess.STDOUT, cwd=folder)
        seen_file = config / "virtual_house_seen.jsonl"
        shown = None
        end = time.time() + WAIT
        while time.time() < end and shown is None:
            time.sleep(3)
            if ha.poll() is not None or brain.poll() is not None:
                problems.append(f"[{mode}] {'Home Assistant' if ha.poll() is not None else 'THEaiBrain'} stopped by itself")
                break
            # Not the sensor going unavailable or unknown while Home Assistant starts or stops.
            shown = next((s for s in lines(seen_file) if s["text"] not in ("", "unavailable", "unknown")), None)
        tasks = lines(config / "virtual_house_ai_task.jsonl")
        if shown is None:
            problems.append(f"[{mode}] no suggestion showed in Home Assistant within {WAIT} s")
        else:
            print(f"[{mode}] Home Assistant shows: {shown['text']!r} (button {shown['attributes'].get('button')!r})", flush=True)
            if not shown["attributes"].get("has_action"):
                problems.append(f"[{mode}] the suggestion has no action")
        if mode == "brain":
            if not FakeOllama.calls:
                problems.append("[brain] THEaiBrain never asked Ollama")
            if tasks:
                problems.append("[brain] Home Assistant's AI task was asked although THEaiBrain writes")
        else:
            if FakeOllama.calls:
                problems.append("[cloud] THEaiBrain asked Ollama although the cloud writes")
            if not tasks:
                problems.append("[cloud] Home Assistant's AI task was never asked")
            else:
                print(f"[cloud] written by: {tasks[-1]['by']}", flush=True)
    finally:
        if ha is not None:
            stop(ha)
        stop(brain)
        ollama.shutdown()
        ollama.server_close()
        ha_log.close()
        brain_log.close()
    if problems:
        for name in ("homeassistant.log", "brain.log"):
            text = (folder / name).read_text(errors="replace")
            problems.append(f"--- last lines of {name} ---\n" + "\n".join(text.splitlines()[-40:]))
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("modes", nargs="*", help="brain, cloud or both (default)")
    parser.add_argument("--keep", type=Path, help="folder for the houses (kept)")
    args = parser.parse_args()
    modes = args.modes or ["brain", "cloud"]
    if not set(modes) <= {"brain", "cloud"}:
        parser.error("the ways are brain and cloud")
    root = args.keep or Path(tempfile.mkdtemp(prefix="virtual-house-"))
    problems: list[str] = []
    for mode in modes:
        problems += run(mode, root / mode)
    if problems:
        print("\n".join(problems))
        return 1
    print("The virtual house got its suggestion in every way it was tried.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
