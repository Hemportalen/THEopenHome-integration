"""The owner change: the seller hands the house over, the new owner takes it."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import Context, HomeAssistant, ServiceCall
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry, MockModule, MockUser, mock_integration

from custom_components.thesmarthome.panels.const import DOMAIN, ENTRY_DOMAIN


@pytest.fixture
async def panel(hass: HomeAssistant) -> MockConfigEntry:
    await async_setup_component(hass, "http", {})
    entry = MockConfigEntry(
        domain=ENTRY_DOMAIN,
        title="Entré",
        unique_id="panel-entre",
        data={"kind": "panel", "panel_id": "panel-entre", "host": "10.0.50.22", "mac": "2c:cf:67:00:00:02"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
def backups(hass: HomeAssistant) -> list[ServiceCall]:
    calls: list[ServiceCall] = []

    async def create(call: ServiceCall) -> None:
        calls.append(call)

    hass.services.async_register("backup", "create_automatic", create)
    return calls


@pytest.fixture
async def house(hass: HomeAssistant, panel: MockConfigEntry, hass_owner_user: MockUser) -> dict[str, Any]:
    """A lived-in house: a house code, people, cars, a person with a login, a phone and a Spotify account."""
    from homeassistant.components import person

    assert await async_setup_component(hass, "person", {})
    await person.async_create_person(hass, "Robin", user_id=hass_owner_user.id)
    await person.async_create_person(hass, "Kim")
    store = hass.data[DOMAIN]["store"]
    store.set_pin("0000", "4321")
    store.set_people([{"id": 1, "name": "Robin", "role": "vuxen"}])
    store.set_plates([{"id": 1, "plate": "ABC123"}])
    for domain in ("mobile_app", "spotify", "met"):
        mock_integration(hass, MockModule(domain))
    phone = MockConfigEntry(domain="mobile_app", title="Robins telefon", data={"device_name": "Robin"})
    phone.add_to_hass(hass)
    MockConfigEntry(domain="spotify", title="Robin på Spotify", data={"auth_implementation": "spotify", "token": {}}).add_to_hass(hass)
    MockConfigEntry(domain="met", title="Hem", data={"track_home": True}).add_to_hass(hass)
    # The seller logs in with a user name, and is logged in on a phone; a partner has an administrator too.
    from homeassistant.auth.providers import homeassistant as auth_ha

    provider = auth_ha.async_get_provider(hass)
    await provider.async_add_auth("robin", "saljarens-losen")
    await hass.auth.async_link_user(hass_owner_user, await provider.async_get_or_create_credentials({"username": "robin"}))
    phone_login = await hass.auth.async_create_refresh_token(hass_owner_user, "https://home-assistant.io/iOS")
    partner = await hass.auth.async_create_user("Sam", group_ids=["system-admin"])
    return {"store": store, "seller": hass_owner_user, "phone": phone, "phone_login": phone_login, "partner": partner}


async def _unlocked(hass: HomeAssistant, hass_ws_client: Any, token: str, code: str):  # type: ignore[no-untyped-def]
    ws = await hass_ws_client(hass, token)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/admin/unlock", "code": code})
    assert (await ws.receive_json())["result"] == {"ok": True}
    return ws


async def test_owner_change(
    hass: HomeAssistant, house: dict[str, Any], backups: list, hass_ws_client: Any, hass_read_only_access_token: str
) -> None:
    store, seller = house["store"], house["seller"]
    ws = await _unlocked(hass, hass_ws_client, hass_read_only_access_token, "4321")

    # The house code is asked for again.
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/admin/handover_start", "code": "1111"})
    assert (await ws.receive_json())["error"]["code"] == "wrong_code"
    assert not backups and store.data["people"]

    await ws.send_json({"id": 3, "type": f"{DOMAIN}/admin/handover_start", "code": "4321"})
    result = (await ws.receive_json())["result"]
    code = result["code"]
    assert len(code) == 4 and code.isdigit()
    await hass.async_block_till_done()

    # A backup first; then the people, cars, persons and phones are gone.
    assert len(backups) == 1
    assert store.data["people"] == [] and store.data["plates"] == []
    assert hass.data["person"][1].async_items() == []
    assert hass.config_entries.async_entries("mobile_app") == []
    public = store.public()["handover"]
    assert public["active"] and public["tempPin"] and "sellers" not in public
    assert store.data["house"]["handover"] is True
    assert store.check_pin(code) and not store.check_pin("4321")

    # Every panel locked; the new owner unlocks with the one-time code.
    await ws.send_json({"id": 4, "type": f"{DOMAIN}/admin/handover_finish"})
    assert (await ws.receive_json())["error"]["code"] == "locked"
    await ws.send_json({"id": 5, "type": f"{DOMAIN}/admin/unlock", "code": code})
    assert (await ws.receive_json())["result"] == {"ok": True}

    # Not done before the one-time code is replaced.
    await ws.send_json({"id": 6, "type": f"{DOMAIN}/admin/handover_finish"})
    assert (await ws.receive_json())["error"]["code"] == "temp_pin"
    await ws.send_json({"id": 7, "type": f"{DOMAIN}/admin/set_pin", "old": code, "new": "2468"})
    assert (await ws.receive_json())["result"] == {"ok": True}
    assert not store.data["handover"]["tempPin"] and "pin" in store.data["handover"]["done"]

    # The accounts the seller has to hand over: Spotify, not Met.no.
    await ws.send_json({"id": 8, "type": f"{DOMAIN}/admin/handover_accounts"})
    accounts = (await ws.receive_json())["result"]["accounts"]
    assert [a["domain"] for a in accounts] == ["spotify"]

    # The new owner takes over the owner account; the seller is logged out, the partner made inactive.
    await ws.send_json({"id": 9, "type": f"{DOMAIN}/admin/handover_owner", "name": "Alex", "username": "alex", "password": "kort"})
    assert (await ws.receive_json())["error"]["code"] == "short_password"
    await ws.send_json(
        {"id": 10, "type": f"{DOMAIN}/admin/handover_owner", "name": "Alex", "username": "Alex", "password": "ett-langt-losen"}
    )
    assert (await ws.receive_json())["result"] == {"ok": True, "kept": [], "took_over": True}
    from homeassistant.auth.providers import homeassistant as auth_ha

    provider = auth_ha.async_get_provider(hass)
    assert seller.name == "Alex" and seller.is_owner and seller.is_admin and seller.is_active
    assert [c.data["username"] for c in seller.credentials] == ["alex"]
    await provider.async_validate_login("alex", "ett-langt-losen")
    with pytest.raises(auth_ha.InvalidAuth):
        await provider.async_validate_login("robin", "saljarens-losen")
    assert house["phone_login"].id not in seller.refresh_tokens
    assert hass.auth.async_get_refresh_token(house["phone_login"].id) is None
    assert not house["partner"].is_active
    assert [p["name"] for p in hass.data["person"][1].async_items()] == ["Alex"]
    await ws.send_json({"id": 11, "type": f"{DOMAIN}/admin/handover_owner", "name": "Alex", "username": "alex2", "password": "ett-langt-losen"})
    assert (await ws.receive_json())["error"]["code"] == "owner_made"

    await ws.send_json({"id": 12, "type": f"{DOMAIN}/admin/handover_step", "step": "cars"})
    assert (await ws.receive_json())["success"]
    assert store.data["handover"]["done"] == ["pin", "account", "cars"]
    await ws.send_json({"id": 13, "type": f"{DOMAIN}/admin/handover_finish"})
    assert (await ws.receive_json())["success"]
    assert not store.data["handover"]["active"] and store.data["house"]["handover"] is False


async def test_nothing_is_removed_without_a_backup(
    hass: HomeAssistant, house: dict[str, Any], hass_ws_client: Any, hass_read_only_access_token: str
) -> None:
    ws = await _unlocked(hass, hass_ws_client, hass_read_only_access_token, "4321")
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/admin/handover_start", "code": "4321"})
    assert (await ws.receive_json())["error"]["code"] == "no_backup"
    assert house["store"].data["people"] and hass.config_entries.async_entries("mobile_app")
    assert house["seller"].is_active and not house["store"].data["handover"]["active"]


async def test_the_panel_cannot_start_handover_mode_itself(hass: HomeAssistant, panel: MockConfigEntry, hass_ws_client: Any) -> None:
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/update_house", "patch": {"handover": True}})
    assert not (await ws.receive_json())["success"]


async def test_new_owner_in_thesmarthome_is_called(
    hass: HomeAssistant, house: dict[str, Any], backups: list, hass_ws_client: Any, hass_read_only_access_token: str
) -> None:
    calls: list[ServiceCall] = []

    async def new_owner(call: ServiceCall) -> None:
        calls.append(call)

    hass.services.async_register("thesmarthome", "new_owner", new_owner)
    ws = await _unlocked(hass, hass_ws_client, hass_read_only_access_token, "4321")
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/admin/handover_start", "code": "4321"})
    assert (await ws.receive_json())["success"]
    assert len(calls) == 1


async def test_a_forgotten_house_code(
    hass: HomeAssistant,
    house: dict[str, Any],
    hass_ws_client: Any,
    hass_read_only_access_token: str,
    hass_read_only_user: MockUser,
) -> None:
    """An administrator makes a new one-time code; only they see it, and it must be changed."""
    from homeassistant.exceptions import Unauthorized

    store = house["store"]
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            ENTRY_DOMAIN, "new_house_code", {}, blocking=True, return_response=True,
            context=Context(user_id=hass_read_only_user.id),
        )
    assert store.check_pin("4321")

    result = await hass.services.async_call(
        ENTRY_DOMAIN, "new_house_code", {}, blocking=True, return_response=True,
        context=Context(user_id=house["seller"].id),
    )
    code = result["code"]
    assert len(code) == 4 and code.isdigit()
    assert store.data["handover"]["tempPin"] and not store.data["handover"]["active"]
    assert store.public()["handover"]["tempPin"] and "pin" not in str(store.public().get("pin", ""))
    if code != "4321":
        assert not store.check_pin("4321")

    ws = await _unlocked(hass, hass_ws_client, hass_read_only_access_token, code)
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/admin/set_pin", "old": code, "new": "2468"})
    assert (await ws.receive_json())["success"]
    assert store.check_pin("2468")
    assert not store.data["handover"]["tempPin"] and store.data["handover"]["done"] == []


async def test_the_new_owner_cannot_take_someone_elses_user_name(
    hass: HomeAssistant, house: dict[str, Any], backups: list, hass_ws_client: Any, hass_read_only_access_token: str
) -> None:
    from homeassistant.auth.providers import homeassistant as auth_ha

    await auth_ha.async_get_provider(hass).async_add_auth("kim", "nagon-annans")
    ws = await _unlocked(hass, hass_ws_client, hass_read_only_access_token, "4321")
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/admin/handover_start", "code": "4321"})
    code = (await ws.receive_json())["result"]["code"]
    ws = await _unlocked(hass, hass_ws_client, hass_read_only_access_token, code)
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/admin/handover_owner", "name": "Kim", "username": "kim", "password": "ett-langt-losen"})
    assert (await ws.receive_json())["error"]["code"] == "username_taken"
    assert house["seller"].name != "Kim" and house["seller"].refresh_tokens
    # Keeping the seller's own user name is fine; the password still changes.
    await ws.send_json({"id": 3, "type": f"{DOMAIN}/admin/handover_owner", "name": "Kim", "username": "robin", "password": "ett-langt-losen"})
    assert (await ws.receive_json())["result"]["took_over"]
    await auth_ha.async_get_provider(hass).async_validate_login("robin", "ett-langt-losen")
