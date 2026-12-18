"""Licence plates read by the cameras (UniFi Protect), checked against the approved list.

UniFi Protect's vehicle event entity fires once per vehicle, with the plate in
its license_plate attribute when it could read it. For each read plate this:

- fires thesmarthome_plate_recognized {approved, camera} for the security package,
  which opens the gate for an approved vehicle. The plate itself is not in the
  event, so it never reaches automations, the log or MQTT from here;
- keeps the last few reads in memory for the panels' "Skyltläsning" card. They are
  not stored and are gone after a restart;
- marks an unknown car (a plate not on the approved list, or one that could not be
  read) as "unknown_car" {camera, time} in what the panels and TVs subscribe to. They
  show that camera, whether the alarm is on or not, where someone is in the room.
"""

from __future__ import annotations

from collections import deque
from typing import Any

from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from .const import DATA_HOUSE, DATA_STORE, DOMAIN, SIGNAL_SETTINGS

DATA_PLATES = "plates_seen"
DATA_UNKNOWN = "unknown_car"
EVENT_PLATE = "thesmarthome_plate_recognized"
KEEP = 8


def normalize(plate: str) -> str:
    """ "abc 123", "ABC-123" and "ABC123" are the same plate."""
    return "".join(ch for ch in plate.upper() if ch.isalnum())


def recent(hass: HomeAssistant) -> list[dict[str, Any]]:
    """The last plates read, newest first, as the panels show them."""
    seen: deque = hass.data[DOMAIN].get(DATA_PLATES) or deque()
    approved = {normalize(p["plate"]) for p in hass.data[DOMAIN][DATA_STORE].data["plates"]}
    return [{**s, "approved": normalize(s["plate"]) in approved} for s in seen]


@callback
def async_start(hass: HomeAssistant) -> None:
    hass.data[DOMAIN][DATA_PLATES] = deque(maxlen=KEEP)

    @callback
    def changed(event: Event) -> None:
        entity_id = event.data["entity_id"]
        model = hass.data[DOMAIN][DATA_HOUSE].model
        if entity_id not in model["house"].get("plate_events", []):
            return
        new, old = event.data.get("new_state"), event.data.get("old_state")
        # An event entity's state is the time it last fired. A restart or a reload
        # restores it without firing.
        if new is None or old is None or new.state == old.state or old.state == "unavailable":
            return
        plate = new.attributes.get("license_plate")
        camera = model.get("camera_of", {}).get(entity_id)
        approved_plates = {normalize(p["plate"]) for p in hass.data[DOMAIN][DATA_STORE].data["plates"]}
        if not plate or normalize(str(plate)) not in approved_plates:
            hass.data[DOMAIN][DATA_UNKNOWN] = {"camera": camera, "time": dt_util.utcnow().isoformat()}
        if not plate:
            async_dispatcher_send(hass, SIGNAL_SETTINGS, None)
            return
        name = model.get("names", {}).get(entity_id, "")
        hass.data[DOMAIN][DATA_PLATES].appendleft(
            {"plate": str(plate).upper(), "time": dt_util.utcnow().isoformat(), "camera": name}
        )
        approved = {normalize(p["plate"]) for p in hass.data[DOMAIN][DATA_STORE].data["plates"]}
        hass.bus.async_fire(EVENT_PLATE, {"approved": normalize(str(plate)) in approved, "camera": camera})
        async_dispatcher_send(hass, SIGNAL_SETTINGS, None)

    hass.data[DOMAIN]["unsub_plates"] = hass.bus.async_listen(EVENT_STATE_CHANGED, changed)
