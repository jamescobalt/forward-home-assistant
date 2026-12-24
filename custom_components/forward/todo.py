"""Today's Tasks and today's Daily Habits, ticked here as they are in Forward."""

from __future__ import annotations

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .shown import ForwardEntity, ForwardEntry, draw


async def async_setup_entry(
    hass: HomeAssistant, entry: ForwardEntry, add: AddConfigEntryEntitiesCallback
) -> None:
    """Draw them as Forward shows them."""
    shown = entry.runtime_data
    draw(
        hass,
        entry,
        add,
        {part: lambda part=part: [Ticked(shown, part, "list")] for part in LISTS},
    )


# What a tick asks of Forward, by the list it is on.
LISTS = {"today": "tick_task", "habits": "tick_habit"}


class Ticked(ForwardEntity, TodoListEntity):
    """One list. It is ticked and unticked here, and changed in no other way."""

    _attr_supported_features = TodoListEntityFeature.UPDATE_TODO_ITEM

    def __init__(self, shown, part: str, key: str) -> None:
        """Be named for the list."""
        super().__init__(shown, part, key)
        self._attr_translation_key = part

    @property
    def todo_items(self) -> list[TodoItem]:
        """The list as Forward last said it."""
        return [
            TodoItem(
                uid=each["id"],
                summary=each["title"],
                status=TodoItemStatus.COMPLETED
                if each["done"]
                else TodoItemStatus.NEEDS_ACTION,
            )
            for each in self.said.get("list", ())
        ]

    async def async_update_todo_item(self, item: TodoItem) -> None:
        """Tick it in Forward, or untick it."""
        now = next((each for each in self.todo_items if each.uid == item.uid), None)
        if now is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="not_on_the_list"
            )
        if item.summary not in (None, now.summary):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="only_ticked"
            )
        if item.status in (None, now.status):
            return
        done = item.status == TodoItemStatus.COMPLETED
        await self.shown.ask(LISTS[self.part], id=item.uid, done=done)
