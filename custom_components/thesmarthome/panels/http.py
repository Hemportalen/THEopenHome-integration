"""Serves the panel UI at /thesmarthome-panel/.

The page itself holds nothing secret: it logs in to Home Assistant like the
normal frontend (with trusted_networks the panel user is logged in without a
keyboard) and then talks over the websocket API.
"""

from __future__ import annotations

import json
from pathlib import Path

from aiohttp import web

from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.core import HomeAssistant

from . import phone_input
from .const import FRONTEND_DIR, OLD_URL_BASE, PANEL_FILES_DIR, URL_BASE

# What an agent from before the rename to THEsmartHome runs after updating itself.
OLD_AGENT_FILE = "theopenhome_panel_agent.py"
AGENT_FILE = "thesmarthome_panel_agent.py"


class PanelIndexView(HomeAssistantView):
    """The panel's HTML page."""

    url = URL_BASE + "/"
    name = "thesmarthome_panels:index"
    requires_auth = False

    def __init__(self, html: str) -> None:
        self._html = html

    async def get(self, request: web.Request) -> web.Response:
        return web.Response(text=self._html, content_type="text/html", headers={"Cache-Control": "no-cache"})


class OldPanelIndexView(HomeAssistantView):
    """The panel page's address from before the rename: sends the kiosk on to the new one."""

    url = OLD_URL_BASE + "/"
    name = "thesmarthome_panels:old_index"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        target = URL_BASE + "/" + (f"?{request.query_string}" if request.query_string else "")
        raise web.HTTPFound(target)


def old_agent_manifest(agent_dir: Path) -> dict:
    """The agent's manifest for an agent from before the rename.

    An old agent writes every file in the manifest to its own folder and then starts
    theopenhome_panel_agent.py again, so the new agent is listed under that name too.
    On its first start the new agent moves the panel to the new names.
    """
    manifest = json.loads((agent_dir / "manifest.json").read_text(encoding="utf-8"))
    files = dict(manifest.get("files", {}))
    if AGENT_FILE in files:
        files[OLD_AGENT_FILE] = files[AGENT_FILE]
    return {**manifest, "files": files}


class OldAgentView(HomeAssistantView):
    """The agent's update files at the address an agent from before the rename asks for."""

    url = OLD_URL_BASE + "/agent/{name}"
    name = "thesmarthome_panels:old_agent"
    requires_auth = False

    def __init__(self, agent_dir: Path) -> None:
        self._dir = agent_dir

    async def get(self, request: web.Request, name: str) -> web.Response:
        hass = request.app["hass"] if "hass" in request.app else None
        if name == "manifest.json":
            if hass is not None:
                manifest = await hass.async_add_executor_job(old_agent_manifest, self._dir)
            else:
                manifest = old_agent_manifest(self._dir)
            return web.json_response(manifest, headers={"Cache-Control": "no-cache"})
        if name == OLD_AGENT_FILE:
            name = AGENT_FILE
        if "/" in name or name.startswith(".") or not (self._dir / name).is_file():
            raise web.HTTPNotFound
        return web.FileResponse(self._dir / name, headers={"Cache-Control": "no-cache"})


async def async_register(hass: HomeAssistant) -> None:
    index = FRONTEND_DIR / "index.html"
    if not index.is_file():
        raise FileNotFoundError(f"Panel UI is missing: {index}. Run scripts/sync-frontend.sh.")
    html = await hass.async_add_executor_job(index.read_text, "utf-8")
    hass.http.register_view(PanelIndexView(html))
    # Panels set up before the rename to THEsmartHome still use the old address until
    # their agent has updated itself and moved them over.
    hass.http.register_view(OldPanelIndexView())
    hass.http.register_view(OldAgentView(PANEL_FILES_DIR / "agent"))
    phone_input.async_register(hass)
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(URL_BASE + "/assets", str(FRONTEND_DIR / "assets"), cache_headers=True),
            # The agent downloads its updates from here. Nothing in it is secret.
            StaticPathConfig(URL_BASE + "/agent", str(PANEL_FILES_DIR / "agent"), cache_headers=False),
        ]
    )
