"""Constants for the THEopenHome integration."""

from __future__ import annotations

from pathlib import Path

DOMAIN = "theopenhome"
TITLE = "THEopenHome"

CONF_MODULES = "modules"

# Config entries: one for the house (packages and modules), one per device.
CONF_KIND = "kind"
KIND_HOUSE = "house"
KIND_WALLSWITCH = "wallswitch"
KIND_SATELLITE1 = "satellite1"
KIND_PRESENCE = "presence_pro"  # Everything Presence Pro
KIND_WEATHER = "weather_station"
WEATHER_UNIQUE_ID = "weather_station"
HOUSE_UNIQUE_ID = "house"

CONF_MAC = "mac"
CONF_HOST = "host"
CONF_PORT = "port"
CONF_NAME = "name"
CONF_AREA = "area"
CONF_SLOTS = "slots"
# The room drawn around an Everything Presence Pro on a panel: [[x, y], ...] in mm.
CONF_ROOM = "room"
# The name and room from the flow still have to be given to the device.
CONF_APPLY = "apply"

# The house AI agents that THEopenHome's assistant passes questions on to.
CONF_AGENT = "agent"
CONF_AGENT_NO_CONTROL = "agent_no_control"

# Where a Satellite1's answers are spoken (options of its entry).
CONF_REPLY = "reply"
CONF_SPEAKER = "speaker"
REPLY_ROOM = "room"  # the room's ceiling speakers (Music Assistant)
REPLY_SPEAKER = "speaker"  # a speaker chosen by hand
REPLY_SATELLITE = "satellite"  # the Satellite1's own speaker
REPLIES = (REPLY_ROOM, REPLY_SPEAKER, REPLY_SATELLITE)

# THEopenHome's brain on the Mac Studio (options of the house entry).
CONF_BRAIN_URL = "brain_url"
CONF_BRAIN_TOKEN = "brain_token"
CONF_SUGGESTIONS = "suggestions"
CONF_SPEAK_SUGGESTIONS = "speak_suggestions"
CONF_QUIET_START = "quiet_start"
CONF_QUIET_END = "quiet_end"
BRAIN_OPTIONS = (
    CONF_BRAIN_URL,
    CONF_BRAIN_TOKEN,
    CONF_SUGGESTIONS,
    CONF_SPEAK_SUGGESTIONS,
    CONF_QUIET_START,
    CONF_QUIET_END,
    "voice_id",
)
SERVICE_ANSWER = "suggestion_answer"
SERVICE_NEW_OWNER = "new_owner"

# Who is speaking (options of the house entry).
CONF_VOICE_ID = "voice_id"  # recognise who is speaking (on by default with the brain)
CONF_STT = "stt"  # the speech-to-text THEopenHome passes the audio on to (Whisper), found by itself
CONF_VOICE_RESTORE = "voice_restore"  # {pipeline ID: its own speech-to-text}, to put back when turned off
CONF_PEOPLE = "people"  # {person entity ID: role}
CONF_NEW_OWNER_SINCE = "new_owner_since"  # when the house got a new owner: the brain learns only from then on
ISSUE_ENROLL = "voice_enroll"  # + "_" + person object ID

PAYLOAD_DIR = Path(__file__).parent / "payload"

# core is always installed: every other package builds on it.
REQUIRED_MODULES: tuple[str, ...] = ("core",)
OPTIONAL_MODULES: tuple[str, ...] = (
    "presence",
    "lighting",
    "climate",
    "energy",
    "security",
    "outdoor",
    "household",
    "media",
    "panels",
    "assistant",
)
ALL_MODULES: tuple[str, ...] = REQUIRED_MODULES + OPTIONAL_MODULES
DEFAULT_MODULES: list[str] = list(OPTIONAL_MODULES)

# Labels the packages look for, and the modules that use them.
# The label ID Home Assistant gives each label is the slug of its name,
# so the name must slug to the ID the packages use.
LABELS: dict[str, dict[str, object]] = {
    "theopenhome_manual": {
        "name": "THEopenHome manual",
        "icon": "mdi:hand-back-right",
        "description": "Lights and thermostats that THEopenHome automations leave alone",
        "modules": ("lighting", "climate"),
    },
    "theopenhome_evening": {
        "name": "THEopenHome evening",
        "icon": "mdi:weather-sunset",
        "description": "Lights that are on in the evening",
        "modules": ("lighting",),
    },
    "theopenhome_garden": {
        "name": "THEopenHome garden",
        "icon": "mdi:flower",
        "description": "Garden and terrace lights",
        "modules": ("outdoor", "lighting"),
    },
    "theopenhome_security": {
        "name": "THEopenHome security",
        "icon": "mdi:shield-home",
        "description": "Lights that stay on when the house is armed",
        "modules": ("security", "lighting"),
    },
    "theopenhome_wet_room": {
        "name": "THEopenHome wet room",
        "icon": "mdi:shower",
        "description": "Areas: bathrooms and laundry (humidity boosts ventilation)",
        "modules": ("climate",),
    },
    "theopenhome_ventilation": {
        "name": "THEopenHome ventilation",
        "icon": "mdi:fan",
        "description": "The ventilation fan (FTX)",
        "modules": ("climate",),
    },
    "theopenhome_floor_heating_pump": {
        "name": "THEopenHome floor heating pump",
        "icon": "mdi:pump",
        "description": "Floor heating circulation pump, on while a room calls for heat",
        "modules": ("climate",),
    },
    "theopenhome_grid_import": {
        "name": "THEopenHome grid import",
        "icon": "mdi:transmission-tower-import",
        "description": "The meter's import sensors (power and energy)",
        "modules": ("energy",),
    },
    "theopenhome_grid_export": {
        "name": "THEopenHome grid export",
        "icon": "mdi:transmission-tower-export",
        "description": "The meter's export sensors (power and energy)",
        "modules": ("energy",),
    },
    "theopenhome_solar": {
        "name": "THEopenHome solar",
        "icon": "mdi:solar-power",
        "description": "Solar sensors",
        "modules": ("energy",),
    },
    "theopenhome_battery": {
        "name": "THEopenHome battery",
        "icon": "mdi:home-battery",
        "description": "Home battery sensors",
        "modules": ("energy",),
    },
    "theopenhome_pool": {
        "name": "THEopenHome pool",
        "icon": "mdi:pool",
        "description": "Pool sensors (pH, chlorine, ORP, temperature)",
        "modules": ("outdoor",),
    },
    "theopenhome_pool_pump": {
        "name": "THEopenHome pool pump",
        "icon": "mdi:pump",
        "description": "The pool pump",
        "modules": ("outdoor",),
    },
    "theopenhome_pool_heater": {
        "name": "THEopenHome pool heater",
        "icon": "mdi:heat-wave",
        "description": "The pool heater",
        "modules": ("outdoor",),
    },
    "theopenhome_notify": {
        "name": "THEopenHome notify",
        "icon": "mdi:bell-ring",
        "description": "Notify entities that get THEopenHome notifications",
        "modules": ("core",),
    },
}

ISSUE_RESTART = "restart_required"
ISSUE_SECRETS = "missing_secrets"
ISSUE_CONFIG = "configuration_not_updated"
ISSUE_INVALID = "config_check_failed"
ISSUE_PREFER_LOCAL = "pipeline_prefer_local"

# Companions: the integrations and apps THEopenHome builds on, installed by
# itself when missing (option of the house entry, on by default).
CONF_COMPANIONS = "companions"
COMPANIONS_DONE = "companions_done"  # in the house entry's data: what was already handled once
# Integrations copied into custom_components (domain: the module that needs it). None now:
# the wall panels, once THEhomeDisplay, are part of THEopenHome (see panels/migrate.py).
BUNDLED_INTEGRATIONS: dict[str, str] = {}
ISSUE_COMPANIONS = "companions_manual"
NOTIFY_COMPANIONS = "theopenhome_companions"
