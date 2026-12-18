"""Write with the phone: the panel shows a QR code, the phone opens a small page and sends text.

The panels have no keyboard, so a name or an instruction can be typed on a phone instead:

  thesmarthome_panels/phone/start {title, fields}  a one-time link, valid ten minutes
  thesmarthome_panels/phone/get {token}            what the phone sent (null until then)

The link is the key: there is no login on the phone, and the page takes one answer only.
The address is Home Assistant's address on the home network, so the phone has to be on the
home Wi-Fi, as anyone who stands at the panel is.
"""

from __future__ import annotations

import html
import secrets
import time
from typing import Any

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import DOMAIN, URL_BASE

DATA_PHONE = "phone_input"
VALID_SECONDS = 600
MAX_OPEN = 20
MAX_FIELDS = 4
MAX_TEXT = 2000
PATH = URL_BASE + "/skriv/"


def _tokens(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    tokens: dict[str, dict[str, Any]] = hass.data.setdefault(DOMAIN, {}).setdefault(DATA_PHONE, {})
    now = time.monotonic()
    for token in [t for t, v in tokens.items() if v["expires"] < now]:
        del tokens[token]
    return tokens


def start(hass: HomeAssistant, title: str, fields: list[dict[str, Any]], origin: str | None = None) -> dict[str, Any]:
    """A new one-time link for these fields. Returns {token, url, seconds}."""
    tokens = _tokens(hass)
    if len(tokens) >= MAX_OPEN:  # the oldest goes
        del tokens[min(tokens, key=lambda t: tokens[t]["expires"])]
    token = secrets.token_urlsafe(16)
    tokens[token] = {
        "title": str(title)[:80],
        "fields": [
            {
                "key": str(f.get("key") or f"f{i}")[:40],
                "label": str(f.get("label") or "")[:80],
                "value": str(f.get("value") or "")[:MAX_TEXT],
                "multiline": bool(f.get("multiline")),
                "secret": bool(f.get("secret")),
            }
            for i, f in enumerate(fields[:MAX_FIELDS])
        ],
        "values": None,
        "expires": time.monotonic() + VALID_SECONDS,
    }
    try:
        base = get_url(hass, allow_external=False, allow_cloud=False, prefer_external=False)
    except NoURLAvailableError:
        base = (origin or "").rstrip("/")
    return {"token": token, "url": base + PATH + token, "seconds": VALID_SECONDS}


def result(hass: HomeAssistant, token: str) -> dict[str, Any]:
    """{values, expired}: values is null until the phone has sent them."""
    info = _tokens(hass).get(token)
    if info is None:
        return {"values": None, "expired": True}
    return {"values": info["values"], "expired": False}


def forget(hass: HomeAssistant, token: str) -> None:
    _tokens(hass).pop(token, None)


PAGE = """<!doctype html>
<html lang="sv"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<title>{title}</title>
<style>
body{{font:17px/1.4 system-ui,-apple-system,sans-serif;margin:0;padding:24px;background:#f4f2ee;color:#1d1c1a}}
h1{{font-size:22px;margin:0 0 18px}}
label{{display:block;font-weight:600;margin:16px 0 6px}}
input,textarea{{box-sizing:border-box;width:100%;font:inherit;padding:12px;border:1px solid #c9c4bb;border-radius:12px;background:#fff}}
textarea{{min-height:160px}}
button{{margin-top:22px;width:100%;font:inherit;font-weight:600;padding:14px;border:0;border-radius:14px;background:#1d1c1a;color:#fff}}
p{{color:#5d5a55}}
</style></head><body>
<h1>{title}</h1>
{body}
</body></html>"""


class PhoneInputView(HomeAssistantView):
    """The page the phone opens from the QR code. The token in the address is the key."""

    url = PATH + "{token}"
    name = "thesmarthome_panels:phone_input"
    requires_auth = False

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    def _page(self, title: str, body: str, status: int = 200) -> web.Response:
        return web.Response(
            text=PAGE.format(title=html.escape(title), body=body), status=status, content_type="text/html",
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )

    def _gone(self) -> web.Response:
        return self._page("Länken gäller inte längre", "<p>Tryck på Skriv med mobilen på panelen igen för en ny QR-kod.</p>", 404)

    async def get(self, request: web.Request, token: str) -> web.Response:
        info = _tokens(self.hass).get(token)
        if info is None:
            return self._gone()
        if info["values"] is not None:
            return self._page("Redan skickat", "<p>Texten finns på panelen.</p>")
        rows = []
        for f in info["fields"]:
            key, label, value = (html.escape(f[k], quote=True) for k in ("key", "label", "value"))
            kind = "password" if f["secret"] else "text"
            box = (
                f'<textarea id="{key}" name="{key}" maxlength="{MAX_TEXT}">{value}</textarea>' if f["multiline"]
                else f'<input id="{key}" name="{key}" type="{kind}" value="{value}" maxlength="200" autocomplete="off" autocapitalize="none">'
            )
            rows.append(f'<label for="{key}">{label}</label>{box}')
        body = '<form method="post">' + "".join(rows) + '<button type="submit">Skicka till panelen</button></form>'
        return self._page(info["title"], body)

    async def post(self, request: web.Request, token: str) -> web.Response:
        info = _tokens(self.hass).get(token)
        if info is None:
            return self._gone()
        if info["values"] is not None:
            return self._page("Redan skickat", "<p>Texten finns på panelen.</p>")
        form = await request.post()
        info["values"] = {
            f["key"]: str(form.get(f["key"]) or "").replace("\r\n", "\n").strip()[:MAX_TEXT] for f in info["fields"]
        }
        return self._page("Skickat", "<p>Klart. Texten visas nu på panelen.</p>")


def async_register(hass: HomeAssistant) -> None:
    hass.http.register_view(PhoneInputView(hass))
