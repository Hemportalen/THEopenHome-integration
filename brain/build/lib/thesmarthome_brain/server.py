"""The brain's web service. Home Assistant talks to it on the local network.

    GET  /health       version, days of history, number of habits
    POST /house        entities, states and settings
    POST /events       state changes: {"events": [[ts, entity_id, state], ...]}
    POST /history      the same, for the history Home Assistant sends once
    GET  /suggestion   the one suggestion, or null
    POST /feedback     {"id": ..., "answer": "accept" | "dismiss"}
    GET  /habits       the habits in words

    POST /voice/enroll?person=<id>[&session=<id>]   a phrase read aloud (16 kHz 16-bit mono PCM as the body)
    POST /voice/identify             who said this (same audio) -> {"person", "score", "utterance"}
    POST /voice/correct              {"utterance": ..., "person": ...}: it was someone else
    GET  /voice/profiles             the people with a voice profile
    DELETE /voice/profiles[/<id>]    forget one person, or everyone (a new owner)

    POST /wakeword/sample?word=hej_huset&kind=positive|negative&person=<id>[&session=<id>]
                                     a recording of the wake word, or of a word that is not it
    GET  /wakeword/samples?word=hej_huset     how many recordings, per person, and where they are
    DELETE /wakeword/samples?word=hej_huset   delete the recordings (when the training is done)

    POST   /session/<id>/commit      a person got to know the house: keep what the session recorded
    DELETE /session/<id>             it was stopped halfway: forget all of it

    POST /wakeword/optimize          {"word": "hej_huset", "when": "night" | "now"}: build a new version
    GET  /wakeword/optimize?word=    how far it has come: state, progress, seconds left, version
    GET  /wakeword/model?word=&file=json|tflite    the version in use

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
from .voice import Voices, speechbrain_embedder
from .optimize import Optimizer
from .wakeword import WakeWordSamples

_LOGGER = logging.getLogger(__name__)
BRAIN = web.AppKey("brain", Brain)
VOICES = web.AppKey("voices", Voices)
WAKEWORD = web.AppKey("wakeword", WakeWordSamples)
OPTIMIZER = web.AppKey("optimizer", Optimizer)
DEFAULT_WORD = "hej_huset"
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


async def _enroll(request: web.Request) -> web.Response:
    person = request.query.get("person", "").strip()
    if not person:
        raise web.HTTPBadRequest(text="person is missing")
    session = request.query.get("session", "").strip()
    voices = request.app[VOICES]
    try:
        if session:
            count = voices.stage(session, person, await request.read())
        else:
            count = await asyncio.to_thread(voices.enroll, person, await request.read())
    except ValueError as err:
        return web.json_response({"ok": False, "error": str(err)})
    except ImportError as err:
        raise web.HTTPServiceUnavailable(text=f"voice_unavailable: {err}") from err
    return web.json_response({"ok": True, "samples": count})


async def _identify(request: web.Request) -> web.Response:
    try:
        match = await asyncio.to_thread(request.app[VOICES].identify, await request.read())
    except ImportError as err:
        raise web.HTTPServiceUnavailable(text=f"voice_unavailable: {err}") from err
    return web.json_response({"person": match.person, "score": match.score, "utterance": match.utterance})


async def _correct(request: web.Request) -> web.Response:
    data = await request.json()
    ok = request.app[VOICES].correct(data.get("utterance"), str(data.get("person", "")))
    return web.json_response({"ok": ok})


async def _profiles(request: web.Request) -> web.Response:
    return web.json_response({"profiles": request.app[VOICES].summary()})


async def _forget_memory(request: web.Request) -> web.Response:
    """A new owner: forget the history, habits and suggestions (voices: DELETE /voice/profiles)."""
    request.app[BRAIN].forget_all()
    return web.json_response({"ok": True})


async def _forget(request: web.Request) -> web.Response:
    request.app[VOICES].forget(request.match_info.get("person"))
    return web.json_response({"ok": True})


async def _wakeword_sample(request: web.Request) -> web.Response:
    query = request.query
    person = query.get("person", "").strip()
    if not person:
        raise web.HTTPBadRequest(text="person is missing")
    try:
        path = await asyncio.to_thread(
            request.app[WAKEWORD].add,
            query.get("word", DEFAULT_WORD),
            query.get("kind", "positive"),
            person,
            await request.read(),
            None,
            query.get("session") or None,
        )
    except ValueError as err:
        return web.json_response({"ok": False, "error": str(err)})
    return web.json_response({"ok": True, "file": path.name})


async def _wakeword_samples(request: web.Request) -> web.Response:
    word = request.query.get("word", DEFAULT_WORD)
    if request.method == "DELETE":
        await asyncio.to_thread(request.app[WAKEWORD].delete, word)
        return web.json_response({"ok": True})
    return web.json_response(await asyncio.to_thread(request.app[WAKEWORD].summary, word))


async def _session(request: web.Request) -> web.Response:
    session = request.match_info["session"]
    word = request.query.get("word", DEFAULT_WORD)
    if request.method == "DELETE":
        request.app[VOICES].discard(session)
        await asyncio.to_thread(request.app[WAKEWORD].discard, word, session)
        return web.json_response({"ok": True})
    try:
        phrases = await asyncio.to_thread(request.app[VOICES].commit, session)
    except ImportError as err:
        raise web.HTTPServiceUnavailable(text=f"voice_unavailable: {err}") from err
    recordings = await asyncio.to_thread(request.app[WAKEWORD].commit, word, session)
    return web.json_response({"ok": True, "phrases": phrases, "recordings": recordings})


async def _optimize(request: web.Request) -> web.Response:
    optimizer = request.app[OPTIMIZER]
    if request.method == "GET":
        return web.json_response(optimizer.status(request.query.get("word", DEFAULT_WORD)))
    data = await request.json() if request.can_read_body else {}
    when = data.get("when", "night")
    if when not in ("night", "now"):
        raise web.HTTPBadRequest(text="when is night or now")
    try:
        return web.json_response(optimizer.start(data.get("word", DEFAULT_WORD), when))
    except RuntimeError as err:
        raise web.HTTPServiceUnavailable(text=str(err)) from err


async def _model(request: web.Request) -> web.Response:
    path = request.app[OPTIMIZER].model_file(request.query.get("word", DEFAULT_WORD), request.query.get("file", "json"))
    if path is None:
        raise web.HTTPNotFound()
    return web.FileResponse(path)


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


def make_app(
    brain: Brain,
    token: str,
    voices: Voices | None = None,
    wakeword: WakeWordSamples | None = None,
    optimizer: Optimizer | None = None,
) -> web.Application:
    app = web.Application(middlewares=[_auth], client_max_size=4 * 1024 * 1024)
    app["token"] = token
    app[BRAIN] = brain
    app[VOICES] = voices or Voices(brain.store, _lazy(speechbrain_embedder))
    app[WAKEWORD] = wakeword or WakeWordSamples(brain.store.folder / "wakeword")
    app[OPTIMIZER] = optimizer or Optimizer(app[WAKEWORD].folder)
    app.add_routes(
        [
            web.get("/health", _health),
            web.post("/house", _house),
            web.post("/events", _events),
            web.post("/history", _history),
            web.get("/suggestion", _suggestion),
            web.post("/feedback", _feedback),
            web.get("/habits", _habits),
            web.delete("/memory", _forget_memory),
            web.post("/voice/enroll", _enroll),
            web.post("/voice/identify", _identify),
            web.post("/voice/correct", _correct),
            web.get("/voice/profiles", _profiles),
            web.delete("/voice/profiles", _forget),
            web.delete("/voice/profiles/{person}", _forget),
            web.post("/wakeword/sample", _wakeword_sample),
            web.get("/wakeword/samples", _wakeword_samples),
            web.delete("/wakeword/samples", _wakeword_samples),
            web.post("/session/{session}/commit", _session),
            web.delete("/session/{session}", _session),
            web.post("/wakeword/optimize", _optimize),
            web.get("/wakeword/optimize", _optimize),
            web.get("/wakeword/model", _model),
        ]
    )

    async def background(app: web.Application):
        task = asyncio.create_task(_nightly(app))
        yield
        await app[OPTIMIZER].stop()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    app.cleanup_ctx.append(background)
    return app


def _lazy(make):
    """The voice model is loaded the first time it is needed, so the brain starts quickly without it."""
    loaded: list = []

    def embed(pcm: bytes) -> list[float]:
        if not loaded:
            loaded.append(make())
        return loaded[0](pcm)

    return embed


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
