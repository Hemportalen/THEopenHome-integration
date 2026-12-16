"""The brain's web service. Home Assistant talks to it on the local network.

    GET  /health       version, days of history, number of habits
    POST /house        entities, states and settings
    POST /events       state changes: {"events": [[ts, entity_id, state], ...]}
    POST /history      the same, for the history Home Assistant sends once
    GET  /suggestion   the one suggestion, or null
    POST /feedback     {"id": ..., "answer": "accept" | "dismiss"}
    GET  /habits       the habits in words

Every request carries "Authorization: Bearer <token>".
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from aiohttp import ClientSession, ClientTimeout, web

from . import __version__
from .engine import Brain
from .store import Store
from .suggest import ollama_request, parse_ollama

_LOGGER = logging.getLogger(__name__)
BRAIN = web.AppKey("brain", Brain)
HABITS_AT = (3, 30)  # count the habits every night at 03:30


@web.middleware
async def _auth(request: web.Request, handler):
    token = request.app["token"]
    given = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    if not token or not hmac.compare_digest(given, token):
        raise web.HTTPUnauthorized()
    return await handler(request)


async def _health(request: web.Request) -> web.Response:
    brain = request.app[BRAIN]
    return web.json_response(
        {"ok": True, "version": __version__, "days": round(brain.history_days(), 1), "habits": len(brain.habits)}
    )


async def _house(request: web.Request) -> web.Response:
    request.app[BRAIN].update_house(await request.json())
    return web.json_response({"ok": True})


async def _events(request: web.Request) -> web.Response:
    data = await request.json()
    request.app[BRAIN].add_events(data.get("events") or [])
    return web.json_response({"ok": True})


async def _history(request: web.Request) -> web.Response:
    brain = request.app[BRAIN]
    data = await request.json()
    brain.store.add_events([(float(t), str(e), str(s)) for t, e, s in data.get("events") or []])
    if data.get("last"):
        brain.count_habits()
    return web.json_response({"ok": True, "days": round(brain.history_days(), 1)})


async def _suggestion(request: web.Request) -> web.Response:
    brain = request.app[BRAIN]
    current = await brain.think()
    return web.json_response({"suggestion": current.as_dict() if current else None})


async def _feedback(request: web.Request) -> web.Response:
    data = await request.json()
    ok = request.app[BRAIN].answer(str(data.get("id")), str(data.get("answer")))
    return web.json_response({"ok": ok})


async def _habits(request: web.Request) -> web.Response:
    return web.json_response({"habits": request.app[BRAIN].describe_habits()})


async def _nightly(app: web.Application) -> None:
    """Count the habits once a night."""
    brain = app[BRAIN]
    last_day = None
    while True:
        await asyncio.sleep(60)
        moment = datetime.now(ZoneInfo(brain.house.time_zone))
        if (moment.hour, moment.minute) >= HABITS_AT and last_day != moment.date():
            last_day = moment.date()
            try:
                brain.count_habits(time.time())
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Could not count the habits")


def make_app(brain: Brain, token: str) -> web.Application:
    app = web.Application(middlewares=[_auth])
    app["token"] = token
    app[BRAIN] = brain
    app.add_routes(
        [
            web.get("/health", _health),
            web.post("/house", _house),
            web.post("/events", _events),
            web.post("/history", _history),
            web.get("/suggestion", _suggestion),
            web.post("/feedback", _feedback),
            web.get("/habits", _habits),
        ]
    )

    async def background(app: web.Application):
        task = asyncio.create_task(_nightly(app))
        yield
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    app.cleanup_ctx.append(background)
    return app


def ollama(url: str, model: str):
    """Ask Ollama on this Mac for a suggestion as JSON."""

    async def ask(system: str, user: str) -> dict:
        async with ClientSession(timeout=ClientTimeout(total=120)) as session:
            async with session.post(f"{url.rstrip('/')}/api/chat", json=ollama_request(model, system, user)) as response:
                response.raise_for_status()
                return parse_ollama(await response.json())

    return ask


def run(db: str, token: str, ollama_url: str, model: str, host: str, port: int) -> None:
    brain = Brain(Store(db), ollama(ollama_url, model))
    web.run_app(make_app(brain, token), host=host, port=port)
