"""What a moment of Forward's changes, kept so that it can be put back as it was."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.const import (
    EVENT_STATE_CHANGED,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import (
    Context,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers.json import json_dumps
from homeassistant.helpers.state import async_reproduce_state
from homeassistant.util.hass_dict import HassKey

from . import doing
from .const import ASSISTANT

# What can be put back, and what about each says how it was. Never a lock, a door
# or an alarm: putting one of those back could open the home.
HOW = {
    "climate": (
        "fan_mode",
        "preset_mode",
        "swing_mode",
        "target_temp_high",
        "target_temp_low",
        "temperature",
    ),
    "cover": ("current_position", "current_tilt_position"),
    "fan": ("direction", "oscillating", "percentage", "preset_mode"),
    "humidifier": ("humidity", "mode"),
    "input_boolean": (),
    "light": (
        "brightness",
        "color_mode",
        "color_temp_kelvin",
        "effect",
        "hs_color",
        "rgb_color",
        "rgbw_color",
        "rgbww_color",
        "xy_color",
    ),
    "media_player": ("is_volume_muted", "volume_level"),
    "switch": (),
}
DOORS = {"door", "garage", "gate"}

# Things take a moment to say what they have become: nothing has changed for this
# long, and it is not waited for longer than the most.
SETTLE_SECONDS = 1.5
MOST_SECONDS = 14
MOVING = {"opening", "closing"}

# How far apart two readings of one thing are still the same: a lamp rounds what
# it is told, and half a degree is somebody turning the heating.
NEAR = {
    "brightness": 3,
    "color_temp_kelvin": 60,
    "current_position": 2,
    "current_tilt_position": 2,
    "hs_color": 2,
    "humidity": 0.9,
    "percentage": 0.9,
    "rgb_color": 4,
    "rgbw_color": 4,
    "rgbww_color": 4,
    "target_temp_high": 0.4,
    "target_temp_low": 0.4,
    "temperature": 0.4,
    "volume_level": 0.02,
    "xy_color": 0.01,
}

# What the last moments changed, by Forward's name for each: asked for when the
# answer that said so was lost.
REMEMBERED: HassKey[dict[str, list[dict[str, Any]]]] = HassKey("forward_moments")
MOST_REMEMBERED = 20


@callback
def _how(hass: HomeAssistant, entity_id: str) -> dict[str, Any] | None:
    """How a thing is, or nothing for one that is not exposed or is never put back."""
    state = hass.states.get(entity_id)
    if (
        state is None
        or state.domain not in HOW
        or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        or (
            state.domain == "cover"
            and state.attributes.get("device_class", "door") in DOORS
        )
        or not async_should_expose(hass, ASSISTANT, entity_id)
    ):
        return None
    how = {
        name: state.attributes[name]
        for name in HOW[state.domain]
        if state.attributes.get(name) is not None
    }
    return {"state": state.state, "how": json.loads(json_dumps(how))}


def _near(one: Any, other: Any, within: float) -> bool:
    if isinstance(one, bool) or isinstance(other, bool):
        return one == other
    if isinstance(one, (int, float)) and isinstance(other, (int, float)):
        return abs(one - other) <= within
    if isinstance(one, list) and isinstance(other, list):
        return len(one) == len(other) and all(
            _near(each, there, within) for each, there in zip(one, other, strict=True)
        )
    return one == other


def _alike(one: dict[str, Any], other: dict[str, Any]) -> bool:
    """Whether a thing is the same both times but for the rounding it does itself."""
    was, now = one["how"], other["how"]
    return one["state"] == other["state"] and all(
        _near(was[name], now[name], NEAR.get(name, 0))
        for name in was.keys() & now.keys()
    )


@callback
def _members(hass: HomeAssistant, entity_id: str) -> set[str]:
    """What a scene or a group holds, all the way down, or the thing itself.

    A group is told of by its members alone: put back as one, it would switch on
    those that were off.
    """
    found: set[str] = set()
    look = [entity_id]
    seen = set()
    while look:
        each = look.pop()
        if each in seen:
            continue
        seen.add(each)
        state = hass.states.get(each)
        inside = state.attributes.get("entity_id") if state else None
        if isinstance(inside, (list, tuple, set)):
            look.extend(inside)
        else:
            found.add(each)
    return found


async def start(
    hass: HomeAssistant,
    context: Context,
    moment: str,
    entity_id: str,
    action: str,
    how: dict[str, Any],
) -> tuple[list[dict[str, Any]], str | None]:
    """Do one thing, and say how each thing it is about was before and is now.

    One that was so already is said too, so a moment begun later has its say in
    it. Done only in part, what was done is said with why.
    """
    before = {
        each: was
        for each in hass.states.async_entity_ids(tuple(HOW))
        if (was := _how(hass, each)) is not None
    }
    about = _members(hass, entity_id)
    # Until the answer is there, it is known how things were.
    memory = hass.data.setdefault(REMEMBERED, {})
    memory[moment] = []
    while len(memory) > MOST_REMEMBERED:
        memory.pop(next(iter(memory)))
    changed = asyncio.Event()

    @callback
    def seen(event: Event[EventStateChangedData]) -> None:
        new = event.data["new_state"]
        if new and context.id in (new.context.id, new.context.parent_id):
            about.update(_members(hass, event.data["entity_id"]))
        if event.data["entity_id"] in about:
            changed.set()

    @callback
    def kept() -> list[dict[str, Any]]:
        return [
            {"id": each, "before": before[each], "left": left}
            for each in sorted(about & before.keys())
            if (left := _how(hass, each)) is not None
        ]

    problem: str | None = None
    stop = hass.bus.async_listen(EVENT_STATE_CHANGED, seen)
    try:
        try:
            await doing.do(hass, context, [entity_id], action, how)
        except doing.Refused as refused:
            # Refused before anything was done, there is nothing to say.
            if refused.code not in ("no_answer", "failed"):
                memory.pop(moment, None)
                raise
            problem = refused.code
        memory[moment] = kept()
        ends = hass.loop.time() + MOST_SECONDS
        while hass.loop.time() < ends:
            changed.clear()
            try:
                async with asyncio.timeout(SETTLE_SECONDS):
                    await changed.wait()
            except TimeoutError:
                script = hass.states.get(entity_id)
                running = entity_id.startswith("script.") and (
                    script is not None and script.state == STATE_ON
                )
                if not running and not any(
                    (state := hass.states.get(each)) and state.state in MOVING
                    for each in about
                ):
                    break
            else:
                await asyncio.sleep(0.1)
    finally:
        stop()
    memory[moment] = kept()
    return memory[moment], problem


async def back(
    hass: HomeAssistant, context: Context, moment: str, kept: list[dict[str, Any]]
) -> tuple[list[str], list[dict[str, Any]]]:
    """Put back what is still as the moment left it.

    Gives which, and those that are not answering now, to be put back later.
    """
    memory = hass.data.setdefault(REMEMBERED, {})
    states: list[State] = []
    waiting: list[dict[str, Any]] = []
    for each in kept or memory.get(moment, []):
        # As it was all along, there is nothing to put back.
        if _alike(each["before"], each["left"]):
            continue
        now = _how(hass, each["id"])
        if now is None:
            state = hass.states.get(each["id"])
            if state is not None and state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                waiting.append(each)
        elif _alike(each["left"], now):
            states.append(
                State(each["id"], each["before"]["state"], each["before"]["how"])
            )
    try:
        async with asyncio.timeout(doing.WITHIN_SECONDS):
            await async_reproduce_state(hass, states, context=context)
    except TimeoutError as error:
        raise doing.Refused("no_answer") from error
    except doing.FAILURES as error:
        raise doing.Refused("failed", str(error)[:300]) from error
    memory.pop(moment, None)
    return [each.entity_id for each in states], waiting
