"""The to-do lists exposed to Assist, read and changed by the ids of their items."""

from typing import Any

from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockEntityPlatform

from custom_components.forward import lists

from .conftest import Forward, fits
from .test_home import a_thing, ask


class AList(TodoListEntity):
    """A list as Home Assistant's own are: items by ids of their own."""

    _attr_should_poll = False

    def __init__(self, name: str, features: int) -> None:
        self._attr_name = name
        self._attr_unique_id = name
        self._attr_supported_features = TodoListEntityFeature(features)
        self._attr_todo_items = [
            TodoItem(uid="1", summary="Milk", status=TodoItemStatus.NEEDS_ACTION),
            TodoItem(uid="2", summary="Bread", status=TodoItemStatus.COMPLETED),
            TodoItem(uid=None, summary="No id", status=TodoItemStatus.NEEDS_ACTION),
        ]
        self.says = True

    async def async_create_todo_item(self, item: TodoItem) -> None:
        if self.says:
            item.uid = str(len(self._attr_todo_items) + 1)
            self._attr_todo_items = [*self._attr_todo_items, item]

    async def async_update_todo_item(self, item: TodoItem) -> None:
        self._attr_todo_items = [
            item if each.uid == item.uid else each for each in self._attr_todo_items
        ]


@pytest.fixture
async def shopping(paired: Forward) -> AList:
    hass: HomeAssistant = paired.hass
    everything, fixed = AList("Shopping", 7), AList("Fixed", 0)
    await MockEntityPlatform(
        hass, domain="todo", platform_name="test"
    ).async_add_entities([everything, fixed])
    await hass.async_block_till_done()
    for each in (everything, fixed):
        async_expose_entity(hass, "conversation", each.entity_id, True)
    return everything


async def test_a_list_is_read_added_to_and_changed_by_its_items_ids(
    paired: Forward, shopping: AList
) -> None:
    socket = await paired.connect()
    name = shopping.entity_id

    async def read() -> dict[str, Any]:
        return (await ask(socket, "forward/list", list=name))["result"]

    first = fits("forward/list answer", await read())
    assert first == {
        "items": [
            {"id": "1", "title": "Milk", "done": False},
            {"id": "2", "title": "Bread", "done": True},
        ],
        "can": ["add", "change"],
    }
    added = await ask(socket, "forward/list/add", list=name, title="Milk")
    # Another of the same name is told apart by its id.
    assert fits("forward/list/add answer", added["result"]) == {"id": "4"}
    changed = await ask(
        socket, "forward/list/change", list=name, item="4", title="Oats", done=True
    )
    assert changed["success"]
    assert (await read())["items"][2] == {"id": "4", "title": "Oats", "done": True}
    await ask(socket, "forward/list/change", list=name, item="4", done=False)
    assert (await read())["items"][2] == {"id": "4", "title": "Oats", "done": False}
    # An item is found by its id alone, never by its words.
    for item in ("9", "Milk"):
        gone = await ask(socket, "forward/list/change", list=name, item=item, done=True)
        assert gone["error"]["code"] == "not_there"
    shopping.says = False
    lost = await ask(socket, "forward/list/add", list=name, title="Tea")
    assert lost["error"]["code"] == "no_answer"


async def test_only_an_exposed_list_that_allows_it(
    paired: Forward, shopping: AList, monkeypatch: pytest.MonkeyPatch
) -> None:
    hass = paired.hass
    socket = await paired.connect()
    a_thing(hass, "light.desk", "Desk lamp", exposed=True)

    async def code(kind: str, entity: str, **how: Any) -> str:
        return (await ask(socket, kind, list=entity, **how))["error"]["code"]

    assert await code("forward/list", "todo.none") == "not_there"
    assert await code("forward/list", "light.desk") == "cannot_do"
    fixed = "todo.fixed"
    assert (await ask(socket, "forward/list", list=fixed))["result"]["can"] == []
    assert await code("forward/list/add", fixed, title="Tea") == "cannot_do"
    assert await code("forward/list/change", fixed, item="1", done=True) == "cannot_do"
    # One that has not read its items yet is not said to be empty.
    items, shopping._attr_todo_items = shopping._attr_todo_items, None
    shopping.async_write_ha_state()
    assert await code("forward/list", shopping.entity_id) == "unavailable"
    shopping._attr_todo_items = items
    shopping.async_write_ha_state()
    monkeypatch.setattr(lists, "MOST_ITEMS", 1)
    assert await code("forward/list", shopping.entity_id) == "failed"
    async_expose_entity(hass, "conversation", shopping.entity_id, False)
    assert await code("forward/list", shopping.entity_id) == "not_there"
