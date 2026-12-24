"""What Forward may have the home do: a fixed list of actions, on what is exposed to Assist and nothing else."""

from __future__ import annotations

import asyncio
from typing import Any

from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import voluptuous as vol

from .const import ASSISTANT

ON_AND_OFF = {"turn_on": (), "turn_off": ()}

# Each kind of thing, what may be done with it, and what may be said about how. Whatever is not here is refused.
ACTIONS: dict[str, dict[str, tuple[str, ...]]] = {
    "alarm_control_panel": {
        "alarm_arm_away": (),
        "alarm_arm_home": (),
        "alarm_arm_night": (),
        "alarm_disarm": (),
    },
    "button": {"press": ()},
    "climate": {
        **ON_AND_OFF,
        "set_hvac_mode": ("hvac_mode",),
        "set_temperature": ("temperature", "target_temp_high", "target_temp_low"),
    },
    "cover": {
        "close_cover": (),
        "open_cover": (),
        "set_cover_position": ("position",),
        "stop_cover": (),
    },
    "fan": {**ON_AND_OFF, "set_percentage": ("percentage",)},
    "humidifier": {**ON_AND_OFF, "set_humidity": ("humidity",)},
    "input_boolean": ON_AND_OFF,
    "input_button": {"press": ()},
    "light": {
        "turn_on": ("brightness_pct", "color_name", "color_temp_kelvin"),
        "turn_off": (),
    },
    "lock": {"lock": (), "open": (), "unlock": ()},
    "media_player": {
        **ON_AND_OFF,
        "media_next_track": (),
        "media_pause": (),
        "media_play": (),
        "media_previous_track": (),
        "media_stop": (),
        "volume_set": ("volume_level",),
    },
    "scene": {"turn_on": ()},
    "script": {"turn_on": ()},
    "switch": ON_AND_OFF,
    "todo": {"add_item": ("item",)},
    "vacuum": {"return_to_base": (), "start": (), "stop": ()},
    "valve": {"close_valve": (), "open_valve": ()},
}

# How long a thing has to do what it was asked.
WITHIN_SECONDS = 10

# What Home Assistant raises when it could not do what it was asked.
FAILURES = (HomeAssistantError, ServiceValidationError, vol.Invalid, ValueError)


class Refused(Exception):
    """Why something was not done, as the code Forward reads and Home Assistant's own words where it gave any."""

    def __init__(self, code: str, words: str = "") -> None:
        super().__init__(words or code)
        self.code = code
        self.words = words or code


async def do(
    hass: HomeAssistant,
    context: Context,
    entities: list[str],
    action: str,
    how: dict[str, Any],
) -> None:
    """Do one thing with one or more things of a kind."""
    # Not exposed and not there are answered alike, before anything is done with any of them.
    if any(
        hass.states.get(each) is None or not async_should_expose(hass, ASSISTANT, each)
        for each in entities
    ):
        raise Refused("not_there")
    # Home Assistant would pass over one that is not answering and say all was done.
    if any(hass.states.get(each).state == STATE_UNAVAILABLE for each in entities):
        raise Refused("unavailable")
    domains = {each.split(".")[0] for each in entities}
    if len(domains) != 1:
        raise Refused("cannot_do")
    [domain] = domains
    allowed = ACTIONS.get(domain, {}).get(action)
    if allowed is None or not set(how) <= set(allowed):
        raise Refused("cannot_do")
    try:
        async with asyncio.timeout(WITHIN_SECONDS):
            await hass.services.async_call(
                domain,
                action,
                {**how, "entity_id": entities},
                # A script may take as long as it likes: it is started, and that is what was asked.
                blocking=domain != "script",
                context=context,
            )
    except TimeoutError as error:
        raise Refused("no_answer") from error
    except FAILURES as error:
        raise Refused("failed", str(error)[:300]) from error
