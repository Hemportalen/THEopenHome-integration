"""Serves the panel UI at /theopenhome-panel/.

The page itself holds nothing secret: it logs in to Home Assistant like the
normal frontend (with trusted_networks the panel user is logged in without a
keyboard) and then talks over the websocket API.
"""

from __future__ import annotations

from aiohttp import web

from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.core import HomeAssistant

from . import phone_input
from .const import FRONTEND_DIR, PANEL_FILES_DIR, URL_BASE


class PanelIndexView(HomeAssistantView):
    """The panel's HTML page."""

    url = URL_BASE + "/"
    name = "theopenhome_panels:index"
    requires_auth = False

    def __init__(self, html: str) -> None:
        self._html = html

    async def get(self, request: web.Request) -> web.Response:
        return web.Response(text=self._html, content_type="text/html", headers={"Cache-Control": "no-cache"})


async def async_register(hass: HomeAssistant) -> None:
    index = FRONTEND_DIR / "index.html"
    if not index.is_file():
        raise FileNotFoundError(f"Panel UI is missing: {index}. Run scripts/sync-frontend.sh.")
    html = await hass.async_add_executor_job(index.read_text, "utf-8")
    hass.http.register_view(PanelIndexView(html))
    phone_input.async_register(hass)
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(URL_BASE + "/assets", str(FRONTEND_DIR / "assets"), cache_headers=True),
            # The agent downloads its updates from here. Nothing in it is secret.
            StaticPathConfig(URL_BASE + "/agent", str(PANEL_FILES_DIR / "agent"), cache_headers=False),
        ]
    )
