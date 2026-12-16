"""Who is speaking: the link between the voice assistant and the brain's voice profiles.

THEopenHome's speech-to-text (stt.py) passes the audio on to the house's own
speech-to-text (Whisper) and, at the same time, asks the brain on the Mac
Studio whose voice it is. The answer is kept for the rest of that voice run,
so THEopenHome's assistant knows who is asking and uses that person's role.

While a person's voice is being learned, the same audio is added to their
profile instead.
"""

from __future__ import annotations

import contextvars
import re
import time
from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant

from .const import CONF_PEOPLE, DOMAIN

# The person who is speaking in this voice run (set by the speech-to-text, read by the assistant).
SPEAKER: contextvars.ContextVar[Speaker | None] = contextvars.ContextVar("theopenhome_speaker", default=None)
LAST_FOR = 20  # seconds: a question typed or sent another way does not use an old voice

# Phrases read aloud when a voice is learned: different sounds, short and long, everyday words.
PHRASES = {
    "sv": [
        "Hej huset, vad blir det för väder i morgon?",
        "Tänd lamporna i köket och sänk musiken lite.",
        "Vilken tid går bussen till skolan på måndag?",
        "Påminn mig om att handla mjölk, bröd och ägg.",
        "Hur varmt är det ute just nu?",
        "Spela lugn musik i vardagsrummet.",
        "Sju, åtta, nio, tio, elva, tolv.",
        "Har någon glömt att stänga garageporten?",
        "Jag vill ha det lite svalare i sovrummet i natt.",
        "Vad står det i kalendern i helgen?",
        "Släck allt på övervåningen när vi har gått och lagt oss.",
        "Kan du läsa upp dagens nyheter?",
        "Sätt en timer på tjugo minuter för pastan.",
        "Det är fredag och vi ska titta på film.",
        "God natt, huset. Vi ses i morgon.",
    ],
    "en": [
        "Hey house, what will the weather be like tomorrow?",
        "Turn on the kitchen lights and lower the music a little.",
        "When does the bus to school leave on Monday?",
        "Remind me to buy milk, bread and eggs.",
        "How warm is it outside right now?",
        "Play some calm music in the living room.",
        "Seven, eight, nine, ten, eleven, twelve.",
        "Did someone forget to close the garage door?",
        "I would like the bedroom a bit cooler tonight.",
        "What is in the calendar this weekend?",
        "Turn everything off upstairs when we have gone to bed.",
        "Can you read me today's news?",
        "Set a timer for twenty minutes for the pasta.",
        "It is Friday and we are going to watch a film.",
        "Good night, house. See you tomorrow.",
    ],
}


@dataclass(frozen=True)
class Speaker:
    person: str | None  # person entity ID, or None if the voice is not known
    score: float
    utterance: str
    at: float


def phrases(language: str) -> list[str]:
    return PHRASES["sv" if language.startswith("sv") else "en"]


def remember(hass: HomeAssistant, speaker: Speaker) -> None:
    SPEAKER.set(speaker)
    hass.data.setdefault(DOMAIN, {})["last_speaker"] = speaker


def current(hass: HomeAssistant) -> Speaker | None:
    """Who is speaking now: from this voice run, or the last one if it was just now."""
    speaker = SPEAKER.get()
    if speaker is None:
        last = hass.data.get(DOMAIN, {}).get("last_speaker")
        if last is not None and time.time() - last.at < LAST_FOR:
            speaker = last
    return speaker


def person_name(hass: HomeAssistant, person: str | None) -> str | None:
    state = hass.states.get(person) if person else None
    return state.name if state else None


def person_role(options: dict[str, Any], person: str | None) -> dict[str, Any] | None:
    return (options.get(CONF_PEOPLE) or {}).get(person) if person else None


CORRECTION = {
    "sv": re.compile(r"^\s*det var inte (?P<wrong>[\wåäöÅÄÖ-]+)[ ,]+(?:det var|utan) (?P<right>[\wåäöÅÄÖ-]+)\W*$", re.I),
    "en": re.compile(r"^\s*(?:that|it) was(?:n't| not) (?P<wrong>[\w-]+)[ ,]+(?:it was|that was|but) (?P<right>[\w-]+)\W*$", re.I),
}


def correction(hass: HomeAssistant, text: str, language: str) -> str | None:
    """'Det var inte Lisa, det var Erik' -> person.erik (the person called Erik), else None."""
    match = CORRECTION["sv" if language.startswith("sv") else "en"].match(text or "")
    if match is None:
        return None
    wanted = match.group("right").casefold()
    for state in hass.states.async_all("person"):
        if state.name.casefold() == wanted or state.name.casefold().split()[0] == wanted:
            return state.entity_id
    return None
