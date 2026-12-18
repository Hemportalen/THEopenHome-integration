"""Primary and secondary colour for WLED lights.

Home Assistant's WLED integration sets only the primary colour, while many
WLED effects use a second one. This sends both straight to the WLED
controller's JSON API (POST /json/state), for the controller behind each
light entity.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import color as color_util

_LOGGER = logging.getLogger(__name__)


def _rgb(hs: list[float]) -> list[int]:
    return list(color_util.color_hs_to_RGB(float(hs[0]), float(hs[1])))


def targets(hass: HomeAssistant, entity_ids: list[str]) -> dict[str, list[int | None]]:
    """The WLED controllers (host) and segments behind the entities. Other lights are left out.

    A segment light's unique id ends in _<segment>; the main light's is the MAC alone.
    """
    reg = er.async_get(hass)
    found: dict[str, list[int | None]] = {}
    for entity_id in entity_ids:
        ent = reg.async_get(entity_id)
        if ent is None or ent.platform != "wled" or ent.config_entry_id is None:
            continue
        entry = hass.config_entries.async_get_entry(ent.config_entry_id)
        host = entry.data.get("host") if entry else None
        if not host:
            continue
        _, _, tail = (ent.unique_id or "").rpartition("_")
        segment = int(tail) if tail.isdigit() else None
        found.setdefault(host, [])
        if segment not in found[host]:
            found[host].append(segment)
    return found


async def async_set_colors(
    hass: HomeAssistant, entity_ids: list[str], primary: list[float], secondary: list[float]
) -> int:
    """Set both colours on the lights' WLED segments. Returns how many controllers took it."""
    col = [_rgb(primary), _rgb(secondary)]
    session = async_get_clientsession(hass)
    done = 0
    for host, segments in targets(hass, entity_ids).items():
        seg: list[dict[str, Any]] = [{"col": col} if s is None else {"id": s, "col": col} for s in segments]
        try:
            async with session.post(f"http://{host}/json/state", json={"seg": seg}, timeout=10) as resp:
                if resp.status < 300:
                    done += 1
                else:
                    _LOGGER.warning("WLED %s answered %s", host, resp.status)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("WLED %s not reached: %s", host, err)
    return done
