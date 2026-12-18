"""Who is speaking: one voice profile per person, made from what they say.

The audio comes from Home Assistant (16 kHz, 16-bit mono PCM, what the
Satellite1 heard). An ECAPA-TDNN model (SpeechBrain, on the Mac's GPU when
there is one) turns it into a voice print: 192 numbers. A person's profile is
the average of their prints. Nothing else is kept: no recordings.

- Learning a voice: the phrases read aloud are added to the person's profile.
- Recognising: the print of a question is compared with every profile. The
  best match counts only if it is close enough and clearly closer than the
  next best; otherwise the voice is unknown.
- Better with time: a question that was recognised with confidence is added
  to the profile, the newest weighing most, so the profile follows a voice
  that changes (children grow up). A correction ("it was Erik, not Lisa")
  moves the last question to the right person.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .store import Store

SAMPLE_RATE = 16000
MIN_SECONDS = 1.0  # shorter than this says too little about the voice
MAX_SECONDS = 12.0
MATCH = 0.45  # cosine similarity needed to say who it is
MARGIN = 0.08  # ... and this much closer than the next person
LEARN = 0.6  # this sure, and the question is added to the profile
LEARN_WEIGHT = 0.05  # how much one question moves the profile
ENROLL_WEIGHT_CAP = 50  # after this many prints, new ones count like LEARN_WEIGHT
REMEMBER = 600  # seconds a question's print is kept for a correction

Embedder = Callable[[bytes], list[float]]


def _normalise(vector: list[float]) -> list[float]:
    length = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / length for v in vector]


def similarity(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(_normalise(a), _normalise(b)))


def seconds(pcm: bytes) -> float:
    return len(pcm) / 2 / SAMPLE_RATE


@dataclass
class Match:
    person: str | None
    score: float
    utterance: str  # id of this question, for a correction


class Voices:
    """The voice profiles, kept in the brain's store."""

    def __init__(self, store: Store, embed: Embedder) -> None:
        self.store = store
        self.embed = embed
        self.recent: dict[str, tuple[float, list[float], str | None]] = {}
        self.pending: dict[str, list[tuple[str, bytes]]] = {}  # phrases of sessions that are not done

    # -------------------------------------------------------------- profiles

    def profiles(self) -> dict[str, dict[str, Any]]:
        return self.store.get("voices") or {}

    def _save(self, profiles: dict[str, dict[str, Any]]) -> None:
        self.store.set("voices", profiles)

    def _add(self, profiles: dict[str, dict[str, Any]], person: str, vector: list[float], weight: float | None = None) -> None:
        profile = profiles.setdefault(person, {"vector": None, "count": 0, "updated": 0})
        vector = _normalise(vector)
        if profile["vector"] is None:
            profile["vector"] = vector
        else:
            w = weight if weight is not None else max(1 / (profile["count"] + 1), 1 / ENROLL_WEIGHT_CAP)
            profile["vector"] = _normalise([(1 - w) * old + w * new for old, new in zip(profile["vector"], vector)])
        profile["count"] += 1
        profile["updated"] = time.time()

    def summary(self) -> list[dict[str, Any]]:
        return [{"person": p, "samples": v["count"], "updated": v["updated"]} for p, v in sorted(self.profiles().items())]

    def forget(self, person: str | None = None) -> None:
        """One person's profile, or everyone's (a new owner)."""
        profiles = self.profiles()
        if person is None:
            profiles = {}
        else:
            profiles.pop(person, None)
        self._save(profiles)
        self.recent.clear()

    # -------------------------------------------------------------- learning and recognising

    def stage(self, session: str, person: str, pcm: bytes) -> int:
        """Keep a phrase for a session that is not done yet. Nothing is learned until commit."""
        if seconds(pcm) < MIN_SECONDS:
            raise ValueError("too_short")
        phrases = self.pending.setdefault(session, [])
        phrases.append((person, pcm[: int(MAX_SECONDS * SAMPLE_RATE * 2)]))
        return sum(1 for who, _ in phrases if who == person)

    def commit(self, session: str) -> int:
        """The session is done: learn every phrase it kept. Returns how many."""
        phrases = self.pending.pop(session, [])
        for person, pcm in phrases:
            self.enroll(person, pcm)
        return len(phrases)

    def discard(self, session: str) -> None:
        self.pending.pop(session, None)

    def enroll(self, person: str, pcm: bytes) -> int:
        """Add a phrase read aloud to the person's profile. Returns the number of phrases so far."""
        if seconds(pcm) < MIN_SECONDS:
            raise ValueError("too_short")
        profiles = self.profiles()
        self._add(profiles, person, self.embed(pcm[: int(MAX_SECONDS * SAMPLE_RATE * 2)]))
        self._save(profiles)
        return profiles[person]["count"]

    def identify(self, pcm: bytes, now: float | None = None) -> Match:
        now = now or time.time()
        self.recent = {k: v for k, v in self.recent.items() if now - v[0] < REMEMBER}
        utterance = f"{now:.3f}"
        if seconds(pcm) < MIN_SECONDS or not self.profiles():
            return Match(None, 0.0, utterance)
        vector = self.embed(pcm[: int(MAX_SECONDS * SAMPLE_RATE * 2)])
        scores = sorted(
            ((similarity(vector, p["vector"]), person) for person, p in self.profiles().items() if p["vector"]),
            reverse=True,
        )
        best, person = scores[0]
        second = scores[1][0] if len(scores) > 1 else -1.0
        found = person if best >= MATCH and best - second >= MARGIN else None
        self.recent[utterance] = (now, vector, found)
        if found is not None and best >= LEARN:
            profiles = self.profiles()
            self._add(profiles, found, vector, LEARN_WEIGHT)
            self._save(profiles)
        return Match(found, round(best, 3), utterance)

    def correct(self, utterance: str | None, person: str) -> bool:
        """The question was someone else's: add it to the right person."""
        if utterance is None:
            if not self.recent:
                return False
            utterance = max(self.recent)
        item = self.recent.get(utterance)
        if item is None or person not in self.profiles():
            return False
        profiles = self.profiles()
        self._add(profiles, person, item[1], LEARN_WEIGHT * 4)
        self._save(profiles)
        self.recent[utterance] = (item[0], item[1], person)
        return True


def speechbrain_embedder() -> Embedder:
    """ECAPA-TDNN from SpeechBrain (pip install 'thesmarthome-brain[voice]'). Loaded once, on first use."""
    import torch  # noqa: PLC0415 - optional and heavy
    from speechbrain.inference.speaker import EncoderClassifier  # noqa: PLC0415

    device = "mps" if torch.backends.mps.is_available() else "cpu"
    model = EncoderClassifier.from_hparams(
        source="speechbrain/spkrec-ecapa-voxceleb", run_opts={"device": device}
    )

    def embed(pcm: bytes) -> list[float]:
        samples = torch.frombuffer(bytearray(pcm), dtype=torch.int16).float() / 32768.0
        with torch.no_grad():
            vector = model.encode_batch(samples.unsqueeze(0).to(device))
        return vector.squeeze().cpu().tolist()

    return embed
