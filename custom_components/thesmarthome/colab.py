"""Training "Hej huset" in Google Colab, for a house without a computer for AI.

When THEaiBrain has no training command of its own (it runs as an app in Home
Assistant, or on a computer without a graphics card), "Optimera
väckningsordet" makes a one-time ticket. Home Assistant then shows a
notification with a link to the notebook and a code to paste into it. The
person presses Run all in Colab, and the rest happens by itself:

    GET  /api/thesmarthome/colab/package?ticket=   the recordings (zip)
    POST /api/thesmarthome/colab/progress?ticket=  how far it has come
    POST /api/thesmarthome/colab/result?ticket=    the new version (zip)
    POST /api/thesmarthome/colab/failed?ticket=    what went wrong

The notebook runs in Google's cloud, so it reaches Home Assistant through its
address on the internet (Home Assistant Cloud or your own). The views need no
login; the ticket is the key, and it works only for this one training, for at
most a day. They pass everything on to THEaiBrain, which checks the ticket
again.
"""

from __future__ import annotations

import base64
import hmac
import json
import logging
from typing import Any

from aiohttp import web
from homeassistant.components import persistent_notification
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
NOTEBOOK = (
    "https://colab.research.google.com/github/Hemportalen/THEsmartHome-apps/blob/main/theaibrain/colab/train_wake_word.ipynb"
)
NOTIFICATION = f"{DOMAIN}_colab"
VIEW_URL = "/api/thesmarthome/colab/{step}"
STEPS = {"package": "GET", "progress": "POST", "result": "POST", "failed": "POST"}
MAX_RESULT = 4 * 1024 * 1024


def code(url: str, ticket: str, word: str) -> str:
    """What the person pastes into the notebook: where to reach Home Assistant, and the ticket."""
    data = json.dumps({"url": url.rstrip("/"), "ticket": ticket, "word": word}, separators=(",", ":"))
    return base64.urlsafe_b64encode(data.encode()).decode().rstrip("=")


def external_url(hass: HomeAssistant) -> str | None:
    try:
        return get_url(hass, allow_internal=False, allow_ip=False, prefer_cloud=True)
    except NoURLAvailableError:
        return None


@callback
def notify(hass: HomeAssistant, ticket: str, word: str) -> None:
    """The link and the code, as a notification in Home Assistant."""
    sv = hass.config.language.startswith("sv")
    url = external_url(hass)
    if url is None:
        message = (
            "Väckningsordet tränas i Google Colab, men Colab når inte Home Assistant: det har ingen adress på "
            "internet. Slå på Home Assistant Cloud, eller ange en extern adress under Inställningar → System → "
            "Nätverk, och tryck sedan på Optimera väckningsordet igen."
            if sv
            else "The wake word is trained in Google Colab, but Colab cannot reach Home Assistant: it has no "
            "address on the internet. Turn on Home Assistant Cloud, or set an external URL under Settings → "
            "System → Network, then press Optimise the wake word again."
        )
    else:
        pasted = code(url, ticket, word)
        message = (
            f"THEaiBrain tränar väckningsordet i Google Colab, gratis på Googles grafikkort.\n\n"
            f"1. Öppna [anteckningsboken i Colab]({NOTEBOOK}) och logga in med ditt Google-konto.\n"
            f"2. Klistra in koden nedan i den första rutan.\n"
            f"3. Välj **Körning → Kör alla**. Det tar ungefär en timme; fliken måste vara öppen så länge.\n\n"
            f"```\n{pasted}\n```\n\n"
            f"Den nya versionen kommer tillbaka hit av sig själv och används bara om den är bättre. "
            f"Koden gäller i ett dygn. Inspelningarna av väckningsordet skickas till Google under träningen."
            if sv
            else f"THEaiBrain trains the wake word in Google Colab, for free on Google's graphics cards.\n\n"
            f"1. Open [the notebook in Colab]({NOTEBOOK}) and sign in with your Google account.\n"
            f"2. Paste the code below into the first cell.\n"
            f"3. Choose **Runtime → Run all**. It takes about an hour; keep the tab open.\n\n"
            f"```\n{pasted}\n```\n\n"
            f"The new version comes back here by itself and is only used if it is better. "
            f"The code is valid for a day. The recordings of the wake word are sent to Google for the training."
        )
    persistent_notification.async_create(
        hass, message, title="Hej huset · Google Colab", notification_id=NOTIFICATION
    )


@callback
def dismiss(hass: HomeAssistant) -> None:
    persistent_notification.async_dismiss(hass, NOTIFICATION)


class ColabView(HomeAssistantView):
    """The notebook's way back to THEaiBrain, with the ticket as the key."""

    url = VIEW_URL
    name = "api:thesmarthome:colab"
    requires_auth = False

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    def _ticket(self, request: web.Request, step: str, method: str) -> tuple[Any, str, str]:
        from .get_to_know import _brain, optimizer  # noqa: PLC0415 - avoids an import cycle

        if STEPS.get(step) != method:
            raise web.HTTPNotFound()
        status = optimizer(self.hass).status
        ticket = request.query.get("ticket", "")
        current = str(status.get("ticket") or "")
        if not current or not ticket or not hmac.compare_digest(current, ticket):
            raise web.HTTPForbidden(text="This code is no longer valid. Press Optimise the wake word again.")
        brain = _brain(self.hass)
        if brain is None:
            raise web.HTTPServiceUnavailable(text="THEaiBrain is not set up")
        word = str(status.get("word") or "hej_huset")
        return brain, f"word={word}&ticket={ticket}", word

    async def get(self, request: web.Request, step: str) -> web.Response:
        brain, query, word = self._ticket(request, step, "GET")
        try:
            body = await brain.request_file(f"/wakeword/colab/package?{query}")
        except HomeAssistantError as err:
            raise web.HTTPBadGateway(text=str(err)) from err
        return web.Response(
            body=body, content_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{word}.zip"'}
        )

    async def post(self, request: web.Request, step: str) -> web.Response:
        from .get_to_know import optimizer  # noqa: PLC0415

        brain, query, _word = self._ticket(request, step, "POST")
        tracker = optimizer(self.hass)
        try:
            if step == "result":
                body = await request.content.read(MAX_RESULT + 1)
                if len(body) > MAX_RESULT:
                    raise web.HTTPRequestEntityTooLarge(max_size=MAX_RESULT, actual_size=len(body))
                status = await brain.request_bytes("POST", f"/wakeword/colab/result?{query}", body)
                dismiss(self.hass)
                await tracker.colab_finished(status)
                return self.json({"ok": True, "improved": status.get("improved"), "version": status.get("version")})
            data = await request.json()
            await brain.request("POST", f"/wakeword/colab/{step}?{query}", data if isinstance(data, dict) else {})
        except HomeAssistantError as err:
            raise web.HTTPBadGateway(text=str(err)) from err
        except ValueError as err:
            raise web.HTTPBadRequest(text="not json") from err
        await tracker.refresh()
        return self.json({"ok": True})


@callback
def register(hass: HomeAssistant) -> None:
    data = hass.data.setdefault(DOMAIN, {})
    if not data.get("colab_view"):
        hass.http.register_view(ColabView(hass))
        data["colab_view"] = True
