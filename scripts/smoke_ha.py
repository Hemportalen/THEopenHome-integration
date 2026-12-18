"""Start a real Home Assistant with THEsmartHome and fail on errors in its log.

The unit tests check THEsmartHome piece by piece; this starts the whole thing the way a house does:
every module, a configuration.yaml with settings of its own, and two starts (the first installs the
packages, the second loads them). Errors that only show in a real start (a package Home Assistant
refuses, code run outside the event loop, a translation the frontend cannot show) fail the run.

    python scripts/smoke_ha.py [--keep DIR]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8123

# configuration.yaml with settings of its own, as many houses have: THEsmartHome's packages must leave these alone.
CONFIGURATION = """\
homeassistant:
  name: Smoke test
  time_zone: Europe/Stockholm
  country: SE
  latitude: 59.33
  longitude: 18.06
  elevation: 20
  unit_system: metric
  currency: SEK
default_config:
logger:
  default: info
  logs:
    homeassistant.components.cloud: warning
http:
  ip_ban_enabled: true
  server_port: {port}
recorder:
  purge_keep_days: 7
"""

# Log lines that say nothing about THEsmartHome: the test machine itself.
IGNORE = [
    r"libturbojpeg",
    r"\[metno\]",  # the weather service may not answer a test machine
    r"Unable to connect to cloud|Unable to fetch.*cloud",
    r"bluetooth|dbus|D-Bus|BlueZ|libpcap|aiodhcpwatcher",
    r"\[homeassistant\.components\.(usb|ssdp|zeroconf|network|dhcp|go2rtc|hassio|mobile_app|backup)\]",
    r"Error doing job: Unclosed client session",
    r"DNSError|Could not contact DNS|ClientConnectorError|Cannot connect to host",  # no internet on the test machine
]
# Lines that fail the run even if they are only warnings.
ALWAYS = [r"Detected that custom integration 'thesmarthome'", r"formatjs Error"]


def entries(modules: list[str]) -> dict:
    return {
        "version": 1,
        "minor_version": 5,
        "key": "core.config_entries",
        "data": {
            "entries": [
                {
                    "entry_id": "01SMOKETHESMARTHOME0000000",
                    "version": 1,
                    "minor_version": 1,
                    "domain": "thesmarthome",
                    "title": "THEsmartHome",
                    "data": {},
                    "options": {"modules": modules},
                    "pref_disable_new_entities": False,
                    "pref_disable_polling": False,
                    "source": "user",
                    "unique_id": "house",
                    "disabled_by": None,
                    "discovery_keys": {},
                    "subentries": [],
                    "created_at": "2026-01-01T00:00:00+00:00",
                    "modified_at": "2026-01-01T00:00:00+00:00",
                }
            ]
        },
    }


def all_modules() -> list[str]:
    text = (ROOT / "custom_components/thesmarthome/const.py").read_text()
    names: list[str] = []
    for name in ("REQUIRED_MODULES", "OPTIONAL_MODULES"):
        match = re.search(rf"^{name}[^=]*=\s*\(([^)]*)\)", text, re.MULTILINE | re.DOTALL)
        names += re.findall(r'"([a-z_]+)"', match.group(1)) if match else []
    return names


def wait_started(log: Path, proc: subprocess.Popen, limit: float) -> None:
    end = time.time() + limit
    while time.time() < end:
        if proc.poll() is not None:
            raise SystemExit(f"Home Assistant stopped by itself ({proc.returncode}):\n{log.read_text()[-4000:]}")
        if "Home Assistant initialized in" in log.read_text(errors="replace"):
            return
        time.sleep(2)
    raise SystemExit(f"Home Assistant did not start in {limit:.0f} s:\n{log.read_text()[-4000:]}")


def run_once(config: Path, n: int, settle: float) -> list[str]:
    log = config / f"start-{n}.log"
    with log.open("w") as out:
        proc = subprocess.Popen(
            [sys.executable, "-m", "homeassistant", "-c", str(config), "--log-no-color"],
            stdout=out,
            stderr=subprocess.STDOUT,
            cwd=config,  # not the repository, whose custom_components/ Python would find first
        )
    try:
        wait_started(log, proc, 600)
        time.sleep(settle)  # the background work after the start: companions, the brain, the installer
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/", timeout=10).read()
        except urllib.error.URLError as err:
            return [f"The frontend did not answer: {err}"]
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(120)
        except subprocess.TimeoutExpired:
            proc.kill()
            stuck = [f"start {n}: Home Assistant did not stop within two minutes"]
            return stuck + problems(log.read_text(errors="replace"), n)
    return problems(log.read_text(errors="replace"), n)


def problems(text: str, n: int) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    lines = text.splitlines()
    for i, line in enumerate(lines):
        always = any(re.search(p, line) for p in ALWAYS)
        if not always and not re.match(r"^\S+ \S+ (ERROR|CRITICAL) ", line):
            continue
        if not always and any(re.search(p, line) for p in IGNORE):
            continue
        # The line and the traceback under it; the same problem is told once.
        tail = []
        for row in lines[i + 1 : i + 40]:
            if re.match(r"^\d{4}-\d\d-\d\d ", row):
                break
            tail.append(row)
        if any(re.search(p, row) for row in tail for p in IGNORE) and not always:
            continue
        key = re.sub(r"^\S+ \S+ ", "", line)
        if key in seen:
            continue
        seen.add(key)
        found.append(f"start {n}: " + "\n".join([line, *tail[-12:]]))
    return found


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", type=Path, help="use this folder and keep it")
    parser.add_argument("--settle", type=float, default=45)
    args = parser.parse_args()
    config = args.keep or Path(tempfile.mkdtemp(prefix="thesmarthome-smoke-"))
    config.mkdir(parents=True, exist_ok=True)
    (config / "custom_components").mkdir(exist_ok=True)
    link = config / "custom_components/thesmarthome"
    if not link.exists():
        os.symlink(ROOT / "custom_components/thesmarthome", link)
    (config / "configuration.yaml").write_text(CONFIGURATION.format(port=PORT))
    storage = config / ".storage"
    storage.mkdir(exist_ok=True)
    modules = all_modules()
    (storage / "core.config_entries").write_text(json.dumps(entries(modules)))
    (storage / "onboarding").write_text(
        json.dumps({"version": 4, "minor_version": 1, "key": "onboarding", "data": {"done": ["user", "core_config", "analytics", "integration"]}})
    )
    print(f"Home Assistant in {config}, modules: {', '.join(modules)}", flush=True)
    found: list[str] = []
    for n in (1, 2):  # the first start installs the packages, the second loads them
        found += run_once(config, n, args.settle)
        print(f"start {n}: done", flush=True)
    package = config / "packages/thesmarthome/core/thesmarthome_core.yaml"
    if not package.exists():
        found.append("The core package was not installed")
    if found:
        print("\n\n".join(found))
        print(f"\n{len(found)} problem(s) in a real start of Home Assistant.")
        return 1
    print("Home Assistant started twice with THEsmartHome and logged no errors.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
