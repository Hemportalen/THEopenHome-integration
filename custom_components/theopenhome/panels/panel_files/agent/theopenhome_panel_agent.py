#!/usr/bin/env python3
"""THEopenHome panel agent.

Runs on the panel as a systemd service (root) and does what the panel UI, a web
page, cannot: screen brightness and backlight, orientation, restart, shut down,
reload the kiosk and update itself. It talks to Home Assistant over MQTT; the
THEhomeDisplay integration turns that into the panel's device and entities.

Topics, under theopenhome/panel/<panel id>/:
  settings  (in, retained)  {"orient": "port"|"land", "bri": 0-100, "bt_name": "...", ...}
  command   (in)            {"cmd": "restart"|"shutdown"|"reload"|"screen_on"|"screen_off"|"update"
                             |"bt_proxy_on"|"bt_proxy_off"}
  state     (out, retained) {"screen", "cpu_temp", "booted", "ip", "mac", "version", "bt_proxy", "thread"}
  status    (out, retained) "online" / "offline" (last will)

Config: /etc/theopenhome-panel/agent.json (written by Home Assistant when it
installs the panel): {"panel_id", "ha_url", "mqtt": {"host", "port", "username", "password"}}
"""

from __future__ import annotations

import glob
import hashlib
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

VERSION = "0.3.0"  # keep in step with AGENT_VERSION in the integration's const.py

CONFIG = Path(os.environ.get("THEOPENHOME_PANEL_CONFIG", "/etc/theopenhome-panel/agent.json"))
STATE_DIR = Path("/etc/theopenhome-panel")
AGENT_DIR = Path(__file__).resolve().parent
KIOSK_SERVICE = "theopenhome-kiosk.service"
OTBR_SERVICE = "theopenhome-otbr.service"  # Thread border router (otbr.sh)
BT_PROXY_SERVICE = "btproxy.service"  # Bluetooth proxy for Home Assistant (install.sh)
STATE_EVERY = 60
# The prototype: 0 % still gives 20 % of the screen's real brightness, so it is never black.
MIN_BACKLIGHT = 0.20

log = logging.getLogger("theopenhome-panel-agent")


# --- Hardware ----------------------------------------------------------------------


def backlight() -> Path | None:
    found = sorted(glob.glob("/sys/class/backlight/*"))
    return Path(found[0]) if found else None


def set_brightness(percent: int) -> None:
    bl = backlight()
    if not bl:
        log.info("No backlight found; brightness %s %% not applied", percent)
        return
    top = int((bl / "max_brightness").read_text())
    real = MIN_BACKLIGHT + (1 - MIN_BACKLIGHT) * max(0, min(100, percent)) / 100
    (bl / "brightness").write_text(str(max(1, round(top * real))))


def screen_on() -> bool | None:
    bl = backlight()
    if not bl or not (bl / "bl_power").exists():
        return None
    return (bl / "bl_power").read_text().strip() == "0"


def set_screen(on: bool) -> None:
    bl = backlight()
    if bl and (bl / "bl_power").exists():
        (bl / "bl_power").write_text("0" if on else "4")


def cpu_temp() -> float | None:
    try:
        return round(int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000, 1)
    except (OSError, ValueError):
        return None


def booted() -> str:
    up = float(Path("/proc/uptime").read_text().split()[0])
    return datetime.fromtimestamp(time.time() - up, timezone.utc).isoformat(timespec="seconds")


def ip_address() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return None


def mac_address() -> str | None:
    try:
        return Path("/sys/class/net/eth0/address").read_text().strip()
    except OSError:
        return None


def kiosk_user() -> str | None:
    env = STATE_DIR / "kiosk.env"
    if env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("KIOSK_USER="):
                return line.split("=", 1)[1].strip()
    return None


def set_orientation(orient: str) -> None:
    """Remember the orientation and turn the screen and the touch input with it.

    touch.sh (as root) turns the touch input; when that changed the kiosk restarts,
    because libinput only reads it when the touchscreen appears. The kiosk runs
    rotate.sh when it starts. Otherwise rotate.sh turns the running kiosk's screen.
    """
    (STATE_DIR / "orientation").write_text(orient)
    touch = subprocess.run(
        [str(AGENT_DIR / "touch.sh")], capture_output=True, text=True, check=False
    )
    if "changed" in touch.stdout:
        subprocess.run(["systemctl", "restart", KIOSK_SERVICE], check=False)
        return
    user = kiosk_user()
    if user:
        subprocess.run(["runuser", "-u", user, "--", str(AGENT_DIR / "rotate.sh")], check=False)


# --- Thread border router --------------------------------------------------------------


def nordic_bootloader() -> bool:
    """An nRF52840 dongle in its bootloader (no OpenThread firmware yet): Nordic 1915:521f."""
    for dev in glob.glob("/sys/bus/usb/devices/*"):
        try:
            vid = Path(dev, "idVendor").read_text().strip()
            pid = Path(dev, "idProduct").read_text().strip()
        except OSError:
            continue
        if vid == "1915" and pid == "521f":
            return True
    return False


def thread_state() -> str | None:
    """The panel's Thread border router.

    None: not set up on this panel. "no_radio": no Thread radio plugged in.
    "no_firmware": an nRF52840 without OpenThread RCP firmware. "starting", "running".
    """
    if not Path("/etc/udev/rules.d/99-theopenhome-thread.rules").exists():
        return None
    if not Path("/dev/theopenhome-thread").exists():
        return "no_firmware" if nordic_bootloader() else "no_radio"
    r = subprocess.run(["systemctl", "is-active", OTBR_SERVICE], capture_output=True, text=True, check=False)
    return "running" if r.stdout.strip() == "active" else "starting"


# --- Bluetooth proxy -----------------------------------------------------------------


def bt_proxy_on() -> bool | None:
    """Whether the Bluetooth proxy runs. None: it is not installed on this panel."""
    if not Path("/usr/bin/btproxy").exists():
        return None
    r = subprocess.run(["systemctl", "is-active", "--quiet", BT_PROXY_SERVICE], check=False)
    return r.returncode == 0


BT_PROXY_CONFIG = Path("/etc/btproxy/config.json")


def set_bt_proxy_name(name: str) -> None:
    """Give the proxy its name ("friendly-name"); Home Assistant shows its device by it.

    The file also holds the encryption key Home Assistant set, so only that key changes.
    """
    if bt_proxy_on() is None or not name:
        return
    try:
        cfg = json.loads(BT_PROXY_CONFIG.read_text())
    except (OSError, ValueError):
        cfg = {}
    if cfg.get("friendly-name") == name:
        return
    cfg["friendly-name"] = name
    tmp = BT_PROXY_CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg))
    tmp.chmod(0o600)
    tmp.replace(BT_PROXY_CONFIG)
    log.info("Bluetooth proxy name: %s", name)
    if bt_proxy_on():
        subprocess.run(["systemctl", "restart", BT_PROXY_SERVICE], check=False)


def set_bt_proxy(on: bool) -> None:
    if bt_proxy_on() is None:
        log.info("Bluetooth proxy not installed; install the panel again to add it")
        return
    subprocess.run(["systemctl", "enable" if on else "disable", "--now", BT_PROXY_SERVICE], check=False)


# --- Update ------------------------------------------------------------------------


def self_update(ha_url: str) -> bool:
    """Download the agent shipped with the integration from Home Assistant and restart."""
    base = ha_url.rstrip("/") + "/theopenhome-panel/agent/"
    with urllib.request.urlopen(base + "manifest.json", timeout=20) as r:
        manifest = json.load(r)
    staged: dict[Path, bytes] = {}
    for name, digest in manifest["files"].items():
        if "/" in name or name.startswith("."):
            raise ValueError(f"Bad file name in manifest: {name}")
        with urllib.request.urlopen(base + name, timeout=20) as r:
            data = r.read()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Checksum mismatch for {name}")
        staged[AGENT_DIR / name] = data
    for path, data in staged.items():
        tmp = path.with_suffix(path.suffix + ".new")
        tmp.write_bytes(data)
        tmp.replace(path)
    log.info("Updated to %s, restarting", manifest.get("version"))
    return True


# --- MQTT --------------------------------------------------------------------------


class Agent:
    def __init__(self, config: dict) -> None:
        import paho.mqtt.client as mqtt  # apt: python3-paho-mqtt

        self.mqtt = mqtt
        self.config = config
        self.panel_id = config["panel_id"]
        self.base = f"theopenhome/panel/{self.panel_id}"
        self.settings: dict = {}
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"theopenhome-panel-{self.panel_id}")
        m = config["mqtt"]
        if m.get("username"):
            self.client.username_pw_set(m["username"], m.get("password"))
        self.client.will_set(f"{self.base}/status", "offline", qos=1, retain=True)
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message
        self.client.reconnect_delay_set(1, 60)

    def run(self) -> None:
        m = self.config["mqtt"]
        self.client.connect_async(m["host"], int(m.get("port", 1883)), keepalive=30)
        self.client.loop_start()
        while True:
            self.publish_state()
            time.sleep(STATE_EVERY)

    def on_connect(self, client, userdata, flags, reason, properties=None) -> None:  # noqa: ANN001
        if reason.is_failure:
            log.warning("MQTT connect failed: %s", reason)
            return
        log.info("Connected to MQTT as panel %s", self.panel_id)
        client.subscribe([(f"{self.base}/settings", 1), (f"{self.base}/command", 1)])
        client.publish(f"{self.base}/status", "online", qos=1, retain=True)
        self.publish_state()

    def on_message(self, client, userdata, msg) -> None:  # noqa: ANN001
        try:
            data = json.loads(msg.payload or b"{}")
        except ValueError:
            log.warning("Ignoring bad message on %s", msg.topic)
            return
        if msg.topic.endswith("/settings"):
            self.apply_settings(data)
        elif msg.topic.endswith("/command"):
            threading.Thread(target=self.command, args=(data.get("cmd"),), daemon=True).start()

    def apply_settings(self, new: dict) -> None:
        old, self.settings = self.settings, new
        if "bri" in new and new.get("bri") != old.get("bri"):
            set_brightness(int(new["bri"]))
        if new.get("orient") and new.get("orient") != old.get("orient"):
            set_orientation(new["orient"])
        if new.get("bt_name") and new.get("bt_name") != old.get("bt_name"):
            set_bt_proxy_name(new["bt_name"])

    def command(self, cmd: str | None) -> None:
        log.info("Command: %s", cmd)
        if cmd == "restart":
            self.client.publish(f"{self.base}/status", "offline", qos=1, retain=True)
            subprocess.run(["systemctl", "reboot"])
        elif cmd == "shutdown":
            self.client.publish(f"{self.base}/status", "offline", qos=1, retain=True)
            subprocess.run(["systemctl", "poweroff"])
        elif cmd == "reload":
            subprocess.run(["systemctl", "restart", KIOSK_SERVICE])
            time.sleep(4)
            if self.settings.get("orient"):
                set_orientation(self.settings["orient"])
        elif cmd in ("screen_on", "screen_off"):
            set_screen(cmd == "screen_on")
            self.publish_state()
        elif cmd in ("bt_proxy_on", "bt_proxy_off"):
            set_bt_proxy(cmd == "bt_proxy_on")
            self.publish_state()
        elif cmd == "update":
            try:
                self_update(self.config["ha_url"])
            except Exception:  # noqa: BLE001
                log.exception("Update failed")
                return
            os.execv(sys.executable, [sys.executable, str(AGENT_DIR / "theopenhome_panel_agent.py")])

    def publish_state(self) -> None:
        state = {
            "screen": screen_on(),
            "cpu_temp": cpu_temp(),
            "booted": booted(),
            "ip": ip_address(),
            "mac": mac_address(),
            "version": VERSION,
            "bt_proxy": bt_proxy_on(),
            "thread": thread_state(),
        }
        self.client.publish(f"{self.base}/state", json.dumps(state), qos=0, retain=True)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    log.info("THEopenHome panel agent %s", VERSION)
    while True:
        try:
            config = json.loads(CONFIG.read_text())
            if config.get("mqtt") and config.get("panel_id"):
                break
            log.warning("%s has no MQTT settings yet. Add the panel in Home Assistant.", CONFIG)
        except (OSError, ValueError) as err:
            log.warning("Waiting for %s: %s", CONFIG, err)
        time.sleep(60)
    Agent(config).run()


if __name__ == "__main__":
    main()
