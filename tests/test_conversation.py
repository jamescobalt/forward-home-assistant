"""The Coach as the assistant of a voice device."""

import asyncio
from typing import Any
from unittest.mock import patch

from homeassistant.components.conversation import ConversationResult, async_converse
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import intent
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.forward import conversation, shown

from .conftest import Forward, fits
from .test_shown import Hub

COACH = "conversation.forward_coach"


@pytest.fixture
async def kitchen(hass: HomeAssistant, paired: Forward) -> tuple[str, str]:
    """A voice device in the kitchen. Gives its entity and its device."""
    entry = MockConfigEntry(domain="esphome")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("esphome", "1")},
        name="Kitchen voice device",
    )
    area = ar.async_get(hass).async_create("Kitchen")
    dr.async_get(hass).async_update_device(device.id, area_id=area.id)
    satellite = er.async_get(hass).async_get_or_create(
        "assist_satellite", "esphome", "1", device_id=device.id
    )
    hass.states.async_set(satellite.entity_id, "idle")
    return satellite.entity_id, device.id


@pytest.fixture
async def hub(hass: HomeAssistant, paired: Forward) -> Hub:
    following = Hub(hass, await paired.connect())
    assert (await following.send("forward/asks/subscribe"))["success"]
    return following


def says(
    hass: HomeAssistant, text: str, user: str | None = None, **where: Any
) -> asyncio.Task:
    return hass.async_create_task(
        async_converse(hass, text, "talk", Context(user_id=user), "en", COACH, **where)
    )


async def reply(hub: Hub, **answer: Any) -> dict[str, Any]:
    """Hear a line, say Forward has it, and answer."""
    said = (await hub.socket.receive_json())["event"]
    fits("forward/asks/subscribe event", said)
    for each in ({"taken": True}, answer):
        fits(
            "forward/asks/answer request",
            {"id": 1, "type": "forward/asks/answer", "ask": said["ask"], **each},
        )
        await hub.send("forward/asks/answer", ask=said["ask"], **each)
    return said


def own_assistant(heard: list[str]) -> Any:
    """Stand in for Home Assistant's own assistant."""

    async def answers(
        hass: HomeAssistant, text: str, *_: Any, **more: Any
    ) -> ConversationResult:
        assert more["agent_id"] == "conversation.home_assistant"
        heard.append(text)
        response = intent.IntentResponse(language="en")
        response.async_set_speech("Its own assistant.")
        return ConversationResult(response=response)

    return patch.object(conversation, "async_converse", answers)


def spoken(result: ConversationResult) -> str:
    return result.response.speech["plain"]["speech"]


async def test_what_is_said_goes_to_the_coach_with_the_device_and_its_room(
    hass: HomeAssistant, kitchen: tuple[str, str], hub: Hub
) -> None:
    satellite, device = kitchen
    talking = says(hass, "Turn off the lights", satellite_id=satellite)
    said = await reply(hub, words="Which lights?", more=True)
    assert said["do"] == "say_to_coach"
    assert said["with"] == {
        "text": "Turn off the lights",
        "place": {
            "id": satellite,
            "key": er.async_get(hass).async_get(satellite).id,
            "name": "Kitchen voice device",
            "area": "kitchen",
        },
    }
    result = await talking
    assert spoken(result) == "Which lights?"
    assert result.continue_conversation
    # Told only the device, it is the same place.
    talking = says(hass, "All", device_id=device)
    assert (await reply(hub, words="Done."))["with"]["place"]["id"] == satellite
    assert not (await talking).continue_conversation


async def test_home_assistants_own_assistant_answers_when_forward_does_not_have_it(
    hass: HomeAssistant,
    kitchen: tuple[str, str],
    paired: Forward,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shown, "TAKES_WITHIN", 0.05)
    heard: list[str] = []
    with own_assistant(heard):
        # Forward is not there.
        assert (
            spoken(await says(hass, "one", satellite_id=kitchen[0]))
            == "Its own assistant."
        )
        # It is there and says nothing, or says it cannot take it.
        hub = Hub(hass, await paired.connect())
        await hub.send("forward/asks/subscribe")
        assert await says(hass, "two", satellite_id=kitchen[0])
        said = (await hub.socket.receive_json())["event"]
        assert said["with"]["text"] == "two"
        monkeypatch.setattr(shown, "TAKES_WITHIN", 5)
        talking = says(hass, "three", satellite_id=kitchen[0])
        await hub.answer("Forward can do nothing just now.")
        assert spoken(await talking) == "Its own assistant."
        # What an automation has processed is on no device, and is never the User's word.
        assert await says(hass, "four")
        # Nor what somebody signed in had processed, whichever device they name, or a device that is no voice device.
        assert await says(hass, "five", user="someone", satellite_id=kitchen[0])
        assert await says(hass, "six", satellite_id="light.desk")
        assert (await hub.send("forward/asks/answer", ask="x", problem="y"))["success"]
        assert hub.asked == []
    assert heard == ["one", "two", "three", "four", "five", "six"]


async def test_too_late_forward_is_told_another_has_answered(
    hass: HomeAssistant,
    kitchen: tuple[str, str],
    hub: Hub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shown, "TAKES_WITHIN", 0.05)
    with own_assistant([]):
        await says(hass, "Open the garage", satellite_id=kitchen[0])
    said = (await hub.socket.receive_json())["event"]
    late = await hub.send("forward/asks/answer", ask=said["ask"], taken=True)
    assert late["error"]["code"] == "not_there"


async def test_once_forward_has_it_nobody_else_answers(
    hass: HomeAssistant,
    kitchen: tuple[str, str],
    hub: Hub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shown, "COACH_WITHIN", 0.05)
    heard: list[str] = []
    with own_assistant(heard):
        talking = says(hass, "Unlock the door", satellite_id=kitchen[0])
        said = (await hub.socket.receive_json())["event"]
        await hub.send("forward/asks/answer", ask=said["ask"], taken=True)
        result = await talking
    assert result.response.error_code == intent.IntentResponseErrorCode.UNKNOWN
    assert heard == []
    # Heard afterwards, the answer is for nobody.
    assert (await hub.send("forward/asks/answer", ask=said["ask"], words="Done."))[
        "success"
    ]


async def test_what_is_shown_changes_nothing_of_the_coach(
    hass: HomeAssistant, hub: Hub
) -> None:
    await hub.show()
    assert er.async_get(hass).async_get(COACH)
    assert hass.states.get(COACH)
