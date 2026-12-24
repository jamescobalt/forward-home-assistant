"""What a moment of Forward's changes at home, and what is put back."""

from typing import Any

from homeassistant.core import Context, HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
import pytest

from custom_components.forward import moments

from .conftest import Forward, fits
from .test_home import a_thing, ask


@pytest.fixture
async def lamps(paired: Forward, monkeypatch: pytest.MonkeyPatch) -> Forward:
    """Three lamps, a switch and a lock, which do as they are told; one lamp is not exposed."""
    hass = paired.hass
    monkeypatch.setattr(moments, "SETTLE_SECONDS", 0.05)
    for each, exposed in (("desk", True), ("shelf", True), ("nursery", False)):
        a_thing(hass, f"light.{each}", each, exposed=exposed, brightness=200)
        # Lamps say their colour mode, by which one is put back.
        hass.states.async_set(
            f"light.{each}", "on", {"brightness": 200, "color_mode": "brightness"}
        )
    a_thing(hass, "switch.heater", "Heater", exposed=True)
    a_thing(hass, "lock.back", "Back door", exposed=True)
    hass.states.async_set("lock.back", "unlocked")

    async def turn(call: ServiceCall) -> None:
        for each in call.data["entity_id"]:
            on = call.service == "turn_on"
            how = {"color_mode": "brightness"} if each.startswith("light.") else {}
            level = call.data.get("brightness", 255)
            if "brightness_pct" in call.data:
                level = round(call.data["brightness_pct"] * 2.55)
            if on and how:
                how["brightness"] = level
            hass.states.async_set(
                each, "on" if on else "off", how, context=call.context
            )

    async def lock(call: ServiceCall) -> None:
        hass.states.async_set("lock.back", "locked", context=call.context)

    # The scene's own integration first, so the lamps' stand-ins are what it calls.
    assert await async_setup_component(
        hass,
        "scene",
        {
            "scene": {
                "name": "Focus",
                "entities": {
                    "light.desk": {"state": "on", "brightness": 80},
                    "light.nursery": "off",
                    "switch.heater": "off",
                },
            }
        },
    )
    await hass.async_block_till_done()
    for domain in ("light", "switch"):
        for service in ("turn_on", "turn_off"):
            hass.services.async_register(domain, service, turn_each(hass, turn))
    hass.services.async_register("lock", "lock", lock)
    a_scene = hass.states.get("scene.focus")
    assert a_scene
    from homeassistant.components.homeassistant.exposed_entities import (  # noqa: PLC0415
        async_expose_entity,
    )

    async_expose_entity(hass, "conversation", "scene.focus", True)
    return paired


def turn_each(hass: HomeAssistant, turn: Any) -> Any:
    async def service(call: ServiceCall) -> None:
        entities = call.data["entity_id"]
        listed = [entities] if isinstance(entities, str) else entities
        await turn(
            ServiceCall(
                hass,
                call.domain,
                call.service,
                {**call.data, "entity_id": listed},
                call.context,
            )
        )

    return service


async def begin(socket: Any, entity: str, action: str, **how: Any) -> list[Any]:
    answer = await ask(
        socket,
        "forward/moment/start",
        moment="focus 1",
        entity=entity,
        action=action,
        how=how,
    )
    return fits("forward/moment/start answer", answer["result"])["kept"]


async def end(socket: Any, kept: list[Any]) -> list[str]:
    answer = await ask(socket, "forward/moment/back", moment="focus 1", kept=kept)
    return fits("forward/moment/back answer", answer["result"])["back"]


async def test_a_scene_is_put_back_but_for_what_was_changed_since(
    lamps: Forward,
) -> None:
    hass = lamps.hass
    socket = await lamps.connect()
    kept = await begin(socket, "scene.focus", "turn_on")
    # What is not exposed was changed by the scene, and is never told or put back.
    assert [each["id"] for each in kept] == ["light.desk", "switch.heater"]
    assert hass.states.get("light.desk").attributes["brightness"] == 80
    # The heater is switched on again by hand.
    hass.states.async_set("switch.heater", "on", context=Context())
    assert await end(socket, kept) == ["light.desk"]
    assert hass.states.get("light.desk").attributes["brightness"] == 200
    assert hass.states.get("switch.heater").state == "on"


async def test_one_lamp_is_put_back_and_a_lamps_rounding_is_no_change(
    lamps: Forward,
) -> None:
    hass = lamps.hass
    socket = await lamps.connect()
    kept = await begin(socket, "light.desk", "turn_on", brightness_pct=30)
    assert [each["id"] for each in kept] == ["light.desk"]
    hass.states.async_set(
        "light.desk", "on", {"brightness": 77, "color_mode": "brightness"}
    )
    assert await end(socket, kept) == ["light.desk"]
    # Already as it is asked for, it is told as it is, and there is nothing to put back.
    [shelf] = await begin(socket, "light.shelf", "turn_on", brightness_pct=78)
    assert shelf["before"]["state"] == shelf["left"]["state"]
    assert await end(socket, [shelf]) == []


async def test_a_lock_is_never_put_back(lamps: Forward) -> None:
    hass = lamps.hass
    socket = await lamps.connect()
    assert await begin(socket, "lock.back", "lock") == []
    assert hass.states.get("lock.back").state == "locked"
    was = {"state": "unlocked", "how": {}}
    left = {"state": "locked", "how": {}}
    kept = [{"id": "lock.back", "before": was, "left": left}]
    assert await end(socket, kept) == []
    assert hass.states.get("lock.back").state == "locked"


async def test_what_is_not_exposed_is_refused(lamps: Forward) -> None:
    socket = await lamps.connect()
    answer = await ask(
        socket,
        "forward/moment/start",
        moment="focus 1",
        entity="light.nursery",
        action="turn_off",
    )
    assert answer["error"]["code"] == "not_there"


async def test_a_group_is_put_back_by_its_members_alone(lamps: Forward) -> None:
    hass = lamps.hass
    hass.states.async_set("light.shelf", "off", {})
    a_thing(hass, "light.lounge", "Lounge", exposed=True)
    group = {"entity_id": ["light.desk", "light.shelf"], "brightness": 200}
    hass.states.async_set("light.lounge", "on", group)

    async def turn_off(call: ServiceCall) -> None:
        for each in ("light.desk", "light.shelf"):
            hass.states.async_set(each, "off", {}, context=call.context)
        hass.states.async_set(
            "light.lounge",
            "off",
            {"entity_id": group["entity_id"]},
            context=call.context,
        )

    hass.services.async_register("light", "turn_off", turn_off)
    socket = await lamps.connect()
    kept = await begin(socket, "light.lounge", "turn_off")
    assert [each["id"] for each in kept] == ["light.desk", "light.shelf"]
    assert await end(socket, kept) == ["light.desk"]
    assert hass.states.get("light.shelf").state == "off"


async def test_what_is_not_answering_waits_and_a_lost_answer_is_remembered(
    lamps: Forward,
) -> None:
    hass = lamps.hass
    socket = await lamps.connect()
    kept = await begin(socket, "light.desk", "turn_off")
    hass.states.async_set("light.desk", "unavailable")
    asked = {"moment": "focus 1", "kept": kept}
    answer = await ask(socket, "forward/moment/back", **asked)
    said = fits("forward/moment/back answer", answer["result"])
    assert (said["back"], said["waiting"]) == ([], kept)
    hass.states.async_set("light.desk", "off")
    assert await end(socket, kept) == ["light.desk"]

    await begin(socket, "light.desk", "turn_off")
    # What it changed never reached Forward, which asks by the moment's name.
    assert await end(socket, []) == ["light.desk"]


async def test_a_start_done_in_part_says_what_it_did(lamps: Forward) -> None:
    hass = lamps.hass

    async def dead_bulb(call: ServiceCall) -> None:
        hass.states.async_set("light.desk", "off", {}, context=call.context)
        raise HomeAssistantError("Bulb not found")

    hass.services.async_register("light", "turn_off", dead_bulb)
    socket = await lamps.connect()
    answer = await ask(
        socket,
        "forward/moment/start",
        moment="focus 1",
        entity="light.desk",
        action="turn_off",
    )
    said = fits("forward/moment/start answer", answer["result"])
    assert said["problem"] == "failed"
    assert await end(socket, said["kept"]) == ["light.desk"]


async def test_a_blind_is_waited_for_and_the_heating_turned_by_hand_is_left(
    lamps: Forward,
) -> None:
    hass = lamps.hass
    a_thing(hass, "cover.blind", "Blind", exposed=True)
    blind = {"device_class": "blind"}
    hass.states.async_set("cover.blind", "open", {**blind, "current_position": 100})

    async def close(call: ServiceCall) -> None:
        moving = {**blind, "current_position": 85}
        hass.states.async_set("cover.blind", "closing", moving, context=call.context)

        @callback
        def shut() -> None:
            hass.states.async_set(
                "cover.blind", "closed", {**blind, "current_position": 0}
            )

        hass.loop.call_later(0.2, shut)

    hass.services.async_register("cover", "close_cover", close)
    socket = await lamps.connect()
    [kept] = await begin(socket, "cover.blind", "close_cover")
    assert kept["left"] == {"state": "closed", "how": {"current_position": 0}}

    was = {"state": "heat", "how": {"temperature": 21}}
    left = {"state": "heat", "how": {"temperature": 17}}
    a_thing(hass, "climate.hall", "Heating", exposed=True)
    hass.states.async_set("climate.hall", "heat", {"temperature": 19})
    changed = [{"id": "climate.hall", "before": was, "left": left}]
    assert await end(socket, changed) == []
