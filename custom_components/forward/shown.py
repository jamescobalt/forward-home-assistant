"""What Forward shows here, and what is asked of Forward from here.

Home Assistant never calls Forward: both travel over the connection Forward opened,
so with none there is nothing to show and nothing can be asked.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import ASSISTANT, DOMAIN

type ForwardEntry = ConfigEntry[Shown]

# The parts the User switches on or off in Forward.
PARTS = ("under", "today", "habits", "coming")
# How long Forward is waited for.
ANSWERS_WITHIN = 10
# A line said to the Coach: how soon Forward says it has it, and how long the Coach may take.
TAKES_WITHIN = 4
COACH_WITHIN = 45


@dataclass(frozen=True)
class Turn:
    """What the Coach answered, and whether it waits for a word back."""

    words: str
    more: bool = False


class Shown:
    """What Forward last said, for as long as it is connected."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Begin with nothing: Forward says what is shown as it connects."""
        self.hass = hass
        self.entry_id = entry_id
        self.signal = f"{DOMAIN}_shown_{entry_id}"
        self.parts: dict[str, dict[str, Any]] | None = None
        self._tell: Callable[[dict[str, Any]], None] | None = None
        self._waiting: dict[str, asyncio.Future[str | None]] = {}
        self._taken: dict[str, asyncio.Event] = {}
        self._turns: dict[str, Turn] = {}

    @callback
    def follow(self, tell: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        """Forward is here, and hears what is asked of it. Gives what is done as it goes."""
        # What was asked over a connection that this one follows is answered by nobody.
        self._lose()
        self._tell = tell

        @callback
        def gone() -> None:
            # A connection opened since is the one that counts.
            if self._tell is not tell:
                return
            self._tell = None
            self.parts = None
            self._lose()
            async_dispatcher_send(self.hass, self.signal)

        return gone

    @callback
    def _lose(self) -> None:
        for each in self._waiting.values():
            if not each.done():
                each.set_exception(_lost())

    @callback
    def show(self, parts: dict[str, dict[str, Any]]) -> None:
        """Forward says what is shown now. What is no longer shown is taken out."""
        self.parts = parts
        registry = er.async_get(self.hass)
        for each in er.async_entries_for_config_entry(registry, self.entry_id):
            # The Coach is there to talk to whatever is shown.
            if (
                each.domain != "conversation"
                and each.unique_id.split("-")[0] not in parts
            ):
                registry.async_remove(each.entity_id)
        async_dispatcher_send(self.hass, self.signal)

    @callback
    def answered(self, ask: str, problem: str | None) -> None:
        """Forward did what was asked, or says why not."""
        if (waiting := self._waiting.get(ask)) and not waiting.done():
            waiting.set_result(problem)

    @callback
    def said(self, ask: str, turn: Turn) -> None:
        """The Coach answered a line."""
        if ask in self._waiting:
            self._turns[ask] = turn
        self.answered(ask, None)

    @callback
    def taken(self, ask: str) -> bool:
        """Forward is about to answer a line. Says whether it still may: too late, another has."""
        event = self._taken.get(ask)
        if event is None or self._waiting[ask].done():
            return False
        event.set()
        return True

    async def talk(self, **given: Any) -> Turn | None:
        """Say a line to the Coach. Nothing when Forward does not have it, so another may answer it.

        Once Forward has it nobody else is asked: a command would be done twice.
        """
        if self._tell is None:
            return None
        ask = uuid4().hex
        waiting = self._waiting[ask] = self.hass.loop.create_future()
        taken = self._taken[ask] = asyncio.Event()
        try:
            self._tell({"ask": ask, "do": "say_to_coach", "with": given})
            has_it = self.hass.async_create_task(taken.wait())
            try:
                await asyncio.wait(
                    {has_it, waiting},
                    timeout=TAKES_WITHIN,
                    return_when=asyncio.FIRST_COMPLETED,
                )
            finally:
                has_it.cancel()
            if not taken.is_set():
                return None
            async with asyncio.timeout(COACH_WITHIN):
                problem = await waiting
            return self._turns.pop(ask, None) or Turn(problem or "")
        except TimeoutError as late:
            raise _lost() from late
        finally:
            if waiting.done() and not waiting.cancelled():
                waiting.exception()
            del self._waiting[ask]
            del self._taken[ask]
            self._turns.pop(ask, None)

    async def ask(self, do: str, **given: Any) -> None:
        """Have Forward do one thing of its own, or say why it could not be done."""
        if self._tell is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_connected"
            )
        ask = uuid4().hex
        waiting = self._waiting[ask] = self.hass.loop.create_future()
        try:
            self._tell({"ask": ask, "do": do, "with": given})
            async with asyncio.timeout(ANSWERS_WITHIN):
                problem = await waiting
        except TimeoutError as late:
            raise _lost() from late
        finally:
            del self._waiting[ask]
        if problem is not None:
            raise ServiceValidationError(problem)


def _lost() -> HomeAssistantError:
    return HomeAssistantError(translation_domain=DOMAIN, translation_key="no_answer")


class ForwardEntity(Entity):
    """One thing Forward shows."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, shown: Shown, part: str, key: str) -> None:
        """Belong to one part, which the User may switch off."""
        self.shown = shown
        self.part = part
        self._attr_unique_id = f"{part}-{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, shown.entry_id)},
            name="Forward",
            manufacturer="Forward",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def said(self) -> dict[str, Any]:
        """What Forward last said of its part."""
        return (self.shown.parts or {}).get(self.part, {})

    @property
    def available(self) -> bool:
        """Whether Forward is here to say it."""
        return self.shown.parts is not None and self.part in self.shown.parts

    async def async_added_to_hass(self) -> None:
        """Change as Forward says so."""
        # New things are exposed to Assist by themselves, and with it to whatever
        # assistant is set up there. The User's day is not, unless they expose it.
        entry = er.async_get(self.hass).async_get(self.entity_id)
        if entry and "should_expose" not in entry.options.get(ASSISTANT, {}):
            async_expose_entity(self.hass, ASSISTANT, self.entity_id, False)
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self.shown.signal, self.async_write_ha_state
            )
        )


@callback
def draw(
    hass: HomeAssistant,
    entry: ForwardEntry,
    add: AddConfigEntryEntitiesCallback,
    make: dict[str, Callable[[], list[ForwardEntity]]],
) -> None:
    """Add a part's entities as Forward first shows it."""
    shown = entry.runtime_data
    there: set[str] = set()

    @callback
    def look() -> None:
        if shown.parts is None:
            return
        for part, entities in make.items():
            if part not in shown.parts:
                there.discard(part)
            elif part not in there:
                there.add(part)
                add(entities())

    entry.async_on_unload(async_dispatcher_connect(hass, shown.signal, look))
    look()
