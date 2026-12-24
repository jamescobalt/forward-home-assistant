"""What is under way in Forward, how Today stands, and what is coming."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .shown import ForwardEntity, ForwardEntry, Shown, draw

UNDER_WAY = [
    "nothing",
    "focus",
    "break",
    "meditation",
    "kickoff",
    "wind_down",
    "meeting",
    "resting",
]
# Home Assistant takes no longer a state.
LONGEST = 255


async def async_setup_entry(
    hass: HomeAssistant, entry: ForwardEntry, add: AddConfigEntryEntitiesCallback
) -> None:
    """Draw them as Forward shows them."""
    shown = entry.runtime_data
    draw(
        hass,
        entry,
        add,
        {
            "under": lambda: [
                UnderWay(shown),
                Moment(shown, "under", "since"),
                Words(shown, "under", "context"),
            ],
            "today": lambda: [Words(shown, "today", "doing"), Left(shown)],
            "coming": lambda: [
                Next(shown, "event", ("start", "end")),
                Next(shown, "firm", ("day",)),
                *(
                    Moment(shown, "coming", key)
                    for key in ("event_starts", "wake", "wind_down", "bedtime")
                ),
            ],
        },
    )


class Words(ForwardEntity, SensorEntity):
    """A few words."""

    def __init__(self, shown: Shown, part: str, key: str) -> None:
        """Keep which words."""
        super().__init__(shown, part, key)
        self.key = key

    @property
    def native_value(self) -> str | None:
        """The words, or nothing."""
        words = self.said.get(self.key)
        return words[:LONGEST] if words else None


class UnderWay(Words):
    """What the User is in the middle of."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = UNDER_WAY

    def __init__(self, shown: Shown) -> None:
        """It is one of a few."""
        super().__init__(shown, "under", "now")


class Left(ForwardEntity, SensorEntity):
    """How many Tasks are left on Today."""

    def __init__(self, shown: Shown) -> None:
        """It is Today's."""
        super().__init__(shown, "today", "left")

    @property
    def native_value(self) -> int | None:
        """How many."""
        return self.said.get("left")


class Moment(ForwardEntity, SensorEntity):
    """When something begins, or began."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, shown: Shown, part: str, key: str) -> None:
        """Keep which."""
        super().__init__(shown, part, key)
        self.key = key

    @property
    def native_value(self) -> datetime | None:
        """The moment, or nothing."""
        said = self.said.get(self.key)
        return dt_util.parse_datetime(said) if said else None


class Next(ForwardEntity, SensorEntity):
    """The next event, or the nearest Firm date, by its title."""

    def __init__(self, shown: Shown, key: str, more: tuple[str, ...]) -> None:
        """Keep which, and what is said beside it."""
        super().__init__(shown, "coming", key)
        self.key = key
        self.more = more

    @property
    def native_value(self) -> str | None:
        """Its title."""
        return (self.said.get(self.key) or {}).get("title", "")[:LONGEST] or None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """When it is."""
        said = self.said.get(self.key) or {}
        return {name: _when(said[name]) for name in self.more if name in said}


def _when(said: str) -> datetime | date | str:
    return dt_util.parse_date(said) or dt_util.parse_datetime(said) or said
