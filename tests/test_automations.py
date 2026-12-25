"""Home Assistant's automations: listed, switched, and one of Forward's made into Home Assistant's own form."""

from typing import Any
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import async_mock_service

from .conftest import Forward, fits
from .test_home import a_thing, ask

PORCH = {
    "id": "1700000000000",
    "alias": "Porch at night",
    "triggers": [{"trigger": "sun", "event": "sunset"}],
    "actions": [],
}


@pytest.fixture
async def home(paired: Forward) -> Forward:
    hass: HomeAssistant = paired.hass
    assert await async_setup_component(hass, "automation", {"automation": [PORCH]})
    a_thing(hass, "sensor.dryer", "Dryer", exposed=True)
    a_thing(hass, "sensor.hidden", "Hidden", exposed=False)
    a_thing(hass, "light.desk", "Desk lamp", exposed=True)
    a_thing(hass, "lock.back", "Back door", exposed=True)
    hass.states.async_set("person.robin", "not_home")
    await hass.async_block_till_done()
    return paired


def a_plan(**changed: Any) -> dict[str, Any]:
    return {
        "starts": [
            {"kind": "state", "entity": "sensor.dryer", "to": ["finished", "Finished"]}
        ],
        "conditions": [],
        "actions": [{"kind": "tell", "words": "The dryer has finished."}],
        **changed,
    }


async def compose(socket: Any, plan: dict[str, Any], **more: Any) -> dict[str, Any]:
    return await ask(
        socket, "forward/automations/compose", name="Dryer done", plan=plan, **more
    )


async def test_every_automation_is_listed_and_switched(home: Forward) -> None:
    socket = await home.connect()

    async def listed() -> list[dict[str, Any]]:
        answer = await ask(socket, "forward/automations")
        return fits("forward/automations answer", answer["result"])["automations"]

    porch = {
        "id": "automation.porch_at_night",
        "name": "Porch at night",
        "on": True,
        "key": "1700000000000",
    }
    assert await listed() == [porch]
    switched = {"automation": "automation.porch_at_night", "on": False}
    assert (await ask(socket, "forward/automations/switch", **switched))["success"]
    assert (await listed())[0]["on"] is False
    for other in ("automation.none", "light.desk"):
        refused = await ask(
            socket, "forward/automations/switch", automation=other, on=True
        )
        assert refused["error"]["code"] == "not_there"


async def test_a_plan_becomes_an_automation_home_assistant_runs(home: Forward) -> None:
    hass = home.hass
    socket = await home.connect()
    plan = a_plan(
        starts=[
            {"kind": "state", "entity": "sensor.dryer", "to": ["finished"]},
            {"kind": "time", "at": "18:30", "days": ["Mon", "Fri"]},
            {"kind": "sun", "event": "sunset"},
            {"kind": "number", "entity": "sensor.dryer", "above": 20.5},
            {"kind": "person", "home": True},
            {"kind": "person", "home": False},
        ],
        conditions=[
            {"kind": "state", "entity": "lock.back", "is": ["locked"]},
            {"kind": "person", "home": False},
        ],
        actions=[
            {
                "kind": "do",
                "entities": ["light.desk"],
                "action": "turn_on",
                "how": {"brightness_pct": 40},
            },
            {"kind": "tell", "words": "The dryer has finished."},
        ],
    )
    answer = await compose(socket, plan, person="person.robin")
    config = fits("forward/automations/compose answer", answer["result"])["config"]
    # Nothing is stored or begun by asking.
    assert len(hass.states.async_all("automation")) == 1
    lights = async_mock_service(hass, "light", "turn_on")
    told = async_mock_service(hass, "forward", "tell_me")
    # Stored as Home Assistant's own editor stores it, it is loaded, starts, and does what it says.
    stored = {"automation": [PORCH, {"id": "forward_1", **config}]}
    with patch(
        "homeassistant.config.load_yaml_config_file", autospec=True, return_value=stored
    ):
        await hass.services.async_call("automation", "reload", blocking=True)
    assert hass.states.get("automation.dryer_done").state == "on"
    hass.states.async_set("sensor.dryer", "running")
    await hass.async_block_till_done()
    # Only if the back door is locked.
    hass.states.async_set("lock.back", "unlocked")
    hass.states.async_set("sensor.dryer", "finished")
    await hass.async_block_till_done()
    assert lights == []
    hass.states.async_set("lock.back", "locked")
    for state in ("unavailable", "finished"):
        hass.states.async_set("sensor.dryer", state)
        await hass.async_block_till_done()
    assert lights == []
    for state in ("running", "finished"):
        hass.states.async_set("sensor.dryer", state)
        await hass.async_block_till_done()
    assert lights[0].data == {"entity_id": ["light.desk"], "brightness_pct": 40}
    assert told[0].data == {"words": "The dryer has finished."}
    # So does the User coming home and going out.
    for where, runs in (("home", 1), ("not_home", 2)):
        hass.states.async_set("person.robin", where)
        await hass.async_block_till_done()
        assert len(told) == runs, where


async def test_only_exposed_things_and_only_plain_words(home: Forward) -> None:
    socket = await home.connect()

    async def code(**changed: Any) -> str:
        return (await compose(socket, a_plan(**changed)))["error"]["code"]

    hidden = {"kind": "state", "entity": "sensor.hidden", "to": ["on"]}
    assert await code(starts=[hidden]) == "not_there"
    held = {"kind": "state", "entity": "sensor.hidden", "is": ["on"]}
    assert await code(conditions=[held]) == "not_there"

    def doing(entity: str, action: str, **how: Any) -> dict[str, Any]:
        return {"kind": "do", "entities": [entity], "action": action, "how": how}

    assert await code(actions=[doing("sensor.hidden", "turn_on")]) == "not_there"
    assert await code(actions=[doing("light.desk", "toggle")]) == "cannot_do"
    assert await code(actions=[doing("light.desk", "turn_on", flash=1)]) == "cannot_do"
    color = "{{ states('lock.back') }}"
    painted = doing("light.desk", "turn_on", color_name=color)
    assert await code(actions=[painted]) == "cannot_do"
    assert await code(actions=[{"kind": "tell", "words": color}]) == "cannot_do"
    # Nobody but the User, once Forward was told who that is.
    assert await code(starts=[{"kind": "person", "home": True}]) == "cannot_do"
    # Nothing that is not one of Forward's own few kinds.
    assert await code(actions=[{"action": "shell_command.x"}]) == "invalid_format"


async def test_one_finish_and_one_leaving_each_run_it_once(home: Forward) -> None:
    hass = home.hass
    ar.async_get(hass).async_create("Study")
    socket = await home.connect()
    states = ["finished", "ready", "inactive"]
    plan = a_plan(
        starts=[
            {"kind": "state", "entity": "sensor.dryer", "to": states},
            {"kind": "person", "home": False},
        ]
    )
    answer = await compose(socket, plan, person="person.robin")
    told = async_mock_service(hass, "forward", "tell_me")
    stored = {"automation": [{"id": "forward_1", **answer["result"]["config"]}]}
    hass.states.async_set("person.robin", "home")
    with patch(
        "homeassistant.config.load_yaml_config_file", autospec=True, return_value=stored
    ):
        await hass.services.async_call("automation", "reload", blocking=True)
    for state in ("running", *states):
        hass.states.async_set("sensor.dryer", state)
        await hass.async_block_till_done()
    assert len(told) == 1
    # From room to room is not leaving; out of the last room is.
    for where, runs in (("Study", 1), ("home", 1), ("Study", 1), ("not_home", 2)):
        hass.states.async_set("person.robin", where)
        await hass.async_block_till_done()
        assert len(told) == runs, where
