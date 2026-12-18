"""The owner change: the seller hands the house over, the new owner takes it.

Hand over (Admin › Ny ägare, with the house code):
  1. A backup of Home Assistant is made first, so everything can be put back.
  2. People: the panels' people and approved cars, Home Assistant's persons and
     the phones (Mobile App) go. THEsmartHome forgets every voice, role and what
     the house has learned (the service thesmarthome.new_owner).
  3. The house code becomes a one-time code, shown once, for the buyer.
Rooms, devices, panels, wall switches, the weather station, automations and the
house's settings are kept.

Välkommen hem (the new owner, unlocked with the one-time code) goes through:
a new house code, taking over the house's Home Assistant owner account (new
name, user name and password; every login it had is logged out, and the previous
owners' other accounts are made inactive, which an administrator can undo), people and
phones, Lär känna, cars, alarm codes and notifications, and the accounts the
seller has to hand over (Spotify, UniFi, the robots' apps ...).
"""

from __future__ import annotations

import logging
import re
import secrets
import time
from typing import Any

from homeassistant.auth.const import GROUP_ID_ADMIN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .const import DATA_STORE, DOMAIN

_LOGGER = logging.getLogger(__name__)

THESMARTHOME = "thesmarthome"
# Integrations whose config entries hold the previous owners' things, not an account.
NOT_ACCOUNTS = {THESMARTHOME, DOMAIN, "mobile_app", "met", "sun", "backup", "radio_browser", "shopping_list"}
ACCOUNT_KEYS = re.compile(r"user|pass|token|api_key|apikey|email|auth|account|secret", re.I)
USERNAME = re.compile(r"^[a-z0-9._-]{3,32}$")


class HandoverError(HomeAssistantError):
    """Why the owner change stopped; the key is shown on the panel."""

    def __init__(self, key: str, detail: str = "") -> None:
        super().__init__(detail or key)
        self.key = key


def _store(hass: HomeAssistant):  # type: ignore[no-untyped-def]
    return hass.data[DOMAIN][DATA_STORE]


async def _async_backup(hass: HomeAssistant) -> None:
    if not hass.services.has_service("backup", "create_automatic"):
        raise HandoverError("no_backup", "Backups are not set up in Home Assistant")
    try:
        await hass.services.async_call("backup", "create_automatic", {}, blocking=True)
    except Exception as err:  # noqa: BLE001 - nothing may be removed without a backup
        raise HandoverError("backup_failed", str(err)) from err


async def _async_sellers(hass: HomeAssistant, keep: set[str]) -> list[str]:
    """The previous owners: administrators and everyone who is a person, never system users or panels."""
    person_users: set[str] = set()
    if "person" in hass.data:
        _yaml, storage, _component = hass.data["person"]
        person_users = {item["user_id"] for item in storage.async_items() if item.get("user_id")}
    return [
        user.id
        for user in await hass.auth.async_get_users()
        if not user.system_generated and user.is_active and user.id not in keep and (user.is_admin or user.id in person_users)
    ]


async def async_hand_over(hass: HomeAssistant, caller_id: str | None) -> str:
    """Hand the house over. Returns the one-time house code for the buyer."""
    await _async_backup(hass)
    sellers = await _async_sellers(hass, {caller_id} if caller_id else set())

    if hass.services.has_service(THESMARTHOME, "new_owner"):
        try:
            await hass.services.async_call(THESMARTHOME, "new_owner", {}, blocking=True)
        except HomeAssistantError as err:
            raise HandoverError("brain", str(err)) from err

    if "person" in hass.data:
        _yaml, storage, _component = hass.data["person"]
        for item in list(storage.async_items()):
            await storage.async_delete_item(item["id"])
    for entry in hass.config_entries.async_entries("mobile_app"):
        await hass.config_entries.async_remove(entry.entry_id)

    code = f"{secrets.randbelow(10000):04d}"
    _store(hass).hand_over(code, sellers, time.time())
    _LOGGER.info("The house was handed over; %d previous accounts wait for the new owner", len(sellers))
    return code


def accounts(hass: HomeAssistant) -> list[dict[str, str]]:
    """The integrations signed in with an account that the seller has to hand over or remove."""
    out: list[dict[str, str]] = []
    for entry in hass.config_entries.async_entries():
        if entry.domain in NOT_ACCOUNTS or entry.source == "ignore":
            continue
        if any(ACCOUNT_KEYS.search(str(key)) for key in entry.data):
            out.append({"domain": entry.domain, "title": entry.title})
    if "alarmo" in hass.config.components:
        out.append({"domain": "alarmo", "title": "Alarmo"})
    return sorted(out, key=lambda a: a["title"].lower())


async def async_make_owner(hass: HomeAssistant, name: str, username: str, password: str) -> dict[str, Any]:
    """The new owner takes over the house's Home Assistant owner account.

    The account gets the new owner's name, user name and password, and every
    login it had (the seller's phones, browsers and long-lived tokens) is logged
    out. The previous owners' other accounts are made inactive. Without an owner
    account to take over, a new administrator is made instead.
    """
    from homeassistant.auth.providers import homeassistant as auth_ha  # noqa: PLC0415
    from homeassistant.components import person  # noqa: PLC0415

    store = _store(hass)
    state = store.data["handover"]
    if not state["active"]:
        raise HandoverError("not_active")
    if state["owner"]:
        raise HandoverError("owner_made")
    name, username = name.strip(), username.strip().lower()
    if not name or not USERNAME.match(username):
        raise HandoverError("bad_username")
    if len(password) < 8:
        raise HandoverError("short_password")

    provider = auth_ha.async_get_provider(hass)
    owner = next(
        (u for u in await hass.auth.async_get_users() if u.is_owner and u.is_active and not u.system_generated),
        None,
    )
    if owner is not None:
        await _async_take_over(hass, provider, owner, name, username, password)
        user = owner
    else:
        try:
            await provider.async_add_auth(username, password)
        except auth_ha.InvalidUser as err:
            raise HandoverError("username_taken") from err
        credentials = await provider.async_get_or_create_credentials({"username": username})
        user = await hass.auth.async_create_user(name, group_ids=[GROUP_ID_ADMIN])
        await hass.auth.async_link_user(user, credentials)
        user.is_owner = True
        hass.auth._store._async_schedule_save()  # noqa: SLF001 - Home Assistant has no API to set the owner
    if "person" in hass.data:
        await person.async_create_person(hass, name, user_id=user.id)

    kept: list[str] = []
    for user_id in state["sellers"]:
        old = await hass.auth.async_get_user(user_id)
        if old is None or old.id == user.id:
            continue
        try:
            await hass.auth.async_update_user(old, is_active=False)
        except ValueError:
            kept.append(old.name or old.id)
    store.owner_made()
    _LOGGER.info("The new owner took over the owner account; %d other accounts were made inactive", len(state["sellers"]) - len(kept))
    return {"ok": True, "kept": kept, "took_over": owner is not None}


async def _async_take_over(hass: HomeAssistant, provider, owner, name: str, username: str, password: str) -> None:  # type: ignore[no-untyped-def]
    from homeassistant.auth.providers import homeassistant as auth_ha  # noqa: PLC0415

    ours = [c for c in owner.credentials if c.auth_provider_type == "homeassistant" and c.auth_provider_id is None]
    taken = {provider.data.normalize_username(u["username"]) for u in provider.data.users}
    own = {provider.data.normalize_username(c.data["username"]) for c in ours}
    if username in taken - own:
        raise HandoverError("username_taken")

    if ours:
        cred = ours[0]
        if provider.data.normalize_username(cred.data["username"]) != username:
            try:
                await provider.async_change_username(cred, username)
            except auth_ha.InvalidUser as err:
                raise HandoverError("username_taken") from err
        await provider.async_change_password(username, password)
    else:
        await provider.async_add_auth(username, password)
        cred = await provider.async_get_or_create_credentials({"username": username})
        await hass.auth.async_link_user(owner, cred)

    # Only the new login is left: other logins of the account (another provider, a second user name) go.
    for other in list(owner.credentials):
        if other.id == cred.id:
            continue
        await hass.auth.async_remove_credentials(other)  # also removes its user name and password
    # The seller's authenticator app (two-step login) goes with them.
    for module_id in list((await hass.auth.async_get_enabled_mfa(owner)).keys()):
        await hass.auth.async_disable_user_mfa(owner, module_id)
    # Every phone, browser and long-lived token the seller had is logged out.
    for token in list(owner.refresh_tokens.values()):
        hass.auth.async_remove_refresh_token(token)
    await hass.auth.async_update_user(owner, name=name, is_active=True)


def phone_url(hass: HomeAssistant) -> str:
    """The address the Home Assistant app on a new phone connects to (shown as a QR code)."""
    from homeassistant.helpers.network import NoURLAvailableError, get_url  # noqa: PLC0415

    try:
        return get_url(hass, prefer_external=True, allow_cloud=True)
    except NoURLAvailableError:
        return ""
