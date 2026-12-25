"""Forward inside Home Assistant: what it shows, what is ticked, and what it is asked to do."""

import asyncio
from datetime import date
from typing import Any

from homeassistant.components.homeassistant.exposed_entities import (
    async_expose_entity,
    async_should_expose,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import pytest

from .conftest import Forward, fits

UNDER = {
    "now": "break",
    "all": ["focus", "break"],
    "since": "2027-03-01T12:00:00+00:00",
    "context": "Personal",
}
TODAY = {
    "list": [
        {"id": "t1", "title": "Water the plants", "done": False},
        {"id": "t2", "title": "a private Task", "done": True},
    ],
    "doing": "Water the plants",
    "left": 1,
}
HABITS = {"list": [{"id": "h1", "title": "Stretch", "done": False}]}
COMING = {
    "event": {
        "title": "Dentist",
        "start": "2027-03-01T15:00:00+00:00",
        "end": "2027-03-01T15:30:00+00:00",
    },
    "event_starts": "2027-03-01T15:00:00+00:00",
    "firm": {"title": "Send the figures", "day": "2027-03-03"},
    "bedtime": "2027-03-01T22:30:00+00:00",
}


class Hub:
    """The Hub, following and answering what is asked of it."""

    def __init__(self, hass: HomeAssistant, socket: Any) -> None:
        self.hass = hass
        self.socket = socket
        self.asked: list[dict[str, Any]] = []

    async def send(self, type_: str, **more: Any) -> dict[str, Any]:
        await self.socket.send_json_auto_id({"type": type_, **more})
        while (said := await self.socket.receive_json())["type"] == "event":
            self.asked.append(said["event"])
        return said

    async def show(self, **parts: Any) -> None:
        fits(
            "forward/shown request", {"id": 1, "type": "forward/shown", "parts": parts}
        )
        assert (await self.send("forward/shown", parts=parts))["success"]
        await self.hass.async_block_till_done()

    async def answer(self, problem: str | None = None) -> dict[str, Any]:
        """Hear one thing asked, and answer it."""
        said = (
            self.asked.pop()
            if self.asked
            else (await self.socket.receive_json())["event"]
        )
        fits("forward/asks/subscribe event", said)
        more = {"problem": problem} if problem else {}
        await self.send("forward/asks/answer", ask=said["ask"], **more)
        return said


@pytest.fixture
async def hub(hass: HomeAssistant, paired: Forward) -> Hub:
    following = Hub(hass, await paired.connect())
    assert (await following.send("forward/asks/subscribe"))["success"]
    return following


async def do(hass: HomeAssistant, hub: Hub, problem: str | None, *call: Any) -> dict:
    """Call an action here while the Hub answers it."""
    calling = hass.async_create_task(hass.services.async_call(*call, blocking=True))
    said = await hub.answer(problem)
    await calling
    return said


async def test_each_part_is_there_only_while_it_is_shown(
    hass: HomeAssistant, hub: Hub
) -> None:
    def ours() -> set[str]:
        return {
            each
            for each in hass.states.async_entity_ids()
            if ".forward_" in each and not each.startswith("conversation.")
        }

    await hub.show()
    assert ours() == set()
    await hub.show(under=UNDER, today=TODAY, habits=HABITS, coming=COMING)
    said = {each: hass.states.get(each).state for each in ours()}
    assert said["sensor.forward_under_way"] == "break"
    assert said["sensor.forward_context"] == "Personal"
    assert said["binary_sensor.forward_focus_session"] == "on"
    assert said["binary_sensor.forward_on_a_break"] == "on"
    assert said["binary_sensor.forward_meeting"] == "off"
    assert said["todo.forward_today"] == "1"
    assert said["sensor.forward_tasks_left"] == "1"
    assert said["sensor.forward_in_doing"] == "Water the plants"
    assert said["sensor.forward_next_event"] == "Dentist"
    assert said["sensor.forward_next_event_begins"] == "2027-03-01T15:00:00+00:00"
    assert said["sensor.forward_firm_date_near"] == "Send the figures"
    assert said["sensor.forward_wake_time"] == "unknown"

    firm = hass.states.get("sensor.forward_firm_date_near").attributes["day"]
    assert firm == date(2027, 3, 3)
    # The day is not given to the assistants set up here, unless the User exposes it.
    assert not async_should_expose(hass, "conversation", "todo.forward_today")

    # Exposed or not, Forward is not told of itself.
    async_expose_entity(hass, "conversation", "todo.forward_today", True)
    await hub.socket.send_json_auto_id({"type": "forward/home/subscribe"})
    assert (await hub.socket.receive_json())["success"]
    told = (await hub.socket.receive_json())["event"]["entities"]
    assert [each["id"] for each in told if "forward" in each["id"]] == []

    await hub.show(habits=HABITS)
    assert ours() == {"todo.forward_daily_habits"}
    await hub.show(under=UNDER, habits=HABITS)
    assert hass.states.get("sensor.forward_under_way").state == "break"


async def test_loaded_again_it_goes_on_with_the_connection_there_is(
    hass: HomeAssistant, hub: Hub
) -> None:
    await hub.show(today=TODAY)
    async_expose_entity(hass, "conversation", "todo.forward_today", True)
    [entry] = hass.config_entries.async_entries("forward")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("todo.forward_today").state == "1"
    assert async_should_expose(hass, "conversation", "todo.forward_today")
    assert (await do(hass, hub, None, "forward", "take_break", {}))[
        "do"
    ] == "take_break"
    await hub.show(today={**TODAY, "list": []})
    assert hass.states.get("todo.forward_today").state == "0"


async def test_a_tick_is_asked_of_forward(hass: HomeAssistant, hub: Hub) -> None:
    await hub.show(today=TODAY, habits=HABITS)
    today = {"entity_id": "todo.forward_today"}
    tick = {**today, "item": "Water the plants", "status": "completed"}
    said = await do(hass, hub, None, "todo", "update_item", tick)
    assert (said["do"], said["with"]) == ("tick_task", {"id": "t1", "done": True})
    untick = {**today, "item": "t2", "status": "needs_action"}
    said = await do(hass, hub, None, "todo", "update_item", untick)
    assert said["with"] == {"id": "t2", "done": False}
    habit = {"entity_id": "todo.forward_daily_habits", "item": "h1"}
    said = await do(
        hass, hub, None, "todo", "update_item", {**habit, "status": "completed"}
    )
    assert (said["do"], said["with"]) == ("tick_habit", {"id": "h1", "done": True})
    with pytest.raises(ServiceValidationError, match="changed in Forward"):
        await hass.services.async_call(
            "todo", "update_item", {**habit, "rename": "Run"}, blocking=True
        )


async def test_each_action_asks_forward_and_says_why_not(
    hass: HomeAssistant, hub: Hub
) -> None:
    for name, given in (
        ("start_focus_session", {}),
        ("end_focus_session", {}),
        ("take_break", {}),
        ("start_meditation", {"minutes": 5}),
        ("start_routine", {"name": "Closing up"}),
        ("finish_task", {"title": "Water the plants"}),
        ("check_off_habit", {"title": "Stretch"}),
        ("add_task", {"title": "Buy a filter"}),
        ("tell_me", {"words": "The dryer has finished."}),
    ):
        said = await do(hass, hub, None, "forward", name, given)
        assert (said["do"], said["with"]) == (name, given)
    assert len(hass.services.async_services_for_domain("forward")) == 9
    with pytest.raises(ServiceValidationError, match="no Routine called Party"):
        await do(
            hass,
            hub,
            "There is no Routine called Party.",
            "forward",
            "start_routine",
            {"name": "Party"},
        )


async def test_with_forward_away_nothing_is_shown_and_an_action_says_so(
    hass: HomeAssistant, hub: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hub.show(today=TODAY)
    monkeypatch.setattr("custom_components.forward.shown.ANSWERS_WITHIN", 0.05)
    with pytest.raises(HomeAssistantError, match="did not answer"):
        await hass.services.async_call("forward", "take_break", {}, blocking=True)
    monkeypatch.undo()
    # Lost while it is waited for, it is not waited for longer.
    calling = hass.async_create_task(
        hass.services.async_call("forward", "take_break", {}, blocking=True)
    )
    await asyncio.sleep(0)
    await hub.socket.close()
    with pytest.raises(HomeAssistantError, match="did not answer"):
        await calling
    await hass.async_block_till_done()
    assert hass.states.get("todo.forward_today").state == "unavailable"
    with pytest.raises(HomeAssistantError, match="not connected"):
        await hass.services.async_call("forward", "take_break", {}, blocking=True)
