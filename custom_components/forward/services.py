"""What an automation, a script or a button here can have Forward do.

None of them says a line to the Coach, so nothing here can talk to it as the User.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
import voluptuous as vol

from .const import DOMAIN
from .shown import ForwardEntry

WORDS = vol.All(cv.string, vol.Strip, vol.Length(min=1, max=500))
SERVICES = {
    "start_focus_session": {},
    "end_focus_session": {},
    "take_break": {},
    "start_meditation": {
        vol.Optional("minutes"): vol.All(vol.Coerce(int), vol.Range(min=2, max=30))
    },
    "start_routine": {vol.Required("name"): WORDS},
    "finish_task": {vol.Required("title"): WORDS},
    "check_off_habit": {vol.Required("title"): WORDS},
    "add_task": {vol.Required("title"): WORDS},
    "tell_me": {vol.Required("words"): WORDS},
}


@callback
def register(hass: HomeAssistant) -> None:
    """Offer each of them."""

    async def have_forward(call: ServiceCall) -> None:
        entry: ForwardEntry | None = next(
            iter(hass.config_entries.async_loaded_entries(DOMAIN)), None
        )
        if entry is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_connected"
            )
        await entry.runtime_data.ask(call.service, **call.data)

    for name, takes in SERVICES.items():
        hass.services.async_register(DOMAIN, name, have_forward, vol.Schema(takes))
