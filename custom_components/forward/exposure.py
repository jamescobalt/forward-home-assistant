"""What Forward may be told of and change."""

from __future__ import annotations

from homeassistant.components.homeassistant.exposed_entities import async_should_expose
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import ASSISTANT, DOMAIN


@callback
def exposed(hass: HomeAssistant, entity_id: str) -> bool:
    """Whether a thing is exposed to Assist, and is not one Forward itself is shown as here."""
    entry = er.async_get(hass).async_get(entity_id)
    if entry is not None and entry.platform == DOMAIN:
        return False
    return async_should_expose(hass, ASSISTANT, entity_id)
