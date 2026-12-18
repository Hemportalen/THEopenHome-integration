"""Settings for the panels, stored in Home Assistant.

Nothing hard to recreate lives on a panel. House-wide settings, each panel's
own settings, people and approved vehicles are kept here, and every panel's
settings are also published as a retained MQTT message so the panel agent
(orientation, brightness) has them even before the UI has loaded.

The keys follow the panel UI's own names (from the prototype), so the UI can use
them without translation.
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import secrets
from typing import Any

import voluptuous as vol

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store

from ..rename import async_load_store
from .const import SIGNAL_SETTINGS, STORAGE_KEY, STORAGE_VERSION

THEMES = ["ljus", "sand", "mork", "natt"]
VIEWS = ["modern", "claude", "kompakt", "minimal"]
LANGS = ["sv", "en", "de", "fr", "nb", "da", "es", "fi"]

DEFAULT_HOUSE: dict[str, Any] = {
    "theme": "sand",
    "vy": "modern",
    "autoNight": True,
    "lang": "sv",
    "alarmEnabled": True,
    "handover": False,
    "ss": {"on": True, "wait": 120, "greet": True, "kind": "modern", "music": False},
}

DEFAULT_PANEL: dict[str, Any] = {
    "name": "",
    "room": None,
    "sync": True,
    "own": "sand",
    "vy": "modern",
    "bg": "ingen",
    "bgStr": "medel",
    "bri": 80,
    "dark": "auto",
    "orient": "port",
    "rooms": None,
    "layout": "standard",
    "menu": None,  # the menu items in order; None: the layout's own menu
    "btName": "",  # the Bluetooth proxy's name in Home Assistant; empty: "<panel> Bluetooth"
}

HOUSE_SCHEMA = vol.Schema(
    {
        vol.Optional("theme"): vol.In(THEMES),
        vol.Optional("vy"): vol.In(VIEWS),
        vol.Optional("autoNight"): bool,
        vol.Optional("lang"): vol.In(LANGS),
        vol.Optional("alarmEnabled"): bool,
        vol.Optional("ss"): vol.Schema(
            {
                vol.Optional("on"): bool,
                vol.Optional("wait"): vol.All(vol.Coerce(int), vol.Range(min=10, max=3600)),
                vol.Optional("greet"): bool,
                vol.Optional("kind"): vol.In(["modern", "cris"]),
                vol.Optional("music"): bool,
            }
        ),
    }
)

MENU_ITEMS = ["hem", "rum", "sak", "hus", "pool", "spot", "ai", "set"]


def _menu(items: list[str]) -> list[str]:
    """No item twice, and Hem and Inställningar always there."""
    out = list(dict.fromkeys(items))
    if "hem" not in out or "set" not in out:
        raise vol.Invalid("the menu needs hem and set")
    return out


PANEL_SCHEMA = vol.Schema(
    {
        vol.Optional("name"): vol.All(str, vol.Length(max=40)),
        vol.Optional("room"): vol.Any(None, str),
        vol.Optional("sync"): bool,
        vol.Optional("own"): vol.In(THEMES),
        vol.Optional("vy"): vol.In(VIEWS),
        vol.Optional("bg"): vol.All(str, vol.Length(max=200)),
        vol.Optional("bgStr"): vol.In(["lag", "medel", "hog"]),
        vol.Optional("bri"): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
        vol.Optional("dark"): vol.In(["auto", "mork", "ljus"]),
        vol.Optional("orient"): vol.In(["port", "land"]),
        vol.Optional("rooms"): vol.Any(None, [str]),
        # "entre": the entrance layout (its own Home cards and menu), see the prototype.
        # "sovrum": the bedroom layout, Standard plus colour and effects for the room's RGB lights.
        vol.Optional("layout"): vol.In(["standard", "entre", "sovrum"]),
        vol.Optional("btName"): vol.All(str, vol.Strip, vol.Length(max=40)),
        # The menu, in order. Hem and Inställningar (set) are always in it.
        vol.Optional("menu"): vol.Any(None, vol.All([vol.In(MENU_ITEMS)], _menu)),
    }
)

DEFAULT_HANDOVER: dict[str, Any] = {
    "active": False,  # the new owner's Välkommen hem is running
    "since": None,  # when the house was handed over (epoch seconds)
    "tempPin": False,  # the house code is still the one-time code the seller handed over
    "owner": False,  # the new owner's Home Assistant account is made
    "done": [],  # the Välkommen hem steps the new owner has done
    "sellers": [],  # user IDs of the previous owners, made inactive when the owner account is taken over
}
HANDOVER_STEPS = ["pin", "account", "people", "voices", "cars", "alarm", "accounts"]

PERSON_SCHEMA = vol.Schema(
    {
        vol.Required("id"): vol.Coerce(int),
        vol.Required("name"): vol.All(str, vol.Length(min=1, max=40)),
        vol.Optional("room"): vol.Any(None, str),
        vol.Optional("role"): vol.In(["vuxen", "barn"]),
        vol.Optional("home"): bool,
        vol.Optional("voice"): bool,  # the house knows the voice (Lär känna is done)
    }
)
PLATE_SCHEMA = vol.Schema(
    {vol.Required("id"): vol.Coerce(int), vol.Required("plate"): vol.All(str, vol.Length(min=2, max=10))}
)


def _hash_pin(pin: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt.encode(), 100_000).hex()


def _merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


class PanelStore:
    """Load, change and save the panel settings."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.data: dict[str, Any] = {}

    async def async_load(self) -> None:
        stored = await async_load_store(self.hass, self._store) or {}
        self.data = {
            "house": _merge(DEFAULT_HOUSE, stored.get("house", {})),
            "panels": {k: _merge(DEFAULT_PANEL, v) for k, v in stored.get("panels", {}).items()},
            "people": stored.get("people", []),
            "plates": stored.get("plates", []),
            "pin": stored.get("pin"),  # {"salt": ..., "hash": ...} or None
            # The owner change (see handover.py). sellers: the previous owners' user IDs, never shown.
            "handover": {**DEFAULT_HANDOVER, **stored.get("handover", {})},
        }

    @callback
    def _changed(self, panel_id: str | None = None) -> None:
        self._store.async_delay_save(lambda: self.data, 1)
        async_dispatcher_send(self.hass, SIGNAL_SETTINGS, panel_id)

    def public(self) -> dict[str, Any]:
        """Everything a panel may read (never the PIN hash)."""
        return {
            "house": self.data["house"],
            "panels": self.data["panels"],
            "people": self.data["people"],
            "plates": self.data["plates"],
            "hasPin": bool(self.data.get("pin")),
            "handover": {k: v for k, v in self.data["handover"].items() if k != "sellers"},
        }

    def panel(self, panel_id: str) -> dict[str, Any]:
        return self.data["panels"].get(panel_id) or copy.deepcopy(DEFAULT_PANEL)

    @callback
    def ensure_panel(self, panel_id: str, name: str | None = None) -> None:
        if panel_id not in self.data["panels"]:
            self.data["panels"][panel_id] = _merge(DEFAULT_PANEL, {"name": name or panel_id})
            self._changed(panel_id)

    @callback
    def remove_panel(self, panel_id: str) -> None:
        if self.data["panels"].pop(panel_id, None) is not None:
            self._changed(panel_id)

    @callback
    def update_house(self, patch: dict[str, Any]) -> None:
        self.data["house"] = _merge(self.data["house"], HOUSE_SCHEMA(patch))
        self._changed()

    @callback
    def update_panel(self, panel_id: str, patch: dict[str, Any]) -> None:
        self.data["panels"][panel_id] = _merge(self.panel(panel_id), PANEL_SCHEMA(patch))
        self._changed(panel_id)

    @callback
    def set_people(self, people: list[dict[str, Any]]) -> None:
        self.data["people"] = [PERSON_SCHEMA(p) for p in people]
        self._changed()

    @callback
    def set_plates(self, plates: list[dict[str, Any]]) -> None:
        self.data["plates"] = [PLATE_SCHEMA(p) for p in plates]
        self._changed()

    def check_pin(self, pin: str, first_setup: bool = False) -> bool:
        """True if pin is the house code.

        With no code set yet nothing opens. Only admin (first_setup) then takes any
        4 digits, so that the code can be set from the panel.
        """
        stored = self.data.get("pin")
        if not stored:
            return first_setup and len(pin) == 4 and pin.isdigit()
        return hmac.compare_digest(_hash_pin(pin, stored["salt"]), stored["hash"])

    @callback
    def set_pin(self, old: str, new: str) -> bool:
        if not (len(new) == 4 and new.isdigit()) or not self.check_pin(old, first_setup=True):
            return False
        self._store_pin(new)
        if self.data["handover"]["tempPin"]:
            self.data["handover"]["tempPin"] = False
            if self.data["handover"]["active"]:
                self._mark("pin")
        self._changed()
        return True

    def _store_pin(self, pin: str) -> None:
        salt = secrets.token_hex(16)
        self.data["pin"] = {"salt": salt, "hash": _hash_pin(pin, salt)}

    @callback
    def reset_pin(self, temp_pin: str) -> None:
        """A forgotten or lost house code: a new one-time code, to be changed on the panel."""
        self._store_pin(temp_pin)
        self.data["handover"]["tempPin"] = True
        self._changed()

    # -------------------------------------------------------------- owner change

    @callback
    def hand_over(self, temp_pin: str, sellers: list[str], since: float) -> None:
        """The seller handed the house over: no people, no cars, a one-time house code."""
        self.data["people"] = []
        self.data["plates"] = []
        self._store_pin(temp_pin)
        self.data["handover"] = {
            **DEFAULT_HANDOVER,
            "active": True,
            "since": since,
            "tempPin": True,
            "sellers": sellers,
            "done": [],
        }
        self.data["house"]["handover"] = True
        self._changed()

    def _mark(self, step: str) -> None:
        done = self.data["handover"]["done"]
        if step in HANDOVER_STEPS and step not in done:
            done.append(step)

    @callback
    def handover_step(self, step: str, done: bool = True) -> None:
        if step not in HANDOVER_STEPS:
            raise vol.Invalid(f"unknown step {step}")
        if done:
            self._mark(step)
        elif step in self.data["handover"]["done"]:
            self.data["handover"]["done"].remove(step)
        self._changed()

    @callback
    def owner_made(self) -> None:
        self.data["handover"]["owner"] = True
        self.data["handover"]["sellers"] = []
        self._mark("account")
        self._changed()

    @callback
    def handover_finish(self) -> None:
        """Välkommen hem is done; the house is the new owner's."""
        since = self.data["handover"]["since"]
        self.data["handover"] = {**DEFAULT_HANDOVER, "since": since}
        self.data["house"]["handover"] = False
        self._changed()
