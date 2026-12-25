"""The Coach, as the assistant of a voice device.

What is said goes to Forward over the connection it holds. When Forward is not there to have it, Home Assistant's own
assistant answers.
"""

from __future__ import annotations

from typing import Any, Literal, override

from homeassistant.components.conversation import (
    HOME_ASSISTANT_AGENT,
    ConversationEntity,
    ConversationInput,
    ConversationResult,
    async_converse,
)
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import intent
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .shown import ForwardEntry, Shown
from .speech import SATELLITE

LONGEST = 1000


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ForwardEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Offer the Coach to whoever sets up an assistant here."""
    async_add_entities([Coach(entry.runtime_data)])


class Coach(ConversationEntity):
    """The Coach."""

    _attr_has_entity_name = True
    _attr_translation_key = "coach"
    _attr_unique_id = "coach"

    def __init__(self, shown: Shown) -> None:
        """Speak through the connection there is."""
        self.shown = shown
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, shown.entry_id)},
            name="Forward",
            manufacturer="Forward",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    @override
    def supported_languages(self) -> list[str] | Literal["*"]:
        """Whatever the Coach is spoken to in."""
        return MATCH_ALL

    @override
    async def async_process(self, user_input: ConversationInput) -> ConversationResult:
        """Have the Coach answer, or Home Assistant's own assistant."""
        place = None if user_input.context.user_id else _place(self.hass, user_input)
        # A voice device speaks for nobody in particular. Whoever is signed in here can have any words processed, and
        # name any device as they do: those carry who asked, and are never the User's word to the Coach.
        turn = place and await self.shown.talk(
            text=user_input.text[:LONGEST], place=place
        )
        if not turn:
            return await async_converse(
                self.hass,
                user_input.text,
                user_input.conversation_id,
                user_input.context,
                language=user_input.language,
                agent_id=HOME_ASSISTANT_AGENT,
                device_id=user_input.device_id,
                satellite_id=user_input.satellite_id,
            )
        response = intent.IntentResponse(language=user_input.language)
        response.async_set_speech(turn.words)
        return ConversationResult(
            response=response,
            conversation_id=user_input.conversation_id,
            continue_conversation=turn.more,
        )


@callback
def _place(hass: HomeAssistant, said: ConversationInput) -> dict[str, Any] | None:
    """Say which voice device it was said on, by its own name and room."""
    entities = er.async_get(hass)
    satellite = said.satellite_id
    device_id = said.device_id
    if satellite is None and device_id is not None:
        satellite = next(
            (
                each.entity_id
                for each in er.async_entries_for_device(entities, device_id)
                if each.domain == SATELLITE
            ),
            None,
        )
    entry = entities.async_get(satellite) if satellite else None
    if entry is None or entry.domain != SATELLITE:
        return None
    device = dr.async_get(hass).async_get(entry.device_id) if entry.device_id else None
    state = hass.states.get(entry.entity_id)
    name = (device and (device.name_by_user or device.name)) or (state and state.name)
    area = entry.area_id or (device and device.area_id)
    return {
        "id": entry.entity_id,
        # An entity's id can be given to another device: this is its own for good.
        "key": entry.id,
        "name": name or "A voice device",
        **({"area": area} if area else {}),
    }
