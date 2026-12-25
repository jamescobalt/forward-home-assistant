"""Forward in Home Assistant.

Forward opens the connection and holds it; Home Assistant never calls Forward.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from . import pairing, services, websocket
from .const import CONF_USER_ID, DOMAIN
from .shown import ForwardEntry, Shown

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.CONVERSATION,
    Platform.SENSOR,
    Platform.TODO,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Answer Forward."""
    pairing.register_views(hass)
    websocket.register(hass)
    services.register(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ForwardEntry) -> bool:
    """Forward is paired: its account must still be there."""
    if await hass.auth.async_get_user(entry.data[CONF_USER_ID]) is None:
        raise ConfigEntryError(translation_domain=DOMAIN, translation_key="no_account")
    # Loaded again, it goes on with the connection Forward still holds.
    kept = hass.data.setdefault(DOMAIN, {})
    entry.runtime_data = kept.setdefault(entry.entry_id, Shown(hass, entry.entry_id))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ForwardEntry) -> bool:
    """Take what Forward shows with it."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Taken out, the account goes with it, and so does Forward's sign-in."""
    hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    await pairing.remove_account(hass, entry.data[CONF_USER_ID])
