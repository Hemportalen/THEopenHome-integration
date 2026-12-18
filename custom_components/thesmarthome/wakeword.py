"""Recording the wake word "Hej huset" for training it on the Mac Studio.

A person stands at a Satellite1 and it asks them to say "Hej huset" a number
of times (normally, quietly, quickly, a few steps away), and then a few words
that sound alike but are not it ("hej", "huset", "hela huset" ...). The audio
comes through THEsmartHome's speech-to-text (stt.py), which sends it to the
brain on the Mac Studio. The brain saves it where the wake word trainer reads
it. Home Assistant keeps none of it.

Recording through the Satellite1 means the model learns the voices through the
same microphones that will listen for it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from homeassistant.core import HomeAssistant

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
WORD = "hej_huset"
ACTIVE = "wakeword"  # hass.data[DOMAIN][ACTIVE] while a person is being recorded
ENOUGH = 10  # recordings of the wake word for a session to count
POSITIVE = "positive"
NEGATIVE = "negative"

# (kind, Swedish prompt, English prompt). The wake word is Swedish, so the words are too.
PROMPTS: list[tuple[str, str, str]] = [
    *[(POSITIVE, "Säg: Hej huset.", "Say: Hej huset.")] * 5,
    *[(POSITIVE, "Säg Hej huset lite tystare.", "Say Hej huset a little quieter.")] * 3,
    *[(POSITIVE, "Säg Hej huset lite snabbare.", "Say Hej huset a little faster.")] * 3,
    *[(POSITIVE, "Säg Hej huset som om du kommer in genom dörren.", "Say Hej huset as if you were just coming in.")] * 2,
    *[(POSITIVE, "Gå ett par steg bort och säg: Hej huset.", "Take a few steps back and say: Hej huset.")] * 4,
    *[(POSITIVE, "Vänd dig bort och säg: Hej huset.", "Turn away and say: Hej huset.")] * 3,
    (NEGATIVE, "Säg: Hej.", "Say: Hej."),
    (NEGATIVE, "Säg: Huset.", "Say: Huset."),
    (NEGATIVE, "Säg: Hela huset.", "Say: Hela huset."),
    (NEGATIVE, "Säg: Nej huset.", "Say: Nej huset."),
    (NEGATIVE, "Säg: Hej Hugo.", "Say: Hej Hugo."),
    (NEGATIVE, "Säg: Hej hej.", "Say: Hej hej."),
    (NEGATIVE, "Säg: Hejsan, hur är det?", "Say: Hejsan, hur är det?"),
    (NEGATIVE, "Säg: Det huset där borta.", "Say: Det huset där borta."),
]

# Words that sound like the wake word, for the trainer's "Phrases to reject".
REJECT = ["hej", "huset", "hela huset", "nej huset", "hej hugo", "hej hej", "hejsan", "det huset", "hej husse", "hej hussein"]


@dataclass
class Recording:
    """The person being recorded, and how far they have come."""

    person: str
    kind: str = POSITIVE
    session: str | None = None  # "Lär känna" on a panel: kept only when the session is finished
    done: dict[str, int] = field(default_factory=lambda: {POSITIVE: 0, NEGATIVE: 0})


def active(hass: HomeAssistant) -> Recording | None:
    return hass.data.get(DOMAIN, {}).get(ACTIVE)


async def async_record(hass: HomeAssistant, satellite: str, person: str) -> Recording:
    """Ask for every prompt on the Satellite1. The speech-to-text sends each answer to the brain."""
    sv = hass.config.language.startswith("sv")
    recording = Recording(person)
    hass.data.setdefault(DOMAIN, {})[ACTIVE] = recording
    try:
        for kind, swedish, english in PROMPTS:
            recording.kind = kind
            try:
                await hass.services.async_call(
                    "assist_satellite",
                    "ask_question",
                    {"entity_id": satellite, "question": swedish if sv else english, "preannounce": False},
                    blocking=True,
                    return_response=True,
                )
            except Exception as err:  # noqa: BLE001 - one missed prompt is fine
                _LOGGER.debug("No answer to a prompt: %s", err)
    finally:
        hass.data.get(DOMAIN, {}).pop(ACTIVE, None)
    return recording


def describe(summary: dict, names: dict[str, str]) -> str:
    """'Lisa 20, Erik 15' from the brain's summary of the recordings."""
    people = (summary.get(POSITIVE) or {}).get("people") or {}
    if not people:
        return "–"
    parts = []
    for safe_name, count in sorted(people.items()):
        name = names.get(safe_name, safe_name.removeprefix("person_").replace("_", " ").title())
        parts.append(f"{name} {count}")
    return ", ".join(parts)
