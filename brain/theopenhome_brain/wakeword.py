"""Recordings of the wake word ("Hej huset"), for training it on this Mac.

Home Assistant asks each person, on a Satellite1, to say the wake word a
number of times, and a few words that sound alike but are not it. The audio
(16 kHz, 16-bit mono PCM, what the Satellite1's microphones heard) is saved
here as WAV files, in the folders the wake word trainer reads:

    <folder>/<word>/personal_samples/<person>-<time>.wav   the wake word
    <folder>/<word>/negative_samples/<person>-<time>.wav   words that are not it

These are the only recordings THEopenHome keeps. They stay on this Mac, and
they can be deleted when the training is done (DELETE /wakeword/samples).
"""

from __future__ import annotations

import re
import shutil
import time
import wave
from pathlib import Path

SAMPLE_RATE = 16000
MIN_SECONDS = 0.4
MAX_SECONDS = 4.0  # the trainer trims to the spoken part; more is only silence
KINDS = {"positive": "personal_samples", "negative": "negative_samples"}
_SAFE = re.compile(r"[^a-z0-9_]+")


def safe(name: str) -> str:
    """A name that is safe as a file or folder name: hej_huset, person_lisa."""
    return _SAFE.sub("_", name.lower()).strip("_") or "unknown"


class WakeWordSamples:
    """The recordings, per wake word."""

    def __init__(self, folder: str | Path) -> None:
        self.folder = Path(folder)

    def add(self, word: str, kind: str, person: str, pcm: bytes, now: float | None = None) -> Path:
        if kind not in KINDS:
            raise ValueError("kind")
        seconds = len(pcm) / 2 / SAMPLE_RATE
        if seconds < MIN_SECONDS:
            raise ValueError("too_short")
        pcm = pcm[: int(MAX_SECONDS * SAMPLE_RATE) * 2]
        target = self.folder / safe(word) / KINDS[kind]
        target.mkdir(parents=True, exist_ok=True)
        stamp = int((now or time.time()) * 1000)
        path = target / f"{safe(person)}-{stamp}.wav"
        while path.exists():  # two recordings in the same millisecond: never overwrite one
            stamp += 1
            path = target / f"{safe(person)}-{stamp}.wav"
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(SAMPLE_RATE)
            wav.writeframes(pcm[: len(pcm) - len(pcm) % 2])
        return path

    def summary(self, word: str) -> dict[str, object]:
        """How many recordings there are, per kind and person."""
        base = self.folder / safe(word)
        result: dict[str, object] = {"folder": str(base)}
        for kind, sub in KINDS.items():
            people: dict[str, int] = {}
            for path in sorted((base / sub).glob("*.wav")):
                person = path.stem.rsplit("-", 1)[0]
                people[person] = people.get(person, 0) + 1
            result[kind] = {"total": sum(people.values()), "people": people}
        return result

    def delete(self, word: str) -> None:
        shutil.rmtree(self.folder / safe(word), ignore_errors=True)
