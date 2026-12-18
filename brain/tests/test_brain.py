"""Tests for the brain: habits, deviations, the one suggestion and the web service."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from thesmarthome_brain.engine import Brain
from thesmarthome_brain.habits import WEEKDAY, find_habits
from thesmarthome_brain.server import make_app
from thesmarthome_brain.store import Entity, Store

TZ = ZoneInfo("Europe/Stockholm")
LIGHT = "light.kok_tak"
SENSOR = "binary_sensor.kok_narvaro"
SCENE = "scene.film"
LOCK = "lock.ytterdorr"

ENTITIES = [
    {"entity_id": LIGHT, "name": "Kök tak", "area": "Kök"},
    {"entity_id": SENSOR, "name": "Kök närvaro", "area": "Kök", "device_class": "occupancy"},
    {"entity_id": SCENE, "name": "Film", "area": "Vardagsrum"},
    {"entity_id": LOCK, "name": "Ytterdörr", "area": "Hall", "exposed": False},
    {"entity_id": "input_select.husläge", "name": "Husläge", "role": "house_mode"},
]


def ts(day: datetime, hour: int, minute: int = 0) -> float:
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0).timestamp()


def kitchen_weeks(start: datetime, days: int = 21) -> list[tuple[float, str, str]]:
    """The kitchen light: on about 06:30, off about 22:40 every weekday. The kitchen is used 06–08."""
    events = [(ts(start - timedelta(days=1), 12), LIGHT, "off"), (ts(start - timedelta(days=1), 12), SENSOR, "off")]
    for n in range(days):
        day = start + timedelta(days=n)
        if day.weekday() >= 5:
            continue
        wobble = (n % 3) * 5
        events += [
            (ts(day, 6, 30 + wobble), LIGHT, "on"),
            (ts(day, 6, 25), SENSOR, "on"),
            (ts(day, 8, 10), SENSOR, "off"),
            (ts(day, 22, 35 + wobble), LIGHT, "off"),
        ]
        if day.weekday() == 4:
            events.append((ts(day, 19, 5), SCENE, day.isoformat()))
    return sorted(events)


def entities() -> dict[str, Entity]:
    return {e["entity_id"]: Entity.from_dict(e) for e in ENTITIES}


def test_habits_from_history() -> None:
    start = datetime(2026, 11, 2, tzinfo=TZ)  # a Monday
    end = (start + timedelta(days=21)).timestamp()
    habits = find_habits(kitchen_weeks(start), entities(), start.timestamp(), end, "Europe/Stockholm")
    by_key = {h.key: h for h in habits}
    off = by_key[f"off:{LIGHT}:{WEEKDAY}"]
    assert off.describe(entities()) .startswith("Kök tak (Kök) stängs av vardagar runt 22:4")
    on = by_key[f"on:{LIGHT}:{WEEKDAY}"]
    assert "06:3" in on.describe(entities())
    used = by_key[f"used:{SENSOR}:{WEEKDAY}"]
    assert used.describe(entities()) == "Kök närvaro: används vardagar 06:00–09:00"
    assert f"on:{LIGHT}:weekend" not in by_key  # nothing happens at weekends
    # Friday's film is 3 of 15 weekdays: not a habit.
    assert not any(h.entity_id == SCENE for h in habits)


class FakeAI:
    def __init__(self, answer: dict) -> None:
        self.answer = answer
        self.calls: list[tuple[str, str]] = []

    async def __call__(self, system: str, user: str) -> dict:
        self.calls.append((system, user))
        return self.answer


def make_brain(tmp_path, answer: dict) -> tuple[Brain, FakeAI, datetime]:
    ai = FakeAI(answer)
    brain = Brain(Store(tmp_path / "brain.db"), ai)
    start = datetime(2026, 11, 2, tzinfo=TZ)
    brain.update_house({"entities": ENTITIES, "states": {LIGHT: "on", SENSOR: "off"}, "time_zone": "Europe/Stockholm"})
    brain.store.add_events(kitchen_weeks(start))
    brain.count_habits((start + timedelta(days=21)).timestamp())
    return brain, ai, start


AI_ANSWER = {
    "suggest": True,
    "key": f"[off:{LIGHT}]",
    "text": "Ingen är i köket och lampan är tänd. Släcka?",
    "why": "Den brukar släckas runt 22:40.",
    "button": "Släck",
    "service": "light.turn_off",
    "entity_id": [LIGHT],
}


async def test_one_suggestion_from_a_deviation(tmp_path) -> None:
    brain, ai, start = make_brain(tmp_path, AI_ANSWER)
    monday = start + timedelta(days=21)
    now = ts(monday, 23, 20)
    suggestion = await brain.think(now - 3600 * 2)  # 21:20: nothing unusual yet, but the AI is asked
    assert ai.calls and "off:" not in ai.calls[0][1].split("Avvikelser just nu:")[1].split("\n\n")[0]
    brain.current = None
    brain.last_ask = 0
    brain.house.quiet_start = brain.house.quiet_end = 0  # no quiet hours in this test
    suggestion = await brain.think(now)
    assert suggestion is not None
    assert suggestion.key == f"off:{LIGHT}"
    assert suggestion.action == {"service": "light.turn_off", "entity_id": [LIGHT]}
    assert suggestion.button == "Släck"
    assert f"[off:{LIGHT}]" in ai.calls[-1][1]
    # One at a time: the same suggestion until it is answered, without asking again.
    calls = len(ai.calls)
    assert (await brain.think(now + 60)).id == suggestion.id
    assert len(ai.calls) == calls
    # Turning the light off withdraws it.
    brain.add_events([[now + 120, LIGHT, "off"]])
    assert brain.current is None


async def test_quiet_hours_and_pause(tmp_path) -> None:
    brain, ai, start = make_brain(tmp_path, AI_ANSWER)
    assert await brain.think(ts(start + timedelta(days=21), 23, 20)) is None  # 23–06 is quiet
    brain.update_house({"paused": True, "quiet_start": 0, "quiet_end": 0})
    assert await brain.think(ts(start + timedelta(days=21), 12)) is None
    assert ai.calls == []


async def test_ai_cannot_use_hidden_entities(tmp_path) -> None:
    answer = dict(AI_ANSWER, key="dörr", service="lock.unlock", entity_id=[LOCK], text="Lås upp?")
    brain, _ai, start = make_brain(tmp_path, answer)
    brain.house.quiet_start = brain.house.quiet_end = 0
    suggestion = await brain.think(ts(start + timedelta(days=21), 12))
    assert suggestion is not None and suggestion.action is None and suggestion.button == "Okej"


async def test_not_now_and_automation(tmp_path) -> None:
    brain, _ai, start = make_brain(tmp_path, AI_ANSWER)
    brain.house.quiet_start = brain.house.quiet_end = 0
    day = start + timedelta(days=21)
    first = await brain.think(ts(day, 23, 20))
    assert brain.answer(first.id, "dismiss", ts(day, 23, 21))
    brain.house.states[LIGHT] = "on"
    second = await brain.think(ts(day, 23, 40))
    assert second is None or second.key != first.key  # snoozed for a day
    brain.current = None
    # Yes three weekdays in a row, at about 22:50 -> an automation is suggested.
    for n in range(1, 4):
        evening = day + timedelta(days=n)
        brain.store.add_feedback(f"off:{LIGHT}", "accept", "action", {"service": "light.turn_off", "entity_id": [LIGHT]}, ts(evening, 22, 50 + n))
    suggestion = await brain.think(ts(day + timedelta(days=4), 12))
    assert suggestion.automation is not None
    assert suggestion.automation["time"] == "22:50:00"
    assert suggestion.automation["weekdays"] == ["mon", "tue", "wed", "thu", "fri"]
    assert suggestion.text == "Ska jag stänga av Kök tak 22:50 varje vardag?"
    assert brain.answer(suggestion.id, "accept", ts(day + timedelta(days=4), 12, 1))
    brain.house.paused = False
    nxt = await brain.think(ts(day + timedelta(days=4), 13))
    assert nxt is None or nxt.automation is None  # not suggested twice


@pytest.fixture
async def client(aiohttp_client, tmp_path):
    brain = Brain(Store(tmp_path / "brain.db"), FakeAI({"suggest": False}))
    return await aiohttp_client(make_app(brain, "hemligt"))


async def test_service_needs_the_token(client) -> None:
    assert (await client.get("/health")).status == 401
    assert (await client.get("/health", headers={"Authorization": "Bearer fel"})).status == 401


async def test_service(client) -> None:
    auth = {"Authorization": "Bearer hemligt"}
    assert (await client.post("/house", json={"entities": ENTITIES, "states": {LIGHT: {"s": "on"}}}, headers=auth)).status == 200
    start = datetime(2026, 11, 2, tzinfo=TZ)
    events = [list(e) for e in kitchen_weeks(start)]
    response = await client.post("/history", json={"events": events, "last": True}, headers=auth)
    assert (await response.json())["days"] > 20
    assert (await client.post("/events", json={"events": [[start.timestamp() + 22 * 86400, LIGHT, "off"]]}, headers=auth)).status == 200
    health = await (await client.get("/health", headers=auth)).json()
    assert health["ok"] and health["days"] > 20
    assert (await (await client.get("/suggestion", headers=auth)).json()) == {"suggestion": None}
    assert (await (await client.post("/feedback", json={"id": "x", "answer": "accept"}, headers=auth)).json()) == {"ok": False}


async def test_new_owner_forgets_the_memory(client) -> None:
    auth = {"Authorization": "Bearer hemligt"}
    await client.post("/house", json={"entities": ENTITIES}, headers=auth)
    events = [list(e) for e in kitchen_weeks(datetime(2026, 11, 2, tzinfo=TZ))]
    await client.post("/history", json={"events": events, "last": True}, headers=auth)
    assert (await (await client.get("/health", headers=auth)).json())["days"] > 20
    assert (await client.delete("/memory", headers=auth)).status == 200
    health = await (await client.get("/health", headers=auth)).json()
    assert health["days"] == 0 and health["habits"] == 0
    assert (await (await client.get("/habits", headers=auth)).json())["habits"] == []


# ------------------------------------------------------------------ voices

from thesmarthome_brain.voice import Voices  # noqa: E402


def fake_embed(pcm: bytes) -> list[float]:
    """A 'voice print' that is the first byte: same speaker, same first byte."""
    first = pcm[0]
    return [1.0 if i == first % 8 else 0.05 for i in range(8)]


def speech(speaker: int, seconds: float = 2.0) -> bytes:
    return bytes([speaker]) * int(16000 * 2 * seconds)


def test_voices(tmp_path) -> None:
    voices = Voices(Store(tmp_path / "brain.db"), fake_embed)
    for _ in range(3):
        voices.enroll("person.lisa", speech(1))
        voices.enroll("person.erik", speech(2))
    with pytest.raises(ValueError):
        voices.enroll("person.lisa", speech(1, 0.5))
    match = voices.identify(speech(1), now=1000)
    assert match.person == "person.lisa" and match.score > 0.9
    assert voices.identify(speech(5), now=1001).person is None  # nobody we know
    assert voices.identify(speech(2, 0.4), now=1002).person is None  # too short
    # Lisa's print moves to Erik when corrected.
    before = voices.profiles()["person.erik"]["count"]
    assert voices.correct(match.utterance, "person.erik")
    assert voices.profiles()["person.erik"]["count"] == before + 1
    assert [p["person"] for p in voices.summary()] == ["person.erik", "person.lisa"]
    voices.forget("person.erik")
    assert [p["person"] for p in voices.summary()] == ["person.lisa"]
    voices.forget()
    assert voices.summary() == []


async def test_voice_service(aiohttp_client, tmp_path) -> None:
    store = Store(tmp_path / "brain.db")
    brain = Brain(store, FakeAI({"suggest": False}))
    client = await aiohttp_client(make_app(brain, "hemligt", Voices(store, fake_embed)))
    auth = {"Authorization": "Bearer hemligt"}
    for _ in range(2):
        response = await client.post("/voice/enroll?person=person.lisa", data=speech(1), headers=auth)
    assert (await response.json()) == {"ok": True, "samples": 2}
    await client.post("/voice/enroll?person=person.erik", data=speech(2), headers=auth)
    found = await (await client.post("/voice/identify", data=speech(1), headers=auth)).json()
    assert found["person"] == "person.lisa"
    fixed = await (await client.post("/voice/correct", json={"utterance": found["utterance"], "person": "person.erik"}, headers=auth)).json()
    assert fixed == {"ok": True}
    profiles = await (await client.get("/voice/profiles", headers=auth)).json()
    assert [p["person"] for p in profiles["profiles"]] == ["person.erik", "person.lisa"]
    await client.delete("/voice/profiles", headers=auth)
    assert (await (await client.get("/voice/profiles", headers=auth)).json()) == {"profiles": []}


# ------------------------------------------------------------------ the wake word's recordings


async def test_wake_word_recordings(aiohttp_client, tmp_path) -> None:
    import wave

    brain = Brain(Store(tmp_path / "brain.db"), FakeAI({"suggest": False}))
    client = await aiohttp_client(make_app(brain, "hemligt"))
    auth = {"Authorization": "Bearer hemligt"}
    for kind in ("positive", "positive", "negative"):
        response = await client.post(f"/wakeword/sample?kind={kind}&person=person.lisa", data=speech(1, 1.0), headers=auth)
        assert (await response.json())["ok"]
    too_short = await client.post("/wakeword/sample?person=person.lisa", data=speech(1, 0.1), headers=auth)
    assert (await too_short.json()) == {"ok": False, "error": "too_short"}
    wrong = await client.post("/wakeword/sample?kind=other&person=person.lisa", data=speech(1), headers=auth)
    assert (await wrong.json()) == {"ok": False, "error": "kind"}
    summary = await (await client.get("/wakeword/samples", headers=auth)).json()
    assert summary["positive"] == {"total": 2, "people": {"person_lisa": 2}}
    assert summary["negative"]["total"] == 1
    folder = tmp_path / "wakeword" / "hej_huset" / "personal_samples"
    assert summary["folder"] == str(folder.parent)
    with wave.open(str(next(folder.glob("*.wav")))) as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth(), wav.getnframes()) == (16000, 1, 2, 16000)
    # The word cannot leave its folder.
    await client.post("/wakeword/sample?word=../../x&person=../p", data=speech(1), headers=auth)
    assert not (tmp_path.parent / "x").exists() and (tmp_path / "wakeword" / "x").exists()
    assert (await client.delete("/wakeword/samples", headers=auth)).status == 200
    assert not (tmp_path / "wakeword" / "hej_huset").exists()


def test_wake_word_recordings_in_the_same_millisecond(tmp_path) -> None:
    from thesmarthome_brain.wakeword import WakeWordSamples

    samples = WakeWordSamples(tmp_path)
    first = samples.add("hej_huset", "positive", "person.lisa", speech(1, 1.0), now=1000.0)
    second = samples.add("hej_huset", "positive", "person.lisa", speech(1, 1.0), now=1000.0)
    assert first != second and first.exists() and second.exists()


# ------------------------------------------------------------------ getting to know a person (sessions)


async def test_a_session_is_kept_only_when_it_is_done(aiohttp_client, tmp_path) -> None:
    store = Store(tmp_path / "brain.db")
    brain = Brain(store, FakeAI({"suggest": False}))
    client = await aiohttp_client(make_app(brain, "hemligt", Voices(store, fake_embed)))
    auth = {"Authorization": "Bearer hemligt"}
    base = tmp_path / "wakeword" / "hej_huset"

    async def record(session: str) -> None:
        for _ in range(2):
            await client.post(f"/voice/enroll?person=person.lisa&session={session}", data=speech(1), headers=auth)
        await client.post(f"/wakeword/sample?kind=positive&person=person.lisa&session={session}", data=speech(1, 1.0), headers=auth)
        await client.post(f"/wakeword/sample?kind=negative&person=person.lisa&session={session}", data=speech(1, 1.0), headers=auth)

    # Stopped halfway: nothing is learned and nothing is kept.
    await record("s1")
    assert (await (await client.get("/voice/profiles", headers=auth)).json()) == {"profiles": []}
    assert (await client.delete("/session/s1", headers=auth)).status == 200
    assert not (base / "pending" / "s1").exists()
    summary = await (await client.get("/wakeword/samples", headers=auth)).json()
    assert summary["positive"]["total"] == 0

    # Done: the voice is learned and the recordings join the others.
    await record("s2")
    done = await (await client.post("/session/s2/commit", headers=auth)).json()
    assert done == {"ok": True, "phrases": 2, "recordings": 2}
    profiles = await (await client.get("/voice/profiles", headers=auth)).json()
    assert [p["person"] for p in profiles["profiles"]] == ["person.lisa"]
    summary = await (await client.get("/wakeword/samples", headers=auth)).json()
    assert summary["positive"]["total"] == 1 and summary["negative"]["total"] == 1
    assert not (base / "pending" / "s2").exists()


# ------------------------------------------------------------------ optimising the wake word


TRAINER = """
import json, os, pathlib, sys, time
out = pathlib.Path(os.environ["WAKEWORD_OUTPUT"])
print("progress 0.5 60", flush=True)
time.sleep(0.2)
word = os.environ["WAKEWORD"]
(out / f"{word}.json").write_text("{}")
(out / f"{word}.tflite").write_bytes(b"model")
print("result " + json.dumps({"recall": float(sys.argv[1]), "false_accepts_per_hour": float(sys.argv[2])}), flush=True)
"""


async def _optimise(client, auth, when="night"):
    import asyncio

    started = await (await client.post("/wakeword/optimize", json={"when": when}, headers=auth)).json()
    assert started["state"] == "running" and started["when"] == when
    for _ in range(100):
        status = await (await client.get("/wakeword/optimize", headers=auth)).json()
        if status["state"] != "running":
            return status
        await asyncio.sleep(0.05)
    raise AssertionError("the training did not finish")


async def test_optimising_the_wake_word(aiohttp_client, tmp_path) -> None:
    import sys

    from thesmarthome_brain.optimize import Optimizer

    script = tmp_path / "trainer.py"
    script.write_text(TRAINER)
    brain = Brain(Store(tmp_path / "brain.db"), FakeAI({"suggest": False}))
    optimizer = Optimizer(tmp_path / "wakeword", f"{sys.executable} {script} 0.95 0.5")
    client = await aiohttp_client(make_app(brain, "hemligt", optimizer=optimizer))
    auth = {"Authorization": "Bearer hemligt"}
    assert (await client.get("/wakeword/model?file=json", headers=auth)).status == 404

    status = await _optimise(client, auth)
    assert status["state"] == "done" and status["improved"] and status["version"] == 1
    model = await client.get("/wakeword/model?file=tflite", headers=auth)
    assert await model.read() == b"model"

    # A worse version is not taken into use; the old one stays.
    optimizer.command = f"{sys.executable} {script} 0.90 0.5"
    status = await _optimise(client, auth, "now")
    assert status["state"] == "done" and not status["improved"] and status["version"] == 1

    # A better one is, and the old one is kept for going back.
    optimizer.command = f"{sys.executable} {script} 0.97 0.2"
    status = await _optimise(client, auth)
    assert status["version"] == 2
    assert (tmp_path / "wakeword" / "hej_huset" / "models" / "v1" / "hej_huset.tflite").exists()


async def test_optimising_needs_a_trainer(aiohttp_client, tmp_path) -> None:
    from thesmarthome_brain.optimize import Optimizer

    brain = Brain(Store(tmp_path / "brain.db"), FakeAI({"suggest": False}))
    client = await aiohttp_client(make_app(brain, "hemligt", optimizer=Optimizer(tmp_path, "")))
    auth = {"Authorization": "Bearer hemligt"}
    assert (await client.post("/wakeword/optimize", json={}, headers=auth)).status == 503
    assert (await client.post("/wakeword/optimize", json={"when": "later"}, headers=auth)).status == 400


def test_remaining_time_from_progress(tmp_path) -> None:
    import time

    from thesmarthome_brain.optimize import Optimizer, better

    optimizer = Optimizer(tmp_path, "x")
    optimizer.state = {"state": "running", "started": time.time() - 100, "progress": 0.25, "eta": None}
    assert 290 <= optimizer._remaining() <= 300
    optimizer.state.update(eta=693, eta_at=time.time())
    assert 692 <= optimizer._remaining() <= 693
    assert better({"recall": 0.9, "false_accepts_per_hour": 1}, None)
    assert not better({"recall": 0.9}, {"recall": 0.8, "false_accepts_per_hour": 1})
    assert better({}, {"version": 1})


def test_the_training_script_reads_the_trainer(tmp_path) -> None:
    import importlib.util
    import json
    import time
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("train", Path(__file__).parents[1] / "scripts" / "train_wake_word.py")
    train = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(train)
    status = {"training": {"summary": {"micro": "Recall 96.5% false accepts per hour 0.42"}, "log_lines": []}}
    assert train.metrics(status) == {"recall": 0.965, "false_accepts_per_hour": 0.42}
    assert train.metrics({"training": {}}) == {}
    # The time left comes from how long it took last time.
    (tmp_path / "durations.json").write_text(json.dumps({"convert": 600, "train": 1200}))
    clock = train.Clock(tmp_path / "durations.json", ["convert", "train"])
    clock.started = {"convert": time.time() - 300}
    lines = []
    train.say = lines.append
    clock.report("convert")
    fraction, left = lines[-1].split()[1:]
    assert abs(float(fraction) - 300 / 1800) < 0.01 and 1495 <= int(left) <= 1500
