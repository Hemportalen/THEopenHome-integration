"""Installs the panel software on a freshly flashed Raspberry Pi, over the network.

Like THEwallSwitch: flash, plug in the PoE cable, and add it in Home Assistant.
Home Assistant logs in to the panel over SSH once, with the user name and
password set in Raspberry Pi Imager, copies the install script and the panel
agent to it, and runs the script. The password is used for this only and is
never stored. The panel's SSH host key is remembered so a later reinstall can
warn if a different machine answers at the same address.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import ipaddress
import json
import logging
import re
import shlex
from typing import Any
from urllib.parse import urlparse

from homeassistant.core import HomeAssistant
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import PANEL_FILES_DIR

_LOGGER = logging.getLogger(__name__)

REMOTE_DIR = "/tmp/thesmarthome-panel"
# Brokers that only Home Assistant itself can reach under that name.
LOCAL_BROKERS = {"core-mosquitto", "localhost", "127.0.0.1", "::1"}


class InstallError(Exception):
    """Install failed. The message key is a config flow error."""

    def __init__(self, key: str, detail: str = "") -> None:
        super().__init__(key)
        self.key = key
        self.detail = detail


@dataclass
class InstallResult:
    host_key: str
    mac: str | None
    log_tail: str


def panel_id_from_host(host: str) -> str:
    """kitchen-panel.local -> kitchen-panel, 10.0.50.21 -> panel-10-0-50-21. Letters, digits, - and _ only."""
    host = host.strip().lower()
    try:
        ipaddress.ip_address(host)
    except ValueError:
        name = host.split(".")[0].translate(str.maketrans("åäöéü", "aaoeu"))
    else:
        name = "panel-" + host
    name = re.sub(r"[^a-z0-9_-]+", "-", name).strip("-")
    return name or "panel"


def ha_url(hass: HomeAssistant) -> str:
    try:
        return get_url(hass, allow_external=False, allow_cloud=False, prefer_external=False)
    except NoURLAvailableError as err:
        raise InstallError("no_ha_url") from err


def mqtt_settings(hass: HomeAssistant, url: str) -> dict[str, Any] | None:
    """The broker the agent should use, as reachable from the panel."""
    entries = hass.config_entries.async_entries("mqtt")
    if not entries:
        return None
    data = entries[0].data
    broker = data.get("broker")
    if not broker:
        return None
    if broker in LOCAL_BROKERS:
        broker = urlparse(url).hostname
    return {
        "host": broker,
        "port": int(data.get("port", 1883)),
        "username": data.get("username"),
        "password": data.get("password"),
    }


def agent_config(panel_id: str, url: str, mqtt: dict[str, Any] | None) -> str:
    return json.dumps({"panel_id": panel_id, "ha_url": url, "mqtt": mqtt}, indent=2)


async def async_install(
    hass: HomeAssistant,
    host: str,
    username: str,
    password: str,
    panel_id: str,
    progress: Callable[[str], None] | None = None,
) -> InstallResult:
    """progress(step): connecting, copying, installing, restarting (shown on a panel)."""
    import asyncssh  # noqa: PLC0415  (installed with the integration)

    def step(name: str) -> None:
        if progress is not None:
            progress(name)

    url = ha_url(hass)
    config = agent_config(panel_id, url, mqtt_settings(hass, url))
    files = await hass.async_add_executor_job(_read_panel_files)

    step("connecting")
    try:
        async with asyncssh.connect(
            host, username=username, password=password, known_hosts=None, connect_timeout=15
        ) as conn:
            host_key = conn.get_server_host_key().get_fingerprint() if conn.get_server_host_key() else ""
            mac_run = await conn.run("cat /sys/class/net/eth0/address 2>/dev/null || true")
            mac = str(mac_run.stdout or "").strip() or None
            step("copying")
            await conn.run(f"rm -rf {REMOTE_DIR} && mkdir -p -m 700 {REMOTE_DIR}/agent", check=True)
            async with conn.start_sftp_client() as sftp:
                for rel, content in files.items():
                    async with sftp.open(f"{REMOTE_DIR}/{rel}", "wb") as f:
                        await f.write(content)
                async with sftp.open(f"{REMOTE_DIR}/agent.json", "w") as f:
                    await f.write(config)
            env = " ".join(
                f"{k}={shlex.quote(v)}"
                for k, v in {"HA_URL": url, "PANEL_ID": panel_id, "LOCAL_FILES": REMOTE_DIR, "NO_REBOOT": "1"}.items()
            )
            step("installing")
            result = await conn.run(
                f"sudo -S -p '' env {env} bash {REMOTE_DIR}/install.sh",
                input=password + "\n",
                timeout=1800,
            )
            log = (result.stdout or "") + (result.stderr or "")
            tail = "\n".join(str(log).strip().splitlines()[-15:])
            if result.exit_status != 0:
                _LOGGER.error("Panel install on %s failed:\n%s", host, log)
                raise InstallError("install_failed", tail)
            await conn.run(f"rm -rf {REMOTE_DIR}")
            step("restarting")
            # Restart into the kiosk; the connection drops, which is expected.
            await conn.run("sudo -S -p '' systemctl reboot", input=password + "\n", check=False)
            return InstallResult(host_key=host_key, mac=mac, log_tail=tail)
    except asyncssh.PermissionDenied as err:
        raise InstallError("invalid_auth") from err
    except (OSError, asyncssh.Error, TimeoutError) as err:
        if isinstance(err, InstallError):
            raise
        _LOGGER.warning("Cannot reach panel %s: %s", host, err)
        raise InstallError("cannot_connect", str(err)) from err


def _read_panel_files() -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    for path in PANEL_FILES_DIR.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            out[path.relative_to(PANEL_FILES_DIR).as_posix()] = path.read_bytes()
    return out
