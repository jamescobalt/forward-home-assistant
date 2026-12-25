"""Home Assistant's automations: which there are, their switches, and one of Forward's made into Home Assistant's own form.

Nothing is stored from here. Forward stores one through the way Home Assistant's own editor does, once its User said yes.
"""

from __future__ import annotations

from typing import Any

from homeassistant.const import (
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import Context, HomeAssistant, callback

from .const import DOMAIN
from .doing import ACTIONS, FAILURES, Refused
from .exposure import exposed
from .home import said_at_home

AUTOMATION = "automation"
UNSAID = [STATE_UNAVAILABLE, STATE_UNKNOWN]
MADE_BY = "Written by Forward's Coach. Ask the Coach to change it, or change it here."


@callback
def every(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Every automation, exposed or not: its User sees their own list."""
    return [
        {
            "id": state.entity_id,
            "name": state.name,
            "on": state.state == STATE_ON,
            **({"key": str(key)} if (key := state.attributes.get("id")) else {}),
        }
        for state in hass.states.async_all(AUTOMATION)
    ]


async def switch(hass: HomeAssistant, context: Context, entity: str, on: bool) -> None:
    """Switch one on or off."""
    if entity.split(".")[0] != AUTOMATION or hass.states.get(entity) is None:
        raise Refused("not_there")
    try:
        await hass.services.async_call(
            AUTOMATION,
            SERVICE_TURN_ON if on else SERVICE_TURN_OFF,
            {"entity_id": entity},
            blocking=True,
            context=context,
        )
    except FAILURES as error:
        raise Refused("failed", str(error)[:300]) from error


def _plain(words: Any) -> str:
    """Words as they are written. Home Assistant would work out what stands in braces."""
    if not isinstance(words, str) or any(each in words for each in ("{{", "{%", "{#")):
        raise Refused("cannot_do")
    return words


def _start(
    each: dict[str, Any], person: str | None, at_home: list[str]
) -> dict[str, Any]:
    match each["kind"]:
        case "state":
            return {
                "trigger": "state",
                "entity_id": [each["entity"]],
                "to": each["to"],
                # One that begins to answer again has not just become anything, nor
                # has one that goes from finished to ready, or from paused to playing.
                "not_from": [*UNSAID, *each["to"]],
            }
        case "number":
            return {
                "trigger": "numeric_state",
                "entity_id": [each["entity"]],
                **{side: each[side] for side in ("above", "below") if side in each},
            }
        case "time":
            return {
                "trigger": "time",
                "at": f"{each['at']}:00",
                **({"weekday": _days(each)} if "days" in each else {}),
            }
        case "sun":
            return {"trigger": "sun", "event": each["event"]}
        case _:
            # A tracker that knows the room says it in place of "home": going from
            # room to room is neither coming nor going.
            return {
                "trigger": "state",
                "entity_id": [_who(person)],
                **(
                    {"to": at_home, "not_from": [*UNSAID, *at_home]}
                    if each["home"]
                    else {"from": at_home, "not_to": [*UNSAID, *at_home]}
                ),
            }


def _condition(
    each: dict[str, Any], person: str | None, at_home: list[str]
) -> dict[str, Any]:
    match each["kind"]:
        case "state":
            return {
                "condition": "state",
                "entity_id": each["entity"],
                "state": each["is"],
            }
        case "time":
            return {
                "condition": "time",
                **{
                    side: f"{each[side]}:00"
                    for side in ("after", "before")
                    if side in each
                },
                **({"weekday": _days(each)} if "days" in each else {}),
            }
        case _:
            there = {
                "condition": "state",
                "entity_id": _who(person),
                "state": at_home,
            }
            return (
                there if each["home"] else {"condition": "not", "conditions": [there]}
            )


def _action(each: dict[str, Any]) -> dict[str, Any]:
    match each["kind"]:
        case "wait":
            return {"delay": {"minutes": each["minutes"]}}
        case "tell":
            return {
                "action": f"{DOMAIN}.tell_me",
                "data": {"words": _plain(each["words"])},
                # With Forward out of reach, what comes after is still done.
                "continue_on_error": True,
            }
    domains = {entity.split(".")[0] for entity in each["entities"]}
    domain = domains.pop()
    allowed = ACTIONS.get(domain, {}).get(each["action"])
    if domains or allowed is None or not set(each["how"]) <= set(allowed):
        raise Refused("cannot_do")
    how = {
        name: _plain(value) if isinstance(value, str) else value
        for name, value in each["how"].items()
    }
    return {
        "action": f"{domain}.{each['action']}",
        "target": {"entity_id": each["entities"]},
        **({"data": how} if how else {}),
    }


def _days(each: dict[str, Any]) -> list[str]:
    return [day.lower() for day in each["days"]]


def _who(person: str | None) -> str:
    if person is None:
        raise Refused("cannot_do")
    return person


async def compose(
    hass: HomeAssistant, name: str, plan: dict[str, Any], person: str | None
) -> dict[str, Any]:
    """Make a plan of Forward's into Home Assistant's own form, out of exposed things alone, and have it checked."""
    named = [
        entity
        for each in (*plan["starts"], *plan["conditions"], *plan["actions"])
        for entity in (
            each.get("entities") or ([each["entity"]] if "entity" in each else [])
        )
    ]
    if any(hass.states.get(each) is None or not exposed(hass, each) for each in named):
        raise Refused("not_there")
    if person is not None and (
        person.split(".")[0] != "person" or hass.states.get(person) is None
    ):
        raise Refused("cannot_do")
    at_home = said_at_home(hass)
    config = {
        "alias": _plain(name),
        "description": MADE_BY,
        "triggers": [_start(each, person, at_home) for each in plan["starts"]],
        "conditions": [
            _condition(each, person, at_home) for each in plan["conditions"]
        ],
        "actions": [_action(each) for each in plan["actions"]],
        "mode": "single",
    }
    # What checks it is part of Home Assistant's automations, which are only there once they are set up.
    if AUTOMATION not in hass.config.components:
        raise Refused("unavailable")
    from homeassistant.components.automation.config import (  # noqa: PLC0415
        async_validate_config_item,
    )

    try:
        await async_validate_config_item(hass, "forward", config)
    except FAILURES as error:
        raise Refused("cannot_do", str(error)[:300]) from error
    return config
