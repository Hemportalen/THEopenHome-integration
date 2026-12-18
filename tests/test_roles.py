"""Tests for the roles per Satellite1 and THEsmartHome's assistant."""

from pathlib import Path
from unittest.mock import AsyncMock, patch

from homeassistant.components import conversation
from homeassistant.core import Context, HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import intent
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome.const import CONF_MODULES, DOMAIN
from custom_components.thesmarthome.roles import build_prompt

MAC = "aa:bb:cc:dd:ee:11"
CONVERSE = "custom_components.thesmarthome.conversation.async_converse"


def test_prompt_for_lisa() -> None:
    prompt = build_prompt(
        {"person": "Lisa", "child": True, "age": 9, "roles": ["homework"], "instructions": "Bara skolarbete.", "control": False},
        "sv",
        "Lisas rum",
    )
    assert "Lisas rum" in prompt
    assert "Lisa, ett barn på ungefär 9 år" in prompt
    assert "Prata som med ett barn" in prompt  # a child gets the child role too
    assert "Ge aldrig svaret direkt" in prompt
    assert "Du kan inte styra något" in prompt
    assert prompt.endswith("Bara skolarbete.")


def test_standard_role_is_only_the_room() -> None:
    assert build_prompt({"roles": [], "control": True}, "en", "Kitchen") == "The question comes from the room Kitchen."
    assert build_prompt({"roles": [], "control": True}, "en", None) == ""


async def _setup(hass: HomeAssistant) -> tuple[MockConfigEntry, MockConfigEntry, str]:
    (Path(hass.config.config_dir) / "configuration.yaml").write_text("homeassistant:\n  name: Home\n")
    house = MockConfigEntry(
        domain=DOMAIN,
        options={CONF_MODULES: [], "agent": "conversation.ollama", "agent_no_control": "conversation.ollama_chat"},
    )
    house.add_to_hass(hass)
    assert await hass.config_entries.async_setup(house.entry_id)
    esphome = MockConfigEntry(domain="esphome")
    esphome.add_to_hass(hass)
    room = ar.async_get(hass).async_create("Lisas rum")
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=esphome.entry_id,
        identifiers={("esphome", "sat")},
        connections={(dr.CONNECTION_NETWORK_MAC, MAC)},
        manufacturer="FutureProofHomes",
        model="Satellite1",
        name="satellite1",
    )
    dr.async_get(hass).async_update_device(device.id, area_id=room.id)
    sat = MockConfigEntry(domain=DOMAIN, unique_id=MAC, title="Lisas rum", data={"kind": "satellite1", "mac": MAC})
    sat.add_to_hass(hass)
    assert await hass.config_entries.async_setup(sat.entry_id)
    await hass.async_block_till_done()
    return house, sat, device.id


def _result() -> conversation.ConversationResult:
    response = intent.IntentResponse(language="sv")
    response.async_set_speech("Vad tror du själv?")
    return conversation.ConversationResult(response=response)


async def test_parents_set_the_role(hass: HomeAssistant) -> None:
    _house, sat, device_id = await _setup(hass)
    flow = hass.config_entries.options
    result = await flow.async_init(sat.entry_id)
    result = await flow.async_configure(result["flow_id"], {"next_step_id": "role"})
    assert result["step_id"] == "role"
    result = await flow.async_configure(
        result["flow_id"],
        {
            "person": " Lisa ",
            "child": True,
            "age": 9,
            "roles": ["homework"],
            "instructions": "Hjälp bara Lisa med hennes studier.",
            "control": False,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert sat.options["role"]["person"] == "Lisa"

    # The next question from Lisa's room goes to the agent without home control, with her role.
    converse = AsyncMock(return_value=_result())
    with patch(CONVERSE, converse):
        await conversation.async_converse(
            hass, "Vad är 7 gånger 8?", None, Context(), language="sv",
            agent_id="conversation.thesmarthome", device_id=device_id,
        )
    kwargs = converse.await_args.kwargs
    assert kwargs["agent_id"] == "conversation.ollama_chat"
    assert kwargs["device_id"] == device_id
    assert "Lisa" in kwargs["extra_system_prompt"]
    assert "Ge aldrig svaret direkt" in kwargs["extra_system_prompt"]
    assert "Hjälp bara Lisa med hennes studier." in kwargs["extra_system_prompt"]


async def test_other_rooms_use_the_house_agent(hass: HomeAssistant) -> None:
    await _setup(hass)
    converse = AsyncMock(return_value=_result())
    with patch(CONVERSE, converse):
        await conversation.async_converse(
            hass, "Tänd i köket", None, Context(), language="sv", agent_id="conversation.thesmarthome"
        )
    assert converse.await_args.kwargs["agent_id"] == "conversation.ollama"
    assert converse.await_args.kwargs["extra_system_prompt"] is None


async def test_house_chooses_the_agents(hass: HomeAssistant) -> None:
    house, _sat, _device = await _setup(hass)
    flow = hass.config_entries.options
    result = await flow.async_init(house.entry_id)
    assert set(result["menu_options"]) == {"modules", "assistant", "people", "wake_word", "new_owner"}
    result = await flow.async_configure(result["flow_id"], {"next_step_id": "assistant"})
    result = await flow.async_configure(result["flow_id"], {"agent": "conversation.llama", "agent_no_control": "conversation.chat"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert house.options["agent"] == "conversation.llama"
    assert house.options[CONF_MODULES] == []


async def test_no_agent_chosen_says_so(hass: HomeAssistant) -> None:
    house, _sat, _device = await _setup(hass)
    hass.config_entries.async_update_entry(house, options={CONF_MODULES: []})
    await hass.async_block_till_done()
    result = await conversation.async_converse(
        hass, "Vad ska vi äta i dag?", None, Context(), language="sv", agent_id="conversation.thesmarthome"
    )
    assert result.response.response_type is intent.IntentResponseType.ERROR
    assert "Ingen AI" in result.response.speech["plain"]["speech"]
