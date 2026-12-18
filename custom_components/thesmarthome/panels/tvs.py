"""THEtv: the TVs with THEtv, the room each stands in, and turning them on with infrared.

Each THEtv TV logs in to Home Assistant and says hello over the websocket
(thesmarthome_panels/tv/hello). While that subscription is open, and the TV says its
screen is on, the TV shows the doorbell and the cameras by itself (tv/alert.html).

When the TV is off or in standby, Home Assistant does it instead: when someone rings,
an unknown car comes (a plate not on the approved list, or one that could not be read;
alarm on or off), or the cameras see a person while the alarm is on, and someone is in
the TV's room
(its presence sensor), the TV is turned on with infrared (Home Assistant's infrared
platform, 2026.4 and later: ESPHome IR proxies, Broadlink, Shelly, ZHA ...). When the TV
has started, it shows the camera; when the camera goes away (the door is opened, a
choice is made on a panel, OK or Back on the remote, the room is empty) it is turned
off again.

The TV's power button is paired when the TV is added to a room (on a panel, or the card in
Home Assistant), and later from the TV's own settings: choose one of the house's IR
transmitters (the room's first), then press the power button on the TV's own remote,
pointed at that IR device, within five seconds. The button is learned as it is and sent
back the same way, so the TV's brand does not matter.

TVs paired earlier may still have a brand's ready code or Android TV Remote over the
network: those keep working, but are no longer offered.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store

from ..rename import async_load_store
from .const import DATA_HOUSE, DATA_STORE, DOMAIN

_LOGGER = logging.getLogger(__name__)

DATA_TVS = "tvs"
# A TV came, went, or turned its screen on or off (for its entities).
SIGNAL_TV = f"{DOMAIN}_tv"
STORE_KEY = f"{DOMAIN}.tvs"
# A TV woken by us shows the camera for at most this long after it starts.
WAKE_SECONDS = 180
# How long the learning waits for the remote's power button (the countdown on the panel
# starts when Learn is pressed, so the remote is already in hand).
LEARN_SECONDS = 5
# What the cameras see that turns a sleeping TV on (the doorbell always does).
WAKE_FOR = {"person", "face"}

# Ready codes of TVs paired before the power button was always learned (no longer offered).
PRESETS: dict[str, str] = {
    "samsung": "Samsung",
    "lg": "LG",
    "sony": "Sony",
    "philips": "Philips",
    "sharp": "Sharp",
    "vizio": "Vizio",
}
TOGGLE_PRESETS = {"philips"}
_RC5_TOGGLE = [0]


def _preset_command(brand: str, on: bool) -> Any:
    """The infrared-protocols command for a brand's power on (or off)."""
    if brand == "samsung":
        from infrared_protocols.codes.samsung.tv import SamsungTVCode  # noqa: PLC0415

        return (SamsungTVCode.POWER_ON if on else SamsungTVCode.POWER_OFF).to_command()
    if brand == "lg":
        from infrared_protocols.codes.lg.tv import LGTVCode  # noqa: PLC0415

        return (LGTVCode.POWER_ON if on else LGTVCode.POWER_OFF).to_command()
    if brand == "sharp":
        from infrared_protocols.codes.sharp.aquos_tv import SharpAquosTVCode  # noqa: PLC0415

        return (SharpAquosTVCode.POWER_ON if on else SharpAquosTVCode.POWER_OFF).to_command()
    if brand == "vizio":
        from infrared_protocols.codes.vizio.tv import VizioTVCode  # noqa: PLC0415

        return (VizioTVCode.POWER_ON if on else VizioTVCode.POWER_OFF).to_command()
    if brand == "sony":
        # Sony TVs (SIRC, 12 bit, address 1): 46 is power on, 47 power off.
        from infrared_protocols.commands.sony import SonyCommand  # noqa: PLC0415

        return SonyCommand(address=1, address_bits=5, command=46 if on else 47)
    if brand == "philips":
        # Philips TVs (RC-5, system 0): 12 is the power button (a toggle).
        from infrared_protocols.commands.rc5 import RC5Command  # noqa: PLC0415

        # RC-5 tells a new press from a held button by a toggle bit, which flips each time.
        _RC5_TOGGLE[0] ^= 1
        return RC5Command(address=0, command=12, toggle=_RC5_TOGGLE[0])
    raise HomeAssistantError(f"Unknown brand {brand}")


def _raw_command(timings: list[int], modulation: int | None) -> Any:
    """A learned button, sent back exactly as it was received."""
    from infrared_protocols.commands import Command  # noqa: PLC0415

    class Learned(Command):
        def get_raw_timings(self) -> list[int]:
            return list(timings)

    return Learned(modulation=modulation or 38000)


def supported(hass: HomeAssistant) -> bool:
    return "infrared" in hass.config.components


class TvManager:
    """The TVs, kept in their own store, and what is happening with each right now."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.store: Store[dict[str, Any]] = Store(hass, 1, STORE_KEY)
        self.tvs: dict[str, dict[str, Any]] = {}
        # TVs that have said hello and not yet gone: tv_id -> {"screen": bool, "push": callback}
        self.online: dict[str, dict[str, Any]] = {}
        # TVs we turned on: tv_id -> {"kind", "entity", "camera", "what", "at"}
        self.woke: dict[str, dict[str, Any]] = {}

    async def async_load(self) -> None:
        self.tvs = (await async_load_store(self.hass, self.store) or {}).get("tvs", {})

    def _save(self) -> None:
        self.store.async_delay_save(lambda: {"tvs": self.tvs}, 1)

    # --- What the TV says --------------------------------------------------------------

    @callback
    def hello(self, tv_id: str, name: str, room: str, screen: bool, push: Any) -> None:
        tv = self.tvs.setdefault(tv_id, {})
        if tv.get("name") != name or tv.get("room") != room:
            tv.update(name=name, room=room)
            self._save()
        self.online[tv_id] = {"screen": screen, "push": push}
        push(self.public(tv_id))
        async_dispatcher_send(self.hass, SIGNAL_TV, tv_id)

    @callback
    def bye(self, tv_id: str, push: Any) -> None:
        if self.online.get(tv_id, {}).get("push") is push:
            self.online.pop(tv_id, None)
            async_dispatcher_send(self.hass, SIGNAL_TV, tv_id)

    @callback
    def screen(self, tv_id: str, on: bool) -> None:
        if tv_id in self.online:
            self.online[tv_id]["screen"] = on
            async_dispatcher_send(self.hass, SIGNAL_TV, tv_id)

    def public(self, tv_id: str) -> dict[str, Any]:
        """What the TV gets back: its infrared settings, and why it was turned on, if we did."""
        tv = self.tvs.get(tv_id, {})
        woke = self.woke.get(tv_id)
        if woke and time.monotonic() - woke["at"] > WAKE_SECONDS:
            woke = None
        return {
            "room": self.room(tv_id),
            "emitter": tv.get("emitter"),
            "code": _code_info(tv.get("code")),
            "wake": {k: v for k, v in woke.items() if k != "at"} if woke else None,
        }

    def room(self, tv_id: str) -> str | None:
        """The TV's room: its device's area when it was added under Devices & services, else what it said."""
        device = dr.async_get(self.hass).async_get_device(identifiers={(DOMAIN, f"tv-{tv_id}")})
        if device and device.area_id:
            return device.area_id
        return self.tvs.get(tv_id, {}).get("room") or None

    @callback
    def forget(self, tv_id: str) -> None:
        self.tvs.pop(tv_id, None)
        self.woke.pop(tv_id, None)
        self._save()

    def _push(self, tv_id: str) -> None:
        if tv_id in self.online:
            self.online[tv_id]["push"](self.public(tv_id))

    @callback
    def set(self, tv_id: str, patch: dict[str, Any]) -> None:
        tv = self.tvs.setdefault(tv_id, {})
        if "emitter" in patch:
            tv["emitter"] = patch["emitter"] or None
            if not tv["emitter"] and (tv.get("code") or {}).get("kind") != "network":
                tv.pop("code", None)
        self._save()
        self._push(tv_id)
        async_dispatcher_send(self.hass, SIGNAL_TV, tv_id)

    async def done(self, tv_id: str, off: bool = True) -> None:
        """The TV's camera went away. If we turned the TV on, turn it off again (unless
        someone started using the remote meanwhile: then they are watching)."""
        if self.woke.pop(tv_id, None) and off:
            self._push(tv_id)
            await asyncio.sleep(1)
            await self.power(tv_id, on=False)

    # --- Infrared ----------------------------------------------------------------------

    def ir_devices(self) -> dict[str, Any]:
        """The IR transmitters in the house, each with the receiver its learning listens on."""
        if not supported(self.hass):
            return {"supported": False, "emitters": [], "receivers": []}
        from homeassistant.components import infrared  # noqa: PLC0415

        receivers = [self._describe(e) for e in getattr(infrared, "async_get_receivers", lambda _h: [])(self.hass)]
        emitters = [self._describe(e) for e in infrared.async_get_emitters(self.hass)]
        for emitter in emitters:
            emitter["receiver"] = self._receiver_for(emitter, receivers)
        return {"supported": True, "emitters": emitters, "receivers": receivers}

    def _receiver_for(self, emitter: dict[str, Any], receivers: list[dict[str, Any]]) -> dict[str, Any] | None:
        """Where the remote is pointed to learn for this transmitter: the same IR device when it
        can receive, else a receiver in the same room, else any."""
        reg = er.async_get(self.hass)
        device = getattr(reg.async_get(emitter["id"]), "device_id", None)
        same = [r for r in receivers if device and getattr(reg.async_get(r["id"]), "device_id", None) == device]
        room = [r for r in receivers if emitter["room"] and r["room"] == emitter["room"]]
        pick = (same or room or receivers or [None])[0]
        return {"id": pick["id"], "name": pick["name"], "same": bool(same)} if pick else None

    def _describe(self, entity_id: str) -> dict[str, Any]:
        state = self.hass.states.get(entity_id)
        entry = er.async_get(self.hass).async_get(entity_id)
        area_id = entry.area_id if entry else None
        if entry and not area_id and entry.device_id:
            from homeassistant.helpers import device_registry as dr  # noqa: PLC0415

            device = dr.async_get(self.hass).async_get(entry.device_id)
            area_id = device.area_id if device else None
        area = ar.async_get(self.hass).async_get_area(area_id) if area_id else None
        name = (state.attributes.get("friendly_name") if state else None) or entity_id
        return {"id": entity_id, "name": name, "room": area_id, "roomName": area.name if area else ""}

    async def power(self, tv_id: str, on: bool) -> bool:
        """Sends the TV's power code. A toggle is sent for off only when we turned it on."""
        tv = self.tvs.get(tv_id, {})
        code, emitter = tv.get("code"), tv.get("emitter")
        if code and code["kind"] == "network":
            # Google TV / Android TV over the network (Android TV Remote): no IR needed.
            try:
                await self.hass.services.async_call(
                    "remote", "turn_on" if on else "turn_off", {"entity_id": code["entity"]}, blocking=True
                )
            except (HomeAssistantError, ValueError) as err:
                _LOGGER.warning("Could not turn %s %s over the network: %s", tv.get("name") or tv_id, "on" if on else "off", err)
                return False
            return True
        if not code or not emitter or not supported(self.hass):
            return False
        from homeassistant.components import infrared  # noqa: PLC0415

        if code["kind"] == "preset":
            command = _preset_command(code["brand"], on)
        else:
            command = _raw_command(code["timings"], code.get("modulation"))
        try:
            await infrared.async_send_command(self.hass, emitter, command)
        except HomeAssistantError as err:
            _LOGGER.warning("Could not turn %s %s with infrared: %s", tv.get("name") or tv_id, "on" if on else "off", err)
            return False
        return True

    async def test(self, tv_id: str) -> bool:
        """Turns the TV off, and on again ten seconds later."""
        if not await self.power(tv_id, on=False):
            return False
        await asyncio.sleep(10)
        return await self.power(tv_id, on=True)

    async def learn(self, tv_id: str, receiver: str | None = None) -> bool:
        """Waits for the power button of the TV's own remote, and keeps it as the TV's code.
        Without a receiver, listens on the one that belongs to the TV's IR transmitter."""
        if not supported(self.hass):
            return False
        from homeassistant.components import infrared  # noqa: PLC0415

        if not receiver:
            emitter = self.tvs.get(tv_id, {}).get("emitter")
            found = next((e for e in self.ir_devices()["emitters"] if e["id"] == emitter), None)
            if not found or not found["receiver"]:
                return False
            receiver = found["receiver"]["id"]

        got: asyncio.Future = self.hass.loop.create_future()

        @callback
        def signal(sig: Any) -> None:
            if not got.done() and len(sig.timings) >= 8:
                got.set_result(sig)

        unsub = infrared.async_subscribe_receiver(self.hass, receiver, signal)
        try:
            sig = await asyncio.wait_for(got, LEARN_SECONDS)
        except TimeoutError:
            return False
        finally:
            unsub()
        tv = self.tvs.setdefault(tv_id, {})
        tv["code"] = {"kind": "learned", "timings": list(sig.timings), "modulation": getattr(sig, "modulation", None)}
        self._save()
        self._push(tv_id)
        return True

    # --- The doorbell and the cameras -----------------------------------------------

    @callback
    def async_start(self) -> None:
        self._unsub = self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._changed)

        @callback
        def device_changed(event: Event) -> None:
            # A TV moved to another room under Devices & services: tell it.
            device = dr.async_get(self.hass).async_get(event.data["device_id"])
            for domain, ident in device.identifiers if device else ():
                if domain == DOMAIN and ident.startswith("tv-"):
                    self._push(ident[3:])

        self._unsub_dev = self.hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, device_changed)

    @callback
    def _changed(self, event: Event) -> None:
        entity_id = event.data["entity_id"]
        model = self.hass.data[DOMAIN][DATA_HOUSE].model
        roles = model["house"]
        bell = entity_id in roles.get("doorbell", [])
        detect = entity_id in roles.get("detections", [])
        car = entity_id in roles.get("plate_events", [])
        if not (bell or detect or car):
            return
        new, old = event.data.get("new_state"), event.data.get("old_state")
        # An event entity's state is the time it last fired; a restart restores it.
        if new is None or old is None or new.state == old.state or old.state == "unavailable":
            return
        what = new.attributes.get("event_type")
        if car:
            # An unknown car, whether the alarm is on or not.
            if self._approved(new.attributes.get("license_plate")):
                return
            what = "unknown_vehicle"
        elif detect:
            alarm = self.hass.states.get((roles.get("alarm") or [""])[0])
            if not alarm or not alarm.state.startswith(("armed", "triggered")):
                return
            if what not in WAKE_FOR:
                return
        wake = {
            "kind": "bell" if bell else "detect",
            "entity": entity_id,
            "camera": model.get("camera_of", {}).get(entity_id),
            "what": what,
        }
        for tv_id in list(self.tvs):
            self.hass.async_create_task(self._maybe_wake(tv_id, wake))

    async def _maybe_wake(self, tv_id: str, wake: dict[str, Any]) -> None:
        tv = self.tvs[tv_id]
        if self.online.get(tv_id, {}).get("screen"):
            return  # the TV is on and shows it by itself
        code = tv.get("code")
        if not code or (code["kind"] != "network" and not tv.get("emitter")) or not self._present(self.room(tv_id)):
            return
        if not await self.power(tv_id, on=True):
            return
        self.woke[tv_id] = {**wake, "at": time.monotonic()}
        self._push(tv_id)

    def _approved(self, plate: Any) -> bool:
        """A car whose plate is on the approved list (an unread plate is unknown)."""
        if not plate:
            return False
        from .plates import normalize  # noqa: PLC0415

        approved = {normalize(p["plate"]) for p in self.hass.data[DOMAIN][DATA_STORE].data["plates"]}
        return normalize(str(plate)) in approved

    def _present(self, room_id: str | None) -> bool:
        rooms = self.hass.data[DOMAIN][DATA_HOUSE].model.get("rooms", [])
        room = next((r for r in rooms if r.get("id") == room_id), None)
        if not room:
            return False
        return any((s := self.hass.states.get(e)) and s.state == "on" for e in room.get("presence", []))


def _code_info(code: dict[str, Any] | None) -> dict[str, Any] | None:
    """The code as the TV shows it (a learned code's timings stay here)."""
    if not code:
        return None
    if code["kind"] == "preset":
        return {"kind": "preset", "brand": code["brand"], "name": PRESETS.get(code["brand"], code["brand"])}
    if code["kind"] == "network":
        return {"kind": "network", "entity": code["entity"]}
    return {"kind": "learned"}


@callback
def async_start(hass: HomeAssistant) -> TvManager:
    manager = TvManager(hass)
    hass.data[DOMAIN][DATA_TVS] = manager
    manager.async_start()
    return manager
