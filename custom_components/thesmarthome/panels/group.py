"""One discovered card per kind of device, not one per device.

When many panels or TVs are found at once, the first one opens a card
("THEhomePanel (3)") and the next ones join it. The card lists every device
of that kind found and not added yet when it is opened. Devices that were
found but not chosen get a new card afterwards.

The same pattern is used by the THEsmartHome integration for THEwallSwitch
and Satellite1, so every THEsmartHome device is added the same way.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import SOURCE_INTEGRATION_DISCOVERY, ConfigFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later

from .const import DOMAIN, ENTRY_DOMAIN

DATA_PENDING = "pending"
CONF_GROUP = "group"
KEY = "key"  # the unique ID the device's entry will get
KIND_PANEL = "panel"
KIND_TV = "tv"
KIND_PLAIN_TV = "plain_tv"  # a TV that does not run THEtv yet (see tv_scan)

LABELS = {
    "sv": {"panel": "THEhomePanel", "tv": "THEtv", "plain_tv": "TV utan THEtv"},
    "en": {"panel": "THEhomePanel", "tv": "THEtv", "plain_tv": "TV without THEtv"},
}


@callback
def pending(hass: HomeAssistant, kind: str) -> dict[str, dict[str, Any]]:
    """Found and not added yet: {unique id: info}."""
    store = hass.data.setdefault(DOMAIN, {}).setdefault(DATA_PENDING, {})
    found: dict[str, dict[str, Any]] = store.setdefault(kind, {})
    added = {entry.unique_id for entry in hass.config_entries.async_entries(ENTRY_DOMAIN)}
    for key in [k for k in found if k in added]:
        found.pop(key)
    return found


@callback
def remember(hass: HomeAssistant, kind: str, info: dict[str, Any]) -> None:
    pending(hass, kind)[info[KEY]] = info


@callback
def forget(hass: HomeAssistant, kind: str, key: str) -> None:
    pending(hass, kind).pop(key, None)


@callback
def joined_other_card(flow: ConfigFlow, kind: str) -> bool:
    """True if a card for this kind is already open; this device was added to it."""
    count = len(pending(flow.hass, kind))
    for other in flow._async_in_progress(include_uninitialized=True):  # noqa: SLF001
        if other["flow_id"] != flow.flow_id and other["context"].get(CONF_GROUP) == kind:
            set_title(flow.hass, other["context"], kind, count)
            return True
    flow.context[CONF_GROUP] = kind
    set_title(flow.hass, flow.context, kind, count)
    return False


def label(hass: HomeAssistant, kind: str) -> str:
    language = (hass.config.language or "en").split("-")[0]
    return LABELS.get(language, LABELS["en"]).get(kind, kind)


def set_title(hass: HomeAssistant, context: dict[str, Any], kind: str, count: int) -> None:
    context["title_placeholders"] = {"name": f"{label(hass, kind)} ({max(count, 1)})"}


@callback
def show_again_later(hass: HomeAssistant, kind: str) -> None:
    """Give devices that were found but not chosen their card back."""

    @callback
    def _start(_now: Any) -> None:
        if pending(hass, kind):
            hass.async_create_task(
                hass.config_entries.flow.async_init(
                    ENTRY_DOMAIN, context={"source": SOURCE_INTEGRATION_DISCOVERY}, data={CONF_GROUP: kind}
                )
            )

    async_call_later(hass, 1, _start)
