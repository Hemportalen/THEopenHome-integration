"""Constants for the wall panels and THEtv in THEsmartHome."""

from __future__ import annotations

from pathlib import Path

# The panels' own namespace: hass.data, storage, websocket commands, signals and
# device identifiers. Kept from when the panels were their own integration
# (THEhomeDisplay), so the panel app, the agent and stored settings stay the same.
DOMAIN = "thesmarthome_panels"
# The same namespace before the rename to THEsmartHome (THEopenHome 0.13 and older).
OLD_DOMAIN = "theopenhome_panels"
# The config entries are THEsmartHome's: one per panel (kind "panel") and per THEtv (kind "tv").
ENTRY_DOMAIN = "thesmarthome"
CONF_KIND = "kind"
KIND_PANEL = "panel"
KIND_TV = "tv"
PANEL_KINDS = (KIND_PANEL, KIND_TV)
MANUFACTURER = "THEsmartHome"
MODEL = "THEhomePanel"

CONF_PANEL_ID = "panel_id"
CONF_HOST = "host"
CONF_HOST_KEY = "host_key"
CONF_MAC = "mac"

# Where the panel UI is served. The kiosk on each panel opens
# <ha>/thesmarthome-panel/?panel=<panel id>.
URL_BASE = "/thesmarthome-panel"
# The address from before the rename to THEsmartHome (THEopenHome 0.13 and older).
OLD_URL_BASE = "/theopenhome-panel"
FRONTEND_DIR = Path(__file__).parent / "frontend"
PANEL_FILES_DIR = Path(__file__).parent / "panel_files"

STORAGE_KEY = DOMAIN
STORAGE_VERSION = 1

# Version of the agent in panel_files/agent/. Keep in step with AGENT_VERSION there.
AGENT_VERSION = "0.5.0"

PLATFORMS = ["binary_sensor", "button", "number", "select", "sensor", "switch", "text", "update"]

# MQTT topics shared with the panel agent.
TOPIC_BASE = "thesmarthome/panel"
# An agent from before the rename (0.3.0 and older) uses this until it has updated itself.
OLD_TOPIC_BASE = "theopenhome/panel"

DATA_HOUSE = "house"
DATA_STORE = "store"
DATA_SETUP_DONE = "setup_done"

# Signal sent when settings or the house model change; websocket subscribers listen.
SIGNAL_SETTINGS = f"{DOMAIN}_settings"
# Someone dealt with the doorbell or a detection on a panel (for the TVs).
SIGNAL_HANDLED = f"{DOMAIN}_handled"
