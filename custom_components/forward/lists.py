"""The to-do lists exposed to Assist, read and changed by the ids of their items."""

from __future__ import annotations

import asyncio
from typing import Any

from homeassistant.const import (
    ATTR_SUPPORTED_FEATURES,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er

from .doing import FAILURES, WITHIN_SECONDS, Refused
from .exposure import exposed

TODO = "todo"
# Home Assistant's own numbers for what a list allows (TodoListEntityFeature).
CAN = {"add": 1, "change": 4}
MOST_ITEMS = 500
LOCKS = "forward_list_locks"
# Services whose lists give only what is still to do: an item ticked off there is no longer on the list.
TICKED_LEAVE = {"todoist", "remember_the_milk"}


def _same(one: str, other: str) -> bool:
    """Whether two titles are one: a service may trim or capitalize what it is given."""
    return " ".join(one.split()).casefold() == " ".join(other.split()).casefold()


def _allowed(hass: HomeAssistant, entity: str, what: str | None = None) -> int:
    state = hass.states.get(entity)
    if state is None or not exposed(hass, entity):
        raise Refused("not_there")
    if state.domain != TODO:
        raise Refused("cannot_do")
    # One that has not read its items yet is unknown, and would seem to be empty.
    if state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        raise Refused("unavailable")
    features = int(state.attributes.get(ATTR_SUPPORTED_FEATURES, 0))
    if what is not None and not features & CAN[what]:
        raise Refused("cannot_do")
    return features


async def _call(
    hass: HomeAssistant, context: Context, entity: str, action: str, **how: Any
) -> Any:
    try:
        async with asyncio.timeout(WITHIN_SECONDS):
            return await hass.services.async_call(
                TODO,
                action,
                {**how, "entity_id": entity},
                blocking=True,
                context=context,
                return_response=action == "get_items",
            )
    except TimeoutError as error:
        raise Refused("no_answer") from error
    except FAILURES as error:
        raise Refused("failed", str(error)[:300]) from error


async def _items(
    hass: HomeAssistant, context: Context, entity: str
) -> list[dict[str, Any]]:
    answer = await _call(
        hass, context, entity, "get_items", status=["needs_action", "completed"]
    )
    # An item with no id of its own cannot be told from another, so it is not given.
    return [
        {
            "id": each["uid"],
            "title": each.get("summary") or "",
            "done": each.get("status") == "completed",
        }
        for each in (answer or {}).get(entity, {}).get("items", [])
        if each.get("uid")
    ]


def _ticked_leave(hass: HomeAssistant, entity: str) -> bool:
    entry = er.async_get(hass).async_get(entity)
    return entry is not None and entry.platform in TICKED_LEAVE


async def read(hass: HomeAssistant, context: Context, entity: str) -> dict[str, Any]:
    """Give a list's items, and what may be done with it from outside."""
    features = _allowed(hass, entity)
    items = await _items(hass, context, entity)
    # Told as it is or not at all: items left out would seem to have been taken off it.
    if len(items) > MOST_ITEMS:
        raise Refused("failed", "The list is too long.")
    return {
        "items": items,
        "can": [each for each, bit in CAN.items() if features & bit],
        **({"ticked_leave": True} if _ticked_leave(hass, entity) else {}),
    }


async def add(
    hass: HomeAssistant, context: Context, entity: str, title: str
) -> dict[str, str]:
    """Add an item, and give its id: Home Assistant does not say it, so it is the one that was not there before."""
    _allowed(hass, entity, "add")
    lock = hass.data.setdefault(LOCKS, {}).setdefault(entity, asyncio.Lock())
    async with lock:
        before = {each["id"] for each in await _items(hass, context, entity)}
        await _call(hass, context, entity, "add_item", item=title)
        for each in await _items(hass, context, entity):
            if each["id"] not in before and _same(each["title"], title):
                return {"id": each["id"]}
    # A list kept by an online service may take a while to say what was added. The next reading finds it.
    raise Refused("no_answer")


async def change(
    hass: HomeAssistant,
    context: Context,
    entity: str,
    item: str,
    title: str | None,
    done: bool | None,
) -> None:
    """Rename an item, tick it off, or untick it."""
    _allowed(hass, entity, "change")
    if not any(each["id"] == item for each in await _items(hass, context, entity)):
        raise Refused("not_there")
    how: dict[str, Any] = {}
    if title is not None:
        how["rename"] = title
    if done is not None:
        how["status"] = "completed" if done else "needs_action"
    if how:
        await _call(hass, context, entity, "update_item", item=item, **how)
