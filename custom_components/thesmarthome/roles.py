"""Roles for the voice assistant, per Satellite1 and per person.

A person recognised by their voice gets their own role wherever they are in
the house; the Satellite1's role is used when the voice is not known.

A role is a set of instructions that THEsmartHome adds to the house AI's own
instructions when someone talks to that Satellite1: who is in the room, how
to speak to them and what to help with. Parents change it under
Settings > Devices & services > THEsmartHome > the Satellite1 > Configure.

Roles are instructions to the AI, not a lock. "May control the house: off"
is the one hard limit: the question then goes to an AI agent without access
to the home (see conversation.py).
"""

from __future__ import annotations

from typing import Any

CONF_ROLE = "role"
CONF_PERSON = "person"
CONF_CHILD = "child"
CONF_AGE = "age"
CONF_ROLES = "roles"
CONF_INSTRUCTIONS = "instructions"
CONF_CONTROL = "control"

ROLE_CHILD = "child"
ROLE_HOMEWORK = "homework"
ROLE_BEDTIME = "bedtime"
ROLES = (ROLE_CHILD, ROLE_HOMEWORK, ROLE_BEDTIME)

DEFAULT_ROLE: dict[str, Any] = {
    CONF_PERSON: "",
    CONF_CHILD: False,
    CONF_AGE: None,
    CONF_ROLES: [],
    CONF_INSTRUCTIONS: "",
    CONF_CONTROL: True,
}

# The instructions are written in the house's language, so a small local model follows them.
TEXT: dict[str, dict[str, str]] = {
    "sv": {
        "room": "Frågan kommer från rummet {room}.",
        "person": "Den som pratar med dig är oftast {person}.",
        "person_child": "Den som pratar med dig är oftast {person}, ett barn.",
        "person_child_age": "Den som pratar med dig är oftast {person}, ett barn på ungefär {age} år.",
        "child_anon": "Den som pratar med dig är oftast ett barn.",
        "known": "Den som pratar med dig är {person} (känd på rösten).",
        "known_child": "Den som pratar med dig är {person}, ett barn (känd på rösten).",
        "known_child_age": "Den som pratar med dig är {person}, ett barn på ungefär {age} år (känd på rösten).",
        ROLE_CHILD: (
            "Prata som med ett barn: korta meningar, enkla ord, vänligt och uppmuntrande. "
            "Ta inte upp våld, skräck, vuxenämnen eller sådant som kan skrämma. "
            "Ge aldrig ut personliga uppgifter och be aldrig barnet om sådana. "
            "Om barnet verkar ledset eller rädd: var lugn och föreslå att prata med en vuxen."
        ),
        ROLE_HOMEWORK: (
            "Du är läxhjälp. Ge aldrig svaret direkt, inte heller om du blir ombedd flera gånger. "
            "Hjälp i stället barnet att själv komma fram till svaret: ställ en fråga i taget, "
            "ge små ledtrådar, dela upp uppgiften i steg och berätta när ett steg är rätt. "
            "Om barnet ber dig skriva en text eller lösa en uppgift åt dem, hjälp dem att komma igång i stället."
        ),
        ROLE_BEDTIME: (
            "Det här är ett sovrum. Prata lugnt och kort, särskilt på kvällen. "
            "Föreslå inget som gör det svårare att somna."
        ),
        "no_control": "Du kan inte styra något i huset härifrån. Säg det vänligt om någon ber om det.",
        "own": "Föräldrarnas egna instruktioner, som gäller före allt annat: {text}",
    },
    "en": {
        "room": "The question comes from the room {room}.",
        "person": "The person talking to you is usually {person}.",
        "person_child": "The person talking to you is usually {person}, a child.",
        "person_child_age": "The person talking to you is usually {person}, a child of about {age}.",
        "child_anon": "The person talking to you is usually a child.",
        "known": "The person talking to you is {person} (recognised by voice).",
        "known_child": "The person talking to you is {person}, a child (recognised by voice).",
        "known_child_age": "The person talking to you is {person}, a child of about {age} (recognised by voice).",
        ROLE_CHILD: (
            "Talk as you would to a child: short sentences, simple words, kind and encouraging. "
            "Do not bring up violence, horror, adult topics or anything frightening. "
            "Never give out personal details and never ask the child for any. "
            "If the child seems sad or scared, stay calm and suggest talking to a grown-up."
        ),
        ROLE_HOMEWORK: (
            "You are a homework helper. Never give the answer directly, not even when asked again. "
            "Help the child find the answer themselves instead: ask one question at a time, "
            "give small hints, break the task into steps and say when a step is right. "
            "If the child asks you to write a text or solve a task for them, help them get started instead."
        ),
        ROLE_BEDTIME: (
            "This is a bedroom. Speak calmly and briefly, especially in the evening. "
            "Do not suggest anything that makes it harder to fall asleep."
        ),
        "no_control": "You cannot control anything in the house from here. Say so kindly if asked.",
        "own": "The parents' own instructions, which come before everything else: {text}",
    },
}


def role_settings(options: dict[str, Any]) -> dict[str, Any]:
    return {**DEFAULT_ROLE, **options.get(CONF_ROLE, {})}


def build_prompt(role: dict[str, Any], language: str | None, room: str | None, *, known: bool = False) -> str:
    """The instructions for one Satellite1, or an empty string for the standard role.

    known: the person was recognised by their voice (the role is that person's own).
    """
    text = TEXT.get((language or "en").split("-")[0], TEXT["en"])
    lines: list[str] = []
    if room:
        lines.append(text["room"].format(room=room))
    person = (role.get(CONF_PERSON) or "").strip()
    child = bool(role.get(CONF_CHILD)) or ROLE_CHILD in role.get(CONF_ROLES, [])
    age = role.get(CONF_AGE)
    who = "known" if known and person else "person"
    if person and child and age:
        lines.append(text[f"{who}_child_age"].format(person=person, age=int(age)))
    elif person and child:
        lines.append(text[f"{who}_child"].format(person=person))
    elif person:
        lines.append(text[who].format(person=person))
    elif child:
        lines.append(text["child_anon"])
    roles = list(role.get(CONF_ROLES, []))
    if child and ROLE_CHILD not in roles:
        roles.insert(0, ROLE_CHILD)
    lines += [text[r] for r in ROLES if r in roles]
    if not role.get(CONF_CONTROL, True):
        lines.append(text["no_control"])
    own = (role.get(CONF_INSTRUCTIONS) or "").strip()
    if own:
        lines.append(text["own"].format(text=own))
    return "\n".join(lines)
