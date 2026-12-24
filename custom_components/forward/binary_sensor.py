"""Whether each thing Forward keeps time for is under way, for an automation to go by."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .sensor import UNDER_WAY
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
        {"under": lambda: [Under(shown, "under", each) for each in UNDER_WAY[1:]]},
    )


class Under(ForwardEntity, BinarySensorEntity):
    """One of them. A Focus Session is under way through its breaks."""

    @property
    def is_on(self) -> bool:
        """Whether it is among what is under way."""
        return self.translation_key in self.said.get("all", ())
