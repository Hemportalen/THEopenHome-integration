"""The integrations and apps THEsmartHome builds on, set up by itself.

When the house is set up (and the option "Install companion integrations" is
on), THEsmartHome makes sure these are there:

- Meteorologisk institutt (Met.no), the weather for the home's position.
- On Home Assistant OS: the ESPHome Device Builder and Music Assistant apps
  (add-ons), installed and started. The Music Assistant integration that its
  app announces is added without asking.
- Without the Supervisor apps cannot be installed; a repair says what to do.

Each one is handled once: something the user removes afterwards is not put
back. The wall panels' own integration is copied by the installer (see
installer.install_integrations), not here.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging

from homeassistant.components import persistent_notification
from homeassistant.config_entries import SOURCE_HASSIO, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.hassio import is_hassio

from .const import COMPANIONS_DONE, DOMAIN, ISSUE_COMPANIONS, NOTIFY_COMPANIONS

_LOGGER = logging.getLogger(__name__)

MET = "met"
MUSIC_ASSISTANT = "music_assistant"
CONFIRM_WAIT = 120  # seconds to wait for Music Assistant to announce itself
CONFIRM_STEP = 5


@dataclass(frozen=True)
class App:
    """An app (add-on) from a store repository."""

    key: str
    name: str
    slug: str
    repository: str


APPS: tuple[App, ...] = (
    App("esphome", "ESPHome Device Builder", "5c53de3b_esphome", "https://github.com/esphome/home-assistant-addon"),
    App(
        MUSIC_ASSISTANT,
        "Music Assistant",
        "d5369777_music_assistant",
        "https://github.com/music-assistant/home-assistant-addon",
    ),
)

TEXT = {
    "en": {
        "title": "THEsmartHome set up companions",
        "intro": "THEsmartHome added what it builds on:",
        "failed": "Could not be set up (see the log):",
        MET: "Meteorologisk institutt (Met.no), weather for your home",
    },
    "sv": {
        "title": "THEsmartHome lade till kompletterande delar",
        "intro": "THEsmartHome lade till det som behövs:",
        "failed": "Kunde inte läggas till (se loggen):",
        MET: "Meteorologisk institutt (Met.no), väder för ditt hem",
    },
}


@dataclass
class Outcome:
    """What one run did."""

    added: list[str]
    failed: list[str]
    done: list[str]  # keys handled for good (added, or found already there)


def _text(hass: HomeAssistant) -> dict[str, str]:
    lang = (hass.config.language or "en").split("-")[0]
    return TEXT.get(lang, TEXT["en"])


async def async_run(hass: HomeAssistant, entry: ConfigEntry) -> Outcome:
    """Set up whatever is missing and not handled before; tell the user what was added."""
    done = set(entry.data.get(COMPANIONS_DONE, []))
    out = Outcome(added=[], failed=[], done=[])

    if MET not in done:
        await _async_met(hass, out)

    if is_hassio(hass):
        ir.async_delete_issue(hass, DOMAIN, ISSUE_COMPANIONS)
        for app in APPS:
            if app.key not in done:
                await _async_app(hass, app, out)
    else:
        _manual_issue(hass)

    if out.done:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, COMPANIONS_DONE: sorted(done | set(out.done))}
        )
    _notify(hass, out)
    return out


async def _async_met(hass: HomeAssistant, out: Outcome) -> None:
    if hass.config_entries.async_entries(MET, include_ignore=True):
        out.done.append(MET)
        return
    try:
        # The same start Home Assistant's own onboarding uses: the home's position, no questions.
        result = await hass.config_entries.flow.async_init(MET, context={"source": "onboarding"}, data={})
    except Exception:  # noqa: BLE001 - a companion must never stop the house
        _LOGGER.exception("THEsmartHome could not add Met.no")
        out.failed.append(_text(hass)[MET])
        return
    if result["type"] is FlowResultType.CREATE_ENTRY:
        out.added.append(_text(hass)[MET])
        out.done.append(MET)
    elif result.get("reason") == "already_configured":
        out.done.append(MET)
    else:
        # No home position yet; try again at the next start.
        _LOGGER.info("THEsmartHome did not add Met.no: %s", result.get("reason"))


async def _async_app(hass: HomeAssistant, app: App, out: Outcome) -> None:
    # Only on Home Assistant OS / Supervised, where hassio is loaded.
    from aiohasupervisor.models import StoreAddRepository  # noqa: PLC0415
    from homeassistant.components.hassio import (  # noqa: PLC0415
        AddonError,
        AddonManager,
        AddonState,
        get_supervisor_client,
    )

    manager = AddonManager(hass, _LOGGER, app.name, app.slug)
    try:
        try:
            info = await manager.async_get_addon_info()
        except AddonError:
            # Its store repository is not added yet.
            await get_supervisor_client(hass).store.add_repository(StoreAddRepository(repository=app.repository))
            info = await manager.async_get_addon_info()
        added = info.state is AddonState.NOT_INSTALLED
        if added:
            await manager.async_install_addon()
        if info.state is not AddonState.RUNNING:
            await manager.async_start_addon()
    except Exception:  # noqa: BLE001 - a companion must never stop the house
        _LOGGER.exception("THEsmartHome could not set up the %s app", app.name)
        out.failed.append(app.name)
        return
    if app.key == MUSIC_ASSISTANT:
        await _async_confirm_music_assistant(hass)
    if added:
        out.added.append(app.name)
    out.done.append(app.key)


async def _async_confirm_music_assistant(hass: HomeAssistant) -> None:
    """Add the Music Assistant integration its app announces, without asking the user."""
    if hass.config_entries.async_entries(MUSIC_ASSISTANT):
        return
    for _ in range(CONFIRM_WAIT // CONFIRM_STEP):
        for flow in hass.config_entries.flow.async_progress_by_handler(MUSIC_ASSISTANT):
            if flow["context"].get("source") != SOURCE_HASSIO or flow.get("step_id") != "hassio_confirm":
                continue
            try:
                await hass.config_entries.flow.async_configure(flow["flow_id"], {})
            except Exception:  # noqa: BLE001
                _LOGGER.exception("THEsmartHome could not add the Music Assistant integration")
            return
        await asyncio.sleep(CONFIRM_STEP)
    _LOGGER.info("Music Assistant did not announce itself; it shows under Discovered when it does")


def _manual_issue(hass: HomeAssistant) -> None:
    """Without the Supervisor: tell the user how to add the apps themselves."""
    if hass.config_entries.async_entries(MUSIC_ASSISTANT):
        ir.async_delete_issue(hass, DOMAIN, ISSUE_COMPANIONS)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_COMPANIONS,
        is_fixable=False,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_COMPANIONS,
        translation_placeholders={"apps": ", ".join(app.name for app in APPS)},
    )


def _notify(hass: HomeAssistant, out: Outcome) -> None:
    if not out.added and not out.failed:
        return
    text = _text(hass)
    lines: list[str] = []
    if out.added:
        lines += [text["intro"], *[f"- {name}" for name in out.added]]
    if out.failed:
        lines += ["", text["failed"], *[f"- {name}" for name in out.failed]]
    persistent_notification.async_create(hass, "\n".join(lines).strip(), title=text["title"], notification_id=NOTIFY_COMPANIONS)

