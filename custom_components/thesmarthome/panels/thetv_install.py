"""Install THEtv on an Android TV or Google TV from Home Assistant, over ADB on the network.

The same steps as the computer installer (THEtv/installerare/Installera THEtv.command):

1. Connect to the TV's ADB port (5555). Home Assistant has its own ADB key, kept in .storage.
   The first time, the TV asks "Allow USB debugging?": someone accepts with the remote.
2. Check that it is a TV with Android 8 or later.
3. Back up what is changed: the home screen, the screensaver, the accessibility services and
   the apps that were turned off. Kept in Home Assistant, per TV (its serial number, so the
   backup is found also when the TV gets a new address).
4. Install THEtv.apk, set THEtv's screensaver and key service (the phone remote), turn off (not
   delete) the TV's own home screens and make THEtv the home screen. Start THEtv.

restore() puts the TV back as it was before THEtv, from the backup: the apps THEtv turned off
are turned on, the TV's own home screen, screensaver and accessibility services come back,
and THEtv is uninstalled. A TV set up with the computer installer (no backup here) gets its
known launchers back the same way.

THEtv.apk comes with the integration (thetv/THEtv.apk, added by THEsmartHome's payload), or from
<config>/thesmarthome/THEtv.apk.
"""

from __future__ import annotations

from collections.abc import Callable
import logging
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..rename import async_load_store
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

THETV = "se.thesmarthome.thetv"
# THEtv's app before it was renamed (it was called Nova). Installing THEtv removes it.
OLD_THETV = "se.nova.tv"
ADB_PORT = 5555
# How long the TV's "Allow USB debugging?" question waits for someone with the remote.
APPROVE_TIMEOUT = 120
TMP_APK = "/data/local/tmp/thetv.apk"
# Home screens that are never turned off: the system's own fallbacks.
KEEP_HOME = {THETV, "com.android.tv.settings", "com.android.settings"}
# Launchers turned off by the older scripts, turned on again by restore().
OLD_LAUNCHERS = ["com.google.android.tvlauncher", "com.google.android.apps.tv.launcherx", "com.google.android.leanbacklauncher"]

# The steps, in order, as shown on the card and the panels.
STEPS = ["connecting", "approve", "checking", "backup", "installing", "home", "done"]


class TvInstallError(Exception):
    """key: a translation key (strings.json, and the panels' own texts)."""

    def __init__(self, key: str, detail: str = "") -> None:
        super().__init__(f"{key}: {detail}" if detail else key)
        self.key = key
        self.detail = detail


def apk_path(hass: HomeAssistant) -> Path | None:
    for path in (Path(__file__).parent / "thetv" / "THEtv.apk", Path(hass.config.path("thesmarthome", "THEtv.apk"))):
        if path.is_file():
            return path
    return None


def _signer(keyfile: str) -> Any:
    from adb_shell.auth.keygen import keygen  # noqa: PLC0415
    from adb_shell.auth.sign_pythonrsa import PythonRSASigner  # noqa: PLC0415

    if not Path(keyfile).is_file():
        keygen(keyfile)
    priv = Path(keyfile).read_text()
    pub = Path(keyfile + ".pub").read_text()
    return PythonRSASigner(pub, priv)


class Tv:
    """One ADB connection to a TV."""

    def __init__(self, device: Any) -> None:
        self.device = device

    async def sh(self, command: str, timeout: float = 30) -> str:
        out = await self.device.shell(command, read_timeout_s=timeout, timeout_s=timeout)
        return (out or "").replace("\r", "").strip()

    async def homes(self) -> list[str]:
        """Every home screen that is turned on, except THEtv and the system's fallbacks."""
        out = await self.sh("cmd package query-activities --brief -a android.intent.action.MAIN -c android.intent.category.HOME")
        found = {line.strip().split("/", 1)[0] for line in out.splitlines() if "/" in line}
        return sorted(found - KEEP_HOME)

    async def serial(self, host: str) -> str:
        """The TV's own ID for its backup: its serial number, else its address."""
        for prop in ("ro.serialno", "ro.boot.serialno"):
            value = (await self.sh(f"getprop {prop}")).strip()
            if value and value.lower() not in ("unknown", "0123456789abcdef"):
                return value
        return host

    async def close(self) -> None:
        try:
            await self.device.close()
        except Exception:  # noqa: BLE001 - closing a broken connection
            pass


async def connect(hass: HomeAssistant, host: str, on_approve: Callable[[], None] | None = None) -> Tv:
    """Connect to the TV's ADB. on_approve: called when the TV asks the user to allow Home Assistant."""
    from adb_shell.adb_device_async import AdbDeviceTcpAsync  # noqa: PLC0415
    from adb_shell.exceptions import AdbConnectionError, DeviceAuthError, TcpTimeoutException  # noqa: PLC0415

    signer = await hass.async_add_executor_job(_signer, hass.config.path(".storage", f"{DOMAIN}_adbkey"))
    device = AdbDeviceTcpAsync(host, ADB_PORT, default_transport_timeout_s=10)

    def waiting(_device: Any) -> None:
        if on_approve:
            on_approve()

    try:
        ok = await device.connect(rsa_keys=[signer], auth_timeout_s=APPROVE_TIMEOUT, auth_callback=waiting)
    except DeviceAuthError as err:
        raise TvInstallError("adb_not_allowed") from err
    except TcpTimeoutException as err:
        raise TvInstallError("adb_timeout") from err
    except (OSError, AdbConnectionError) as err:
        raise TvInstallError("adb_refused", str(err)) from err
    if not ok:
        raise TvInstallError("adb_not_allowed")
    return Tv(device)


def is_ours(component: str) -> bool:
    """A component (package/activity) of THEtv's app, under its name now or from before."""
    return any(component.startswith(f"{package}/") for package in (THETV, OLD_THETV))


async def _remove_old_app(tv: Any) -> None:
    """THEtv's app from before the rename (Nova), with its key service, if it is there."""
    if f"package:{OLD_THETV}" not in (await tv.sh(f"pm list packages {OLD_THETV}")).splitlines():
        return
    have = await tv.sh("settings get secure enabled_accessibility_services")
    keep = ":".join(s for s in have.split(":") if s and s != "null" and not s.startswith(f"{OLD_THETV}/"))
    if keep != have:
        await tv.sh(f"settings put secure enabled_accessibility_services {keep}" if keep else "settings delete secure enabled_accessibility_services")
    await tv.sh(f"pm uninstall {OLD_THETV}")


class TvInstaller:
    """Installs and restores; keeps the backups (per TV serial number)."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        # The key and "disabled_by_nova" below are from when the app was called Nova; kept so
        # the backups of TVs set up then are still found.
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}_nova_backups")
        self.backups: dict[str, dict[str, Any]] | None = None

    async def _load(self) -> dict[str, dict[str, Any]]:
        if self.backups is None:
            self.backups = dict((await async_load_store(self.hass, self._store) or {}).get("tvs", {}))
        return self.backups

    def _save(self) -> None:
        self._store.async_delay_save(lambda: {"tvs": self.backups or {}}, 1)

    async def install(self, host: str, step: Callable[[str], None]) -> dict[str, str]:
        """Install THEtv as the TV's home screen. Returns the TV's model and Android version."""
        apk = apk_path(self.hass)
        if apk is None:
            raise TvInstallError("no_apk")
        backups = await self._load()
        step("connecting")
        tv = await connect(self.hass, host, lambda: step("approve"))
        try:
            step("checking")
            model = await tv.sh("getprop ro.product.model")
            version = await tv.sh("getprop ro.build.version.release")
            sdk = await tv.sh("getprop ro.build.version.sdk")
            features = await tv.sh("pm list features")
            if "android.software.leanback" not in features and "android.hardware.type.television" not in features:
                raise TvInstallError("not_android_tv", model)
            if not sdk.isdigit() or int(sdk) < 26:
                raise TvInstallError("android_too_old", version)

            step("backup")
            key = await tv.serial(host)
            home = (await tv.sh("cmd package resolve-activity --brief -a android.intent.action.MAIN -c android.intent.category.HOME")).splitlines()
            home_now = next((line.strip() for line in reversed(home) if "/" in line), "")
            old = backups.get(key) or backups.pop(host, None) or {}
            backups[key] = {
                "host": host,
                "model": model,
                "android": version,
                "time": dt_util.utcnow().isoformat(),
                # The first backup's home screen and screensaver are the TV's own: keep them.
                "home": old.get("home") or ("" if is_ours(home_now) else home_now),
                "screensaver": old.get("screensaver") or await tv.sh("settings get secure screensaver_components"),
                "accessibility": await tv.sh("settings get secure enabled_accessibility_services"),
                "disabled_before": (await tv.sh("pm list packages -d")).splitlines(),
                "disabled_by_nova": old.get("disabled_by_nova", []),
            }
            self._save()

            step("installing")
            await tv.device.push(str(apk), TMP_APK, read_timeout_s=60)
            result = await tv.sh(f"pm install -r {TMP_APK}", timeout=120)
            await tv.sh(f"rm -f {TMP_APK}")
            if "Success" not in result:
                raise TvInstallError("install_failed", result[-300:])
            await _remove_old_app(tv)
            await tv.sh(f"settings put secure screensaver_components {THETV}/.TvDream")
            await tv.sh("settings put secure screensaver_enabled 1")
            keys = f"{THETV}/{THETV}.TvKeys"
            have = await tv.sh("settings get secure enabled_accessibility_services")
            if keys not in have.split(":"):
                value = keys if have in ("", "null") else f"{have}:{keys}"
                await tv.sh(f"settings put secure enabled_accessibility_services {value}")
                await tv.sh("settings put secure accessibility_enabled 1")

            step("home")
            refused = []
            for package in await tv.homes():
                if "disabled" in await tv.sh(f"pm disable-user --user 0 {package}"):
                    if package not in backups[key]["disabled_by_nova"]:
                        backups[key]["disabled_by_nova"].append(package)
                else:
                    refused.append(package)
            self._save()
            await tv.sh(f"cmd package set-home-activity {THETV}/.MainActivity")
            await tv.sh(f"am start -n {THETV}/.MainActivity")
            await tv.sh("input keyevent KEYCODE_HOME")
            if refused:
                _LOGGER.warning("%s keeps its own home screen (%s); THEtv is installed as an app", host, ", ".join(refused))
            step("done")
            return {"model": model, "android": version, "refused": ", ".join(refused)}
        except TvInstallError:
            raise
        except Exception as err:
            _LOGGER.exception("Installing THEtv on %s failed", host)
            raise TvInstallError("install_failed", str(err)) from err
        finally:
            await tv.close()

    async def restore(self, host: str) -> None:
        """The TV as it was before THEtv, from the backup, and THEtv uninstalled."""
        backups = await self._load()
        tv = await connect(self.hass, host)
        try:
            key = await tv.serial(host)
            if key not in backups:
                # An older backup, kept per address.
                key = next((k for k, b in backups.items() if k == host or b.get("host") == host), key)
            backup = backups.get(key, {})
            disabled = await tv.sh("pm list packages -d")
            for package in [*backup.get("disabled_by_nova", []), *OLD_LAUNCHERS]:
                if f"package:{package}" in disabled.splitlines():
                    await tv.sh(f"pm enable {package}")
            home = backup.get("home", "")
            if home and not is_ours(home):
                await tv.sh(f"cmd package set-home-activity {home}")
            saver = backup.get("screensaver", "")
            if saver and saver != "null" and not is_ours(saver):
                await tv.sh(f"settings put secure screensaver_components {saver}")
            have = await tv.sh("settings get secure enabled_accessibility_services")
            keep = ":".join(s for s in have.split(":") if s and s != "null" and not is_ours(s))
            if keep != have:
                await tv.sh(f"settings put secure enabled_accessibility_services {keep}" if keep else "settings delete secure enabled_accessibility_services")
            await _remove_old_app(tv)
            uninstalled = await tv.sh(f"pm uninstall {THETV}")
            if "Success" not in uninstalled:
                _LOGGER.warning("Could not uninstall THEtv from %s: %s", host, uninstalled)
            await tv.sh("input keyevent KEYCODE_HOME")
        finally:
            await tv.close()
        if key in backups:
            backups[key]["disabled_by_nova"] = []
            backups[key]["restored"] = dt_util.utcnow().isoformat()
            self._save()


def get(hass: HomeAssistant) -> TvInstaller:
    data = hass.data.setdefault(DOMAIN, {})
    if "thetv_installer" not in data:
        data["thetv_installer"] = TvInstaller(hass)
    return data["thetv_installer"]
